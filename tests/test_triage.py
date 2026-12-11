from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from pr_triage.backtest import BacktestReport, Outcome, summarize
from pr_triage.github import PullRequestRef, build_facts, says_closed_to_outside_prs
from pr_triage.scoring import TEST_PATH_RE, LinkedIssue, PullRequestFacts, Verdict, triage

OPENED = datetime(2026, 11, 1, tzinfo=UTC)


def facts(**changes: object) -> PullRequestFacts:
    """A well-prepared outside pull request; tests change one thing at a time."""
    base = PullRequestFacts(
        repo="acme/widgets",
        number=7,
        title="Fix crash when config is empty",
        author="newcomer",
        author_association="FIRST_TIME_CONTRIBUTOR",
        created_at=OPENED,
        body="Fixes #3. The loader assumed a non-empty dict; this guards it and adds a test.",
        additions=40,
        deletions=5,
        files=("src/widgets/loader.py", "tests/test_loader.py"),
        linked_issues=(LinkedIssue(3, labels=("confirmed",)),),
        ci_state="SUCCESS",
    )
    return replace(base, **changes)


def test_well_prepared_first_time_contribution_is_worth_reviewing() -> None:
    """A newcomer's PR with an issue, tests and green checks goes to review."""
    result = triage(facts())
    assert result.verdict is Verdict.REVIEW
    assert not result.concerns


def test_low_effort_pull_request_is_skipped_with_reasons() -> None:
    """No issue, no tests, failing checks and no description add up to skip."""
    result = triage(
        facts(linked_issues=(), files=("src/widgets/loader.py",), ci_state="FAILURE", body="")
    )
    assert result.verdict is Verdict.SKIP
    texts = " ".join(r.text for r in result.concerns)
    assert "issue" in texts
    assert "tests" in texts
    assert "failing" in texts


def test_project_closed_to_outside_prs_pushes_verdict_down() -> None:
    """A repo that refuses outside PRs makes even a good one not worth the time."""
    result = triage(facts(repo_closed_to_outside_prs=True))
    assert result.verdict is not Verdict.REVIEW
    assert any("not accepting" in r.text for r in result.concerns)


def test_competing_and_assigned_issue_are_flagged() -> None:
    """Earlier PRs on the issue, or someone else assigned, are concerns."""
    issue = LinkedIssue(3, assignees=("someone-else",), earlier_prs=(5,))
    result = triage(facts(linked_issues=(issue,)))
    texts = [r.text for r in result.concerns]
    assert any("#5" in t for t in texts)
    assert any("assigned to someone else" in t for t in texts)


def test_docs_only_change_is_not_asked_for_tests() -> None:
    """Changing only docs should not be penalised for missing tests."""
    result = triage(facts(files=("docs/guide.md", "README.md")))
    assert not any("tests" in r.text for r in result.concerns)


@pytest.mark.parametrize("association", ["OWNER", "MEMBER", "COLLABORATOR"])
def test_insiders_are_always_reviewed(association: str) -> None:
    """The tool sorts outside contributions; team members are never skipped."""
    result = triage(facts(author_association=association, linked_issues=(), body=""))
    assert result.verdict is Verdict.REVIEW


def test_regular_contributors_are_reviewed() -> None:
    """Someone with many merged PRs here is treated like the team."""
    result = triage(facts(author_merged_prs_before=25, linked_issues=(), body=""))
    assert result.verdict is Verdict.REVIEW


def test_score_stays_within_bounds() -> None:
    """Many concerns at once cannot push the score below zero."""
    result = triage(
        facts(
            linked_issues=(LinkedIssue(3, assignees=("x",), earlier_prs=(1, 2)),),
            files=tuple(f"src/m{i}.py" for i in range(40)),
            additions=5000,
            ci_state="ERROR",
            body="",
            is_draft=True,
            repo_closed_to_outside_prs=True,
        )
    )
    assert result.score == 0


@pytest.mark.parametrize(
    ("text", "closed"),
    [
        ("We are not currently accepting external contributions.", True),
        ("This project is closed to outside contributions for now.", True),
        ("We no longer accept unsolicited pull requests.", True),
        ("We have paused accepting pull requests from outside the maintainer team.", True),
        ("We welcome external contributions! Open an issue first.", False),
    ],
)
def test_contribution_policy_detection(text: str, closed: bool) -> None:
    """Spots contributing guides that turn away outside pull requests."""
    assert says_closed_to_outside_prs(text) is closed


def test_only_earlier_prs_count_as_competing() -> None:
    """A PR opened after this one is not competition at the time it was opened."""
    node = {
        "number": 7,
        "title": "t",
        "body": "b",
        "isDraft": False,
        "createdAt": "2026-11-01T00:00:00Z",
        "additions": 1,
        "deletions": 0,
        "authorAssociation": "NONE",
        "author": {"login": "a"},
        "files": {"nodes": [{"path": "src/x.py"}]},
        "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS"}}}]},
        "closingIssuesReferences": {
            "nodes": [
                {
                    "number": 3,
                    "labels": {"nodes": []},
                    "assignees": {"nodes": []},
                    "closedByPullRequestsReferences": {
                        "nodes": [
                            {"number": 5, "createdAt": "2026-10-01T00:00:00Z"},
                            {"number": 7, "createdAt": "2026-11-01T00:00:00Z"},
                            {"number": 9, "createdAt": "2026-12-01T00:00:00Z"},
                        ]
                    },
                }
            ]
        },
    }
    built = build_facts("acme/widgets", node, merged_before=0, closed_to_outside=False)
    assert built.linked_issues[0].earlier_prs == (5,)


@pytest.mark.parametrize(
    "text",
    ["acme/widgets#7", "https://github.com/acme/widgets/pull/7", "acme/widgets/pull/7/"],
)
def test_pull_request_reference_parsing(text: str) -> None:
    """Accepts the short form and pull request URLs."""
    assert PullRequestRef.parse(text) == PullRequestRef("acme", "widgets", 7)


def test_reference_parsing_rejects_issue_urls() -> None:
    """An issue URL is not a pull request."""
    with pytest.raises(ValueError):
        PullRequestRef.parse("https://github.com/acme/widgets/issues/7")


def test_backtest_report_counts_buckets_and_misses() -> None:
    """The summary reports merge rates and merged PRs that would have been skipped."""
    report = BacktestReport(
        (
            Outcome(1, Verdict.REVIEW, 80, merged=True),
            Outcome(2, Verdict.SKIP, 10, merged=False),
            Outcome(3, Verdict.SKIP, 20, merged=True),
            Outcome(4, Verdict.MAYBE, 50, merged=False),
        )
    )
    assert report.bucket(Verdict.SKIP).merge_rate == 0.5
    assert report.review_load_saved == 0.5
    assert [o.number for o in report.skipped_merged] == [3]
    assert "#3" in summarize(report, "acme/widgets")


@pytest.mark.parametrize(
    ("path", "is_test"),
    [
        ("tests/helpers.py", True),
        ("src/test_scoring.py", True),
        ("pkg/server_test.go", True),
        ("web/app.test.ts", True),
        ("src/latest_build.py", False),
        ("src/contest_utils.py", False),
    ],
)
def test_test_path_detection(path: str, is_test: bool) -> None:
    assert bool(TEST_PATH_RE.search(path)) is is_test
