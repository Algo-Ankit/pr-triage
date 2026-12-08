"""GitHub App: sort each new pull request with a label and explain why in a comment.

Every outside pull request gets one of three labels, ``triage: review``,
``triage: maybe`` or ``triage: skip``, so the ``triage: review`` label is the
queue of pull requests worth a maintainer's time. One comment per pull request
lists the reasons and is updated in place when the pull request changes.

Pull requests from the team (owners, members, collaborators) and from regular
contributors are left alone. A maintainer can rescore any pull request by
commenting ``/pr-triage``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from pr_triage.github import GitHubClient, PullRequestRef

try:  # The webhook server is optional; the CLI works without it.
    from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import JSONResponse
except ImportError:  # pragma: no cover
    FastAPI = None  # type: ignore[assignment,misc]
from pr_triage.scoring import INSIDER_ASSOCIATIONS, Triage, Verdict, triage

log = logging.getLogger("pr_triage.app")

API_URL = "https://api.github.com"
COMMENT_MARKER = "<!-- pr-triage -->"
COMMAND = "/pr-triage"
LABELS = {
    Verdict.REVIEW: ("triage: review", "1F883D", "Worth a maintainer's time"),
    Verdict.MAYBE: ("triage: maybe", "BF8700", "Could go either way; review when there is time"),
    Verdict.SKIP: ("triage: skip", "8C959F", "Likely not worth reviewing as it stands"),
}
LABEL_NAMES = frozenset(name for name, _, _ in LABELS.values())
PR_ACTIONS = frozenset({"opened", "reopened", "synchronize", "edited", "ready_for_review"})
TITLES = {Verdict.REVIEW: "Worth reviewing", Verdict.MAYBE: "Maybe", Verdict.SKIP: "Likely skip"}


class AppError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    app_id: str
    private_key: str
    webhook_secret: str
    post_comments: bool = True

    @classmethod
    def from_env(cls) -> Settings:
        key = os.environ.get("GITHUB_APP_PRIVATE_KEY", "")
        key_path = os.environ.get("GITHUB_APP_PRIVATE_KEY_PATH")
        if not key and key_path:
            with open(key_path, encoding="utf-8") as handle:
                key = handle.read()
        values = {
            "GITHUB_APP_ID": os.environ.get("GITHUB_APP_ID", ""),
            "GITHUB_APP_PRIVATE_KEY or GITHUB_APP_PRIVATE_KEY_PATH": key,
            "GITHUB_WEBHOOK_SECRET": os.environ.get("GITHUB_WEBHOOK_SECRET", ""),
        }
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise AppError("Missing settings: " + ", ".join(missing))
        comments = os.environ.get("PR_TRIAGE_COMMENTS", "on").lower() not in {"off", "0", "false"}
        return cls(
            app_id=values["GITHUB_APP_ID"],
            private_key=key.replace("\\n", "\n"),
            webhook_secret=values["GITHUB_WEBHOOK_SECRET"],
            post_comments=comments,
        )


def verify_signature(secret: str, body: bytes, signature: str | None) -> bool:
    """Check GitHub's X-Hub-Signature-256 header."""
    if not signature or not signature.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.removeprefix("sha256="))


