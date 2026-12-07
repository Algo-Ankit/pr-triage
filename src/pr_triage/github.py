"""Read pull request facts from the GitHub GraphQL API."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from typing import Any

import httpx

from pr_triage.scoring import LinkedIssue, PullRequestFacts

GRAPHQL_URL = "https://api.github.com/graphql"
PR_REF_RE = re.compile(
    r"^(?:https?://github\.com/)?(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)(?:#|/pull/)(?P<number>\d+)/?$"
)
CLOSED_TO_OUTSIDE_RE = re.compile(
    r"(not|no longer)\s+(currently\s+)?accept(ing)?\s+(any\s+)?"
    r"(external|outside|community|third[- ]party|unsolicited)\s+"
    r"(contributions|pull requests|prs|code contributions)"
    r"|closed\s+(to\s+)?(external|outside|community)\s+contributions"
    r"|(paused|stopped|suspended)\s+accepting\s+(pull requests|prs|contributions)\s+from\s+outside",
    re.IGNORECASE,
)

PR_QUERY = """
query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      number title body isDraft createdAt additions deletions authorAssociation
      author { login }
      files(first: 100) { nodes { path } }
      commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
      closingIssuesReferences(first: 5) {
        nodes {
          number
          labels(first: 20) { nodes { name } }
          assignees(first: 5) { nodes { login } }
          closedByPullRequestsReferences(first: 25, includeClosedPrs: true) {
            nodes { number createdAt }
          }
        }
      }
    }
  }
}
"""

POLICY_QUERY = """
query($owner: String!, $repo: String!) {
  repository(owner: $owner, name: $repo) {
    root: object(expression: "HEAD:CONTRIBUTING.md") { ... on Blob { text } }
    github: object(expression: "HEAD:.github/CONTRIBUTING.md") { ... on Blob { text } }
    docs: object(expression: "HEAD:docs/CONTRIBUTING.md") { ... on Blob { text } }
  }
}
"""

HISTORY_QUERY = """
query($q: String!) { search(query: $q, type: ISSUE, first: 1) { issueCount } }
"""

CLOSED_PRS_QUERY = """
query($owner: String!, $repo: String!, $after: String) {
  repository(owner: $owner, name: $repo) {
    pullRequests(states: [CLOSED, MERGED], first: 50, after: $after,
                 orderBy: {field: CREATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes { number merged authorAssociation author { __typename login } }
    }
  }
}
"""


class GitHubError(RuntimeError):
    pass


@dataclass(frozen=True)
class PullRequestRef:
    owner: str
    repo: str
    number: int

    @property
    def repo_slug(self) -> str:
        return f"{self.owner}/{self.repo}"

    @classmethod
    def parse(cls, text: str) -> PullRequestRef:
        match = PR_REF_RE.match(text.strip())
        if not match:
            raise ValueError(f"Not a pull request reference: {text!r} (use owner/repo#123)")
        return cls(match["owner"], match["repo"], int(match["number"]))


@dataclass(frozen=True)
class ClosedPullRequest:
    number: int
    merged: bool


def resolve_token() -> str:
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        if token := os.environ.get(name):
            return token
    gh = shutil.which("gh")
    if gh:
        result = subprocess.run([gh, "auth", "token"], capture_output=True, text=True, check=False)
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    raise GitHubError("No GitHub token: set GITHUB_TOKEN or log in with `gh auth login`.")


def says_closed_to_outside_prs(contributing_text: str) -> bool:
    return bool(CLOSED_TO_OUTSIDE_RE.search(contributing_text))


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def build_facts(
    repo_slug: str, pr: dict[str, Any], merged_before: int, closed_to_outside: bool
) -> PullRequestFacts:
    """Build facts from a GraphQL pullRequest node."""
    created_at = _parse_time(pr["createdAt"])
    issues = []
    for node in pr["closingIssuesReferences"]["nodes"]:
        earlier = tuple(
            ref["number"]
            for ref in node["closedByPullRequestsReferences"]["nodes"]
            if ref["number"] != pr["number"] and _parse_time(ref["createdAt"]) < created_at
        )
        issues.append(
            LinkedIssue(
                number=node["number"],
                labels=tuple(label["name"] for label in node["labels"]["nodes"]),
                assignees=tuple(a["login"] for a in node["assignees"]["nodes"]),
                earlier_prs=earlier,
            )
        )
    commits = pr["commits"]["nodes"]
    rollup = commits[0]["commit"]["statusCheckRollup"] if commits else None
    author = pr["author"]["login"] if pr["author"] else "ghost"
    return PullRequestFacts(
        repo=repo_slug,
        number=pr["number"],
        title=pr["title"],
        author=author,
        author_association=pr["authorAssociation"],
        created_at=created_at,
        body=pr["body"] or "",
        is_draft=pr["isDraft"],
        additions=pr["additions"],
        deletions=pr["deletions"],
        files=tuple(f["path"] for f in pr["files"]["nodes"]),
        linked_issues=tuple(issues),
        ci_state=rollup["state"] if rollup else None,
        author_merged_prs_before=merged_before,
        repo_closed_to_outside_prs=closed_to_outside,
    )


class GitHubClient:
    def __init__(self, token: str | None = None, timeout: float = 30.0) -> None:
        self._http = httpx.Client(
            headers={
                "Authorization": f"Bearer {token or resolve_token()}",
                "User-Agent": "pr-triage",
            },
            timeout=timeout,
        )

    def close(self) -> None:
        self._http.close()

    def query(self, query: str, **variables: Any) -> dict[str, Any]:
        response = self._http.post(GRAPHQL_URL, json={"query": query, "variables": variables})
        if response.status_code != 200:
            raise GitHubError(f"GitHub API returned {response.status_code}: {response.text[:200]}")
        payload = response.json()
        if payload.get("errors"):
            raise GitHubError(payload["errors"][0].get("message", "GraphQL error"))
        return payload["data"]

    @cache  # noqa: B019 - one client per run; the cache lives as long as the client
    def closed_to_outside_prs(self, owner: str, repo: str) -> bool:
        data = self.query(POLICY_QUERY, owner=owner, repo=repo)["repository"]
        texts = [blob["text"] for blob in (data["root"], data["github"], data["docs"]) if blob]
        return any(says_closed_to_outside_prs(text) for text in texts)

    def merged_prs_before(self, repo_slug: str, author: str, before: datetime) -> int:
        q = f"repo:{repo_slug} is:pr is:merged author:{author} created:<{before:%Y-%m-%d}"
        return self.query(HISTORY_QUERY, q=q)["search"]["issueCount"]

    def fetch_facts(self, ref: PullRequestRef, *, check_policy: bool = True) -> PullRequestFacts:
        """Collect facts for one pull request.

        Pass ``check_policy=False`` when scoring old pull requests: the
        contributing guide is read as it is today, not as it was back then.
        """
        data = self.query(PR_QUERY, owner=ref.owner, repo=ref.repo, number=ref.number)
        pr = (data.get("repository") or {}).get("pullRequest")
        if pr is None:
            raise GitHubError(f"Pull request {ref.repo_slug}#{ref.number} not found")
        author = pr["author"]["login"] if pr["author"] else "ghost"
        merged_before = self.merged_prs_before(ref.repo_slug, author, _parse_time(pr["createdAt"]))
        closed = check_policy and self.closed_to_outside_prs(ref.owner, ref.repo)
        return build_facts(ref.repo_slug, pr, merged_before, closed)

    def outside_closed_prs(self, owner: str, repo: str, limit: int) -> list[ClosedPullRequest]:
        """Most recent closed PRs by outside, human authors."""
        found: list[ClosedPullRequest] = []
        after = None
        while len(found) < limit:
            page = self.query(CLOSED_PRS_QUERY, owner=owner, repo=repo, after=after)
            prs = page["repository"]["pullRequests"]
            for node in prs["nodes"]:
                author = node["author"]
                if not author or author["__typename"] == "Bot":
                    continue
                if node["authorAssociation"] in {"OWNER", "MEMBER", "COLLABORATOR"}:
                    continue
                found.append(ClosedPullRequest(node["number"], node["merged"]))
            if not prs["pageInfo"]["hasNextPage"]:
                break
            after = prs["pageInfo"]["endCursor"]
        return found[:limit]
