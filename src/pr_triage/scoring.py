"""Turn the facts about a pull request into a review verdict with reasons."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

INSIDER_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
APPROVED_ISSUE_LABEL_RE = re.compile(
    r"confirmed|accepted|approved|help[ -]?wanted|good[ -]first[ -]issue|ready|triaged",
    re.IGNORECASE,
)
TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|spec)(/|$)|(^|/)test_[^/]*$|(_test|\.test|\.spec)[^/]*$"
)
NON_CODE_PATH_RE = re.compile(
    r"\.(md|rst|txt|ya?ml|json|toml|ini|cfg|lock|svg|png|jpe?g|gif)$|(^|/)docs?/", re.IGNORECASE
)

REVIEW_AT = 65
SKIP_BELOW = 40
LARGE_CHANGE_LINES = 1000
LARGE_CHANGE_FILES = 30
SHORT_DESCRIPTION_CHARS = 40
REGULAR_MERGED_PRS = 20


class Verdict(StrEnum):
    REVIEW = "review"
    MAYBE = "maybe"
    SKIP = "skip"


@dataclass(frozen=True)
class LinkedIssue:
    number: int
    labels: tuple[str, ...] = ()
    assignees: tuple[str, ...] = ()
    earlier_prs: tuple[int, ...] = ()
    """Other pull requests for this issue opened before this one."""


@dataclass(frozen=True)
class PullRequestFacts:
    """What a maintainer could know about a pull request when it is opened."""

    repo: str
    number: int
    title: str
    author: str
    author_association: str
    created_at: datetime
    body: str = ""
    is_draft: bool = False
    additions: int = 0
    deletions: int = 0
    files: tuple[str, ...] = ()
    linked_issues: tuple[LinkedIssue, ...] = ()
    ci_state: str | None = None
    author_merged_prs_before: int = 0
    repo_closed_to_outside_prs: bool = False

    @property
    def is_insider(self) -> bool:
        return self.author_association in INSIDER_ASSOCIATIONS

    @property
    def is_regular(self) -> bool:
        """Many merged PRs here: staff whose org membership is hidden, or core contributors."""
        return self.author_merged_prs_before >= REGULAR_MERGED_PRS

    @property
    def changed_lines(self) -> int:
        return self.additions + self.deletions


@dataclass(frozen=True)
class Reason:
    points: int
    text: str


@dataclass(frozen=True)
class Triage:
    facts: PullRequestFacts
    score: int
    verdict: Verdict
    reasons: tuple[Reason, ...] = field(default=())

    @property
    def concerns(self) -> tuple[Reason, ...]:
        return tuple(r for r in self.reasons if r.points < 0)

    @property
    def strengths(self) -> tuple[Reason, ...]:
        return tuple(r for r in self.reasons if r.points > 0)


def _issue_reasons(facts: PullRequestFacts) -> list[Reason]:
    if not facts.linked_issues:
        return [Reason(-10, "Not linked to any issue, so the problem was never agreed on")]

    reasons = [
        Reason(15, "Fixes tracked issue " + ", ".join(f"#{i.number}" for i in facts.linked_issues))
    ]
    labels = [label for i in facts.linked_issues for label in i.labels]
    if any(APPROVED_ISSUE_LABEL_RE.search(label) for label in labels):
        reasons.append(Reason(10, "The linked issue is confirmed or open for help"))

    assignees = {a.lower() for i in facts.linked_issues for a in i.assignees}
    if facts.author.lower() in assignees:
        reasons.append(Reason(10, "The author is assigned to the linked issue"))
    elif assignees:
        reasons.append(Reason(-15, "The linked issue is assigned to someone else"))

    earlier = sorted({n for i in facts.linked_issues for n in i.earlier_prs})
    if earlier:
        listed = ", ".join(f"#{n}" for n in earlier[:3])
        reasons.append(Reason(-15, f"Earlier PR {listed} already targets the same issue"))
    return reasons


def _change_reasons(facts: PullRequestFacts) -> list[Reason]:
    reasons: list[Reason] = []
    code_files = [f for f in facts.files if not NON_CODE_PATH_RE.search(f)]
    touches_tests = any(TEST_PATH_RE.search(f) for f in facts.files)
    if touches_tests:
        reasons.append(Reason(10, "Adds or updates tests"))
    elif code_files:
        reasons.append(Reason(-10, "Changes code without touching any tests"))

    if facts.changed_lines > LARGE_CHANGE_LINES or len(facts.files) > LARGE_CHANGE_FILES:
        reasons.append(
            Reason(
                -15,
                f"Very large change ({facts.changed_lines} lines, {len(facts.files)} files), "
                "slow to review",
            )
        )
    return reasons


def _process_reasons(facts: PullRequestFacts) -> list[Reason]:
    reasons: list[Reason] = []
    if facts.ci_state == "FAILURE" or facts.ci_state == "ERROR":
        reasons.append(Reason(-20, "Checks are failing"))
    elif facts.ci_state == "SUCCESS":
        reasons.append(Reason(5, "Checks pass"))

    if len(facts.body.strip()) < SHORT_DESCRIPTION_CHARS:
        reasons.append(Reason(-10, "Description is empty or very short"))
    if facts.is_draft:
        reasons.append(Reason(-10, "Marked as a draft"))
    if facts.author_merged_prs_before > 0:
        reasons.append(
            Reason(15, f"Author already has {facts.author_merged_prs_before} merged PR(s) here")
        )
    return reasons


def triage(facts: PullRequestFacts) -> Triage:
    """Score a pull request from 0 to 100 and explain the score.

    Insiders (owners, members, collaborators) are always marked for review:
    the tool is for sorting outside contributions. Being a first-time
    contributor is never a penalty on its own.
    """
    if facts.is_insider:
        reason = Reason(0, f"Opened by a project {facts.author_association.lower()}")
        return Triage(facts, 100, Verdict.REVIEW, (reason,))
    if facts.is_regular:
        reason = Reason(0, f"Regular contributor with {facts.author_merged_prs_before} merged PRs")
        return Triage(facts, 100, Verdict.REVIEW, (reason,))

    reasons: list[Reason] = []
    if facts.repo_closed_to_outside_prs:
        reasons.append(Reason(-40, "The project says it is not accepting outside pull requests"))
    reasons += _issue_reasons(facts)
    reasons += _change_reasons(facts)
    reasons += _process_reasons(facts)

    score = max(0, min(100, 50 + sum(r.points for r in reasons)))
    if score >= REVIEW_AT:
        verdict = Verdict.REVIEW
    elif score >= SKIP_BELOW:
        verdict = Verdict.MAYBE
    else:
        verdict = Verdict.SKIP
    ordered = tuple(sorted(reasons, key=lambda r: r.points))
    return Triage(facts, score, verdict, ordered)