class AppAuth:
    """Turns the app's private key into short-lived installation tokens."""

    def __init__(
        self, app_id: str, private_key: str, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._app_id = app_id
        self._private_key = private_key
        self._transport = transport
        self._tokens: dict[int, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def app_jwt(self) -> str:
        import jwt  # only needed when running the app

        now = int(time.time())
        claims = {"iat": now - 60, "exp": now + 540, "iss": self._app_id}
        return jwt.encode(claims, self._private_key, algorithm="RS256")

    def installation_token(self, installation_id: int) -> str:
        with self._lock:
            cached = self._tokens.get(installation_id)
            if cached and cached[1] - 60 > time.time():
                return cached[0]
            with httpx.Client(base_url=API_URL, transport=self._transport, timeout=30) as http:
                response = http.post(
                    f"/app/installations/{installation_id}/access_tokens",
                    headers={
                        "Authorization": f"Bearer {self.app_jwt()}",
                        "Accept": "application/vnd.github+json",
                    },
                )
            if response.status_code != 201:
                raise AppError(f"Could not get installation token: {response.status_code}")
            token = response.json()["token"]
            # Tokens last an hour; refresh well before that.
            self._tokens[installation_id] = (token, time.time() + 50 * 60)
            return token


class RestClient:
    """The few REST calls the app makes, with an installation token."""

    def __init__(self, token: str, transport: httpx.BaseTransport | None = None) -> None:
        self._http = httpx.Client(
            base_url=API_URL,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "pr-triage",
            },
            transport=transport,
            timeout=30,
        )

    def close(self) -> None:
        self._http.close()

    def _call(self, method: str, path: str, ok: tuple[int, ...], **kwargs: Any) -> httpx.Response:
        response = self._http.request(method, path, **kwargs)
        if response.status_code not in ok:
            raise AppError(f"{method} {path} returned {response.status_code}")
        return response

    def ensure_label(self, repo: str, verdict: Verdict) -> None:
        name, color, description = LABELS[verdict]
        payload = {"name": name, "color": color, "description": description}
        # 422 means the label already exists.
        self._call("POST", f"/repos/{repo}/labels", (201, 422), json=payload)

    def issue_labels(self, repo: str, number: int) -> set[str]:
        response = self._call("GET", f"/repos/{repo}/issues/{number}/labels", (200,))
        return {label["name"] for label in response.json()}

    def add_label(self, repo: str, number: int, name: str) -> None:
        self._call("POST", f"/repos/{repo}/issues/{number}/labels", (200,), json={"labels": [name]})

    def remove_label(self, repo: str, number: int, name: str) -> None:
        path = f"/repos/{repo}/issues/{number}/labels/{quote(name, safe='')}"
        self._call("DELETE", path, (200, 404))

    def find_comment(self, repo: str, number: int) -> int | None:
        path = f"/repos/{repo}/issues/{number}/comments"
        response = self._call("GET", path, (200,), params={"per_page": 100})
        for comment in response.json():
            if COMMENT_MARKER in (comment.get("body") or ""):
                return comment["id"]
        return None

    def upsert_comment(self, repo: str, number: int, body: str) -> None:
        existing = self.find_comment(repo, number)
        if existing is None:
            path = f"/repos/{repo}/issues/{number}/comments"
            self._call("POST", path, (201,), json={"body": body})
        else:
            path = f"/repos/{repo}/issues/comments/{existing}"
            self._call("PATCH", path, (200,), json={"body": body})


def render_comment(result: Triage) -> str:
    lines = [
        COMMENT_MARKER,
        f"### PRTriage: {TITLES[result.verdict]} (score {result.score}/100)",
        "",
    ]
    if result.concerns:
        lines.append("**What may slow this down**")
        lines += [f"- {r.text}" for r in result.concerns]
        lines.append("")
    if result.strengths:
        lines.append("**In its favour**")
        lines += [f"- {r.text}" for r in result.strengths]
        lines.append("")
    notes = [r for r in result.reasons if r.points == 0]
    if notes:
        lines += [f"- {r.text}" for r in notes]
        lines.append("")
    lines.append(
        "<sub>An automatic first sort to help maintainers plan reviews, based only on facts "
        "known when the pull request was opened. It is not a review. Contributors can raise "
        "the score by linking an issue, adding tests and getting checks to pass. "
        f"Maintainers can rescore with `{COMMAND}`.</sub>"
    )
    return "\n".join(lines)


def apply_verdict(rest: RestClient, result: Triage, *, post_comment: bool = True) -> None:
    """Set the one matching triage label and, optionally, the explanation comment."""
    repo, number = result.facts.repo, result.facts.number
    wanted = LABELS[result.verdict][0]
    current = rest.issue_labels(repo, number)
    for name in sorted((current & LABEL_NAMES) - {wanted}):
        rest.remove_label(repo, number, name)
    if wanted not in current:
        rest.ensure_label(repo, result.verdict)
        rest.add_label(repo, number, wanted)
    if post_comment:
        rest.upsert_comment(repo, number, render_comment(result))


@dataclass(frozen=True)
class Job:
    installation_id: int
    ref: PullRequestRef
    requested: bool = False
    """A maintainer asked for this with the command, so team PRs are scored too."""


def job_from_event(event: str, payload: dict[str, Any]) -> Job | None:
    """Decide whether a webhook delivery needs a pull request scored."""
    installation = (payload.get("installation") or {}).get("id")
    repo = payload.get("repository") or {}
    if not installation or "/" not in repo.get("full_name", ""):
        return None
    owner, name = repo["full_name"].split("/", 1)

    if event == "pull_request" and payload.get("action") in PR_ACTIONS:
        pr = payload["pull_request"]
        if pr.get("state") != "open" or pr.get("author_association") in INSIDER_ASSOCIATIONS:
            return None
        if (pr.get("user") or {}).get("type") == "Bot":
            return None
        return Job(installation, PullRequestRef(owner, name, pr["number"]))

    if event == "issue_comment" and payload.get("action") == "created":
        issue, comment = payload["issue"], payload["comment"]
        if "pull_request" not in issue or issue.get("state") != "open":
            return None
        if not (comment.get("body") or "").strip().startswith(COMMAND):
            return None
        if comment.get("author_association") not in INSIDER_ASSOCIATIONS:
            return None
        return Job(installation, PullRequestRef(owner, name, issue["number"]), requested=True)

    return None


Processor = Callable[[Job], None]


def make_processor(settings: Settings, auth: AppAuth | None = None) -> Processor:
    auth = auth or AppAuth(settings.app_id, settings.private_key)

    def process(job: Job) -> None:
        try:
            token = auth.installation_token(job.installation_id)
            client = GitHubClient(token=token)
            rest = RestClient(token)
            try:
                result = triage(client.fetch_facts(job.ref))
                if result.facts.is_regular and not job.requested:
                    log.info(
                        "%s#%s: regular contributor, left alone", job.ref.repo_slug, job.ref.number
                    )
                    return
                apply_verdict(rest, result, post_comment=settings.post_comments)
                log.info(
                    "%s#%s: %s (%s)",
                    job.ref.repo_slug,
                    job.ref.number,
                    result.verdict.value,
                    result.score,
                )
            finally:
                client.close()
                rest.close()
        except Exception:
            log.exception("Failed to triage %s#%s", job.ref.repo_slug, job.ref.number)

    return process


def runs_inline() -> bool:
    """Serverless hosts (Vercel) stop work once the response is sent, so finish first."""
    return bool(os.environ.get("VERCEL") or os.environ.get("PR_TRIAGE_INLINE"))


def create_app(
    settings: Settings | None = None, process: Processor | None = None, inline: bool | None = None
):
    """Build the FastAPI app that receives GitHub webhooks."""
    if FastAPI is None:
        raise AppError("Install the app extras: pip install 'pr-triage[app]'")
    settings = settings or Settings.from_env()
    process = process or make_processor(settings)
    inline = runs_inline() if inline is None else inline
    app = FastAPI(title="pr-triage", docs_url=None, redoc_url=None)

    @app.get("/")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/marketplace")
    async def marketplace() -> dict[str, str]:
        # GitHub Marketplace plan events. PRTriage is free, so there is nothing to
        # change; acknowledge and do nothing (no data is read or stored).
        return {"status": "received"}

    @app.post("/webhook")
    async def webhook(
        request: Request,
        background: BackgroundTasks,
        x_github_event: str = Header(""),
        x_hub_signature_256: str | None = Header(None),
    ) -> JSONResponse:
        body = await request.body()
        if not verify_signature(settings.webhook_secret, body, x_hub_signature_256):
            raise HTTPException(status_code=401, detail="Bad signature")
        job = job_from_event(x_github_event, json.loads(body))
        if job is None:
            return JSONResponse({"status": "ignored"})
        if inline:
            await run_in_threadpool(process, job)
            return JSONResponse({"status": "done"})
        # On a long-running server, answer GitHub at once and score afterwards.
        background.add_task(process, job)
        return JSONResponse({"status": "queued"}, status_code=202)

    return app
