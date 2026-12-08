from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from pr_triage.app import (
    COMMENT_MARKER,
    AppAuth,
    Job,
    RestClient,
    Settings,
    apply_verdict,
    create_app,
    job_from_event,
    render_comment,
    verify_signature,
)
from pr_triage.github import PullRequestRef
from pr_triage.scoring import LinkedIssue, PullRequestFacts, Verdict, triage

SECRET = "test-secret"


def sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def pr_event(action: str = "opened", association: str = "FIRST_TIME_CONTRIBUTOR") -> dict:
    return {
        "action": action,
        "installation": {"id": 42},
        "repository": {"full_name": "acme/widgets"},
        "pull_request": {
            "number": 7,
            "state": "open",
            "author_association": association,
            "user": {"login": "newcomer", "type": "User"},
        },
    }


def comment_event(body: str, association: str = "MEMBER") -> dict:
    return {
        "action": "created",
        "installation": {"id": 42},
        "repository": {"full_name": "acme/widgets"},
        "issue": {"number": 7, "state": "open", "pull_request": {}},
        "comment": {"body": body, "author_association": association},
    }


def a_triage(**changes: Any) -> Any:
    facts = PullRequestFacts(
        repo="acme/widgets",
        number=7,
        title="Fix crash",
        author="newcomer",
        author_association="NONE",
        created_at=datetime(2026, 11, 1, tzinfo=UTC),
        body="Fixes #3 by guarding the empty config and adding a test for it.",
        files=("src/loader.py", "tests/test_loader.py"),
        linked_issues=(LinkedIssue(3),),
        ci_state="SUCCESS",
    )
    return triage(replace(facts, **changes))


class FakeGitHub:
    """Just enough of the REST API to watch what the app does."""

    def __init__(self, labels: set[str] | None = None) -> None:
        self.labels = set(labels or ())
        self.comments: list[dict[str, Any]] = []
        self.created_labels: list[str] = []
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        self.calls.append(f"{method} {path}")
        if method == "POST" and path == "/repos/acme/widgets/labels":
            self.created_labels.append(json.loads(request.content)["name"])
            return httpx.Response(201, json={})
        if path == "/repos/acme/widgets/issues/7/labels":
            if method == "GET":
                return httpx.Response(200, json=[{"name": n} for n in sorted(self.labels)])
            self.labels.update(json.loads(request.content)["labels"])
            return httpx.Response(200, json=[])
        if method == "DELETE" and path.startswith("/repos/acme/widgets/issues/7/labels/"):
            self.labels.discard(unquote(request.url.raw_path.decode().rsplit("/", 1)[1]))
            return httpx.Response(200, json=[])
        if path == "/repos/acme/widgets/issues/7/comments":
            if method == "GET":
                return httpx.Response(200, json=self.comments)
            body = json.loads(request.content)["body"]
            self.comments.append({"id": len(self.comments) + 1, "body": body})
            return httpx.Response(201, json={})
        if method == "PATCH" and path.startswith("/repos/acme/widgets/issues/comments/"):
            comment_id = int(path.rsplit("/", 1)[1])
            self.comments[comment_id - 1]["body"] = json.loads(request.content)["body"]
            return httpx.Response(200, json={})
        return httpx.Response(404, json={})


def test_signature_check() -> None:
    """Only deliveries signed with the webhook secret are accepted."""
    body = b'{"a": 1}'
    assert verify_signature(SECRET, body, sign(body))
    assert not verify_signature(SECRET, body, sign(b"other"))
    assert not verify_signature(SECRET, body, None)


def test_outside_pull_request_is_queued() -> None:
    assert job_from_event("pull_request", pr_event()) == Job(
        42, PullRequestRef("acme", "widgets", 7)
    )


@pytest.mark.parametrize("association", ["OWNER", "MEMBER", "COLLABORATOR"])
def test_team_pull_requests_are_left_alone(association: str) -> None:
    assert job_from_event("pull_request", pr_event(association=association)) is None


def test_irrelevant_actions_are_ignored() -> None:
    assert job_from_event("pull_request", pr_event(action="labeled")) is None
    assert job_from_event("push", {"installation": {"id": 1}}) is None


