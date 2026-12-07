"""Compare verdicts on past pull requests with what maintainers actually did."""

from __future__ import annotations

from dataclasses import dataclass

from pr_triage.scoring import Verdict


@dataclass(frozen=True)
class Outcome:
    number: int
    verdict: Verdict
    score: int
    merged: bool


@dataclass(frozen=True)
class BucketStats:
    verdict: Verdict
    total: int
    merged: int

    @property
    def merge_rate(self) -> float:
        return self.merged / self.total if self.total else 0.0


@dataclass(frozen=True)
class BacktestReport:
    outcomes: tuple[Outcome, ...]

    @property
    def total(self) -> int:
        return len(self.outcomes)

    @property
    def merged(self) -> int:
        return sum(o.merged for o in self.outcomes)

    def bucket(self, verdict: Verdict) -> BucketStats:
        chosen = [o for o in self.outcomes if o.verdict is verdict]
        return BucketStats(verdict, len(chosen), sum(o.merged for o in chosen))

    @property
    def skipped_merged(self) -> tuple[Outcome, ...]:
        """Merged pull requests the tool would have told maintainers to skip."""
        return tuple(o for o in self.outcomes if o.verdict is Verdict.SKIP and o.merged)

    @property
    def review_load_saved(self) -> float:
        """Share of pull requests a maintainer would not need to open."""
        return self.bucket(Verdict.SKIP).total / self.total if self.total else 0.0


def summarize(report: BacktestReport, repo: str) -> str:
    if report.total == 0:
        return f"{repo}: no closed outside pull requests to test on."
    overall = report.merged / report.total
    lines = [
        f"Backtest on {report.total} closed PRs from outside contributors in {repo} "
        f"({report.merged} merged, {overall:.0%} overall)",
        "",
        f"{'verdict':<8} {'PRs':>5} {'merged':>7} {'merge rate':>11}",
    ]
    for verdict in Verdict:
        stats = report.bucket(verdict)
        lines.append(
            f"{verdict.value:<8} {stats.total:>5} {stats.merged:>7} {stats.merge_rate:>10.0%}"
        )
    missed = report.skipped_merged
    lines += [
        "",
        f"Skipping the 'skip' group saves {report.review_load_saved:.0%} of reviews "
        f"and misses {len(missed)} merged PR(s)"
        + (": " + ", ".join(f"#{o.number}" for o in missed[:10]) if missed else "."),
    ]
    return "\n".join(lines)