def test_maintainer_command_rescores() -> None:
    job = job_from_event("issue_comment", comment_event("/pr-triage please"))
    assert job is not None and job.requested


def test_command_from_outsider_is_ignored() -> None:
    assert job_from_event("issue_comment", comment_event("/pr-triage", "NONE")) is None


def test_webhook_rejects_bad_signature_and_queues_good_ones() -> None:
    jobs: list[Job] = []
    settings = Settings(app_id="1", private_key="unused", webhook_secret=SECRET)
    client = TestClient(create_app(settings, process=jobs.append))

    body = json.dumps(pr_event()).encode()
    bad = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=nope"},
    )
    assert bad.status_code == 401

    good = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": sign(body)},
    )
    assert good.status_code == 202
    assert jobs == [Job(42, PullRequestRef("acme", "widgets", 7))]


def test_label_and_comment_are_set_then_updated_in_place() -> None:
    """First run labels and comments; a later run swaps the label and edits the comment."""
    fake = FakeGitHub()
    rest = RestClient("token", transport=httpx.MockTransport(fake))

    first = a_triage()
    assert first.verdict is Verdict.REVIEW
    apply_verdict(rest, first)
    assert fake.labels == {"triage: review"}
    assert len(fake.comments) == 1

    worse = a_triage(ci_state="FAILURE", linked_issues=(), body="")
    assert worse.verdict is Verdict.SKIP
    apply_verdict(rest, worse)
    assert fake.labels == {"triage: skip"}
    assert len(fake.comments) == 1
    assert "Likely skip" in fake.comments[0]["body"]


def test_other_labels_are_kept() -> None:
    fake = FakeGitHub(labels={"bug", "triage: maybe"})
    apply_verdict(RestClient("t", transport=httpx.MockTransport(fake)), a_triage())
    assert fake.labels == {"bug", "triage: review"}


def test_comments_can_be_turned_off() -> None:
    fake = FakeGitHub()
    apply_verdict(
        RestClient("t", transport=httpx.MockTransport(fake)), a_triage(), post_comment=False
    )
    assert not fake.comments
    assert fake.labels == {"triage: review"}


def test_comment_explains_the_verdict() -> None:
    text = render_comment(a_triage(ci_state="FAILURE"))
    assert text.startswith(COMMENT_MARKER)
    assert "Checks are failing" in text
    assert "/pr-triage" in text


def test_installation_token_is_fetched_with_app_jwt_and_cached() -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/app/installations/42/access_tokens"
        token = request.headers["Authorization"].removeprefix("Bearer ")
        claims = jwt.decode(token, key.public_key(), algorithms=["RS256"])
        seen.append(claims["iss"])
        return httpx.Response(201, json={"token": "inst-token"})

    auth = AppAuth("123", pem, transport=httpx.MockTransport(handler))
    assert auth.installation_token(42) == "inst-token"
    assert auth.installation_token(42) == "inst-token"
    assert seen == ["123"]


def test_inline_mode_finishes_before_answering() -> None:
    """On Vercel the work must be done before the response goes back."""
    jobs: list[Job] = []
    settings = Settings(app_id="1", private_key="unused", webhook_secret=SECRET)
    client = TestClient(create_app(settings, process=jobs.append, inline=True))
    body = json.dumps(pr_event()).encode()
    response = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": sign(body)},
    )
    assert response.status_code == 200
    assert response.json() == {"status": "done"}
    assert len(jobs) == 1


def test_comment_explains_team_pull_requests() -> None:
    """A maintainer-requested score on a team PR still says why."""
    text = render_comment(a_triage(author_association="OWNER"))
    assert "Opened by a project owner" in text


def test_marketplace_events_are_acknowledged_and_ignored() -> None:
    jobs: list[Job] = []
    settings = Settings(app_id="1", private_key="unused", webhook_secret=SECRET)
    client = TestClient(create_app(settings, process=jobs.append))
    response = client.post("/marketplace", json={"action": "purchased"})
    assert response.status_code == 200
    assert not jobs
