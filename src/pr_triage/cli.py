"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from pr_triage.backtest import BacktestReport, Outcome, summarize
from pr_triage.github import GitHubClient, GitHubError, PullRequestRef
from pr_triage.scoring import Triage, triage

ICONS = {"review": "[REVIEW]", "maybe": "[MAYBE]", "skip": "[SKIP]"}


def render(result: Triage) -> str:
    f = result.facts
    lines = [
        f"{ICONS[result.verdict.value]} {f.repo}#{f.number}  score {result.score}/100  "
        f"by {f.author}",
        f"  {f.title}",
    ]
    if result.concerns:
        lines.append("  Why it may not be worth the time:")
        lines += [f"    - {r.text} ({r.points})" for r in result.concerns]
    if result.strengths:
        lines.append("  In its favour:")
        lines += [f"    + {r.text} (+{r.points})" for r in result.strengths]
    lines += [f"    = {r.text}" for r in result.reasons if r.points == 0]
    return "\n".join(lines)


def as_json(result: Triage) -> dict[str, object]:
    return {
        "pr": f"{result.facts.repo}#{result.facts.number}",
        "title": result.facts.title,
        "author": result.facts.author,
        "score": result.score,
        "verdict": result.verdict.value,
        "reasons": [asdict(r) for r in result.reasons],
    }


def run_check(client: GitHubClient, refs: list[str], use_json: bool) -> int:
    results = [triage(client.fetch_facts(PullRequestRef.parse(ref))) for ref in refs]
    if use_json:
        print(json.dumps([as_json(r) for r in results], indent=2))
    else:
        print("\n\n".join(render(r) for r in results))
    return 0


def run_backtest(client: GitHubClient, repo_slug: str, limit: int, workers: int) -> int:
    owner, _, repo = repo_slug.partition("/")
    closed = client.outside_closed_prs(owner, repo, limit)

    def score(pr_number: int) -> Triage:
        return triage(
            client.fetch_facts(PullRequestRef(owner, repo, pr_number), check_policy=False)
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(score, [pr.number for pr in closed]))
    outcomes = tuple(
        Outcome(pr.number, result.verdict, result.score, pr.merged)
        for pr, result in zip(closed, results, strict=True)
        if not result.facts.is_regular
    )
    print(summarize(BacktestReport(outcomes), repo_slug))
    return 0


def run_serve(host: str, port: int) -> int:
    try:
        import uvicorn

        from pr_triage.app import AppError, create_app
    except ImportError:
        print("error: install the app extras: pip install 'pr-triage[app]'", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        app = create_app()
    except AppError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    uvicorn.run(app, host=host, port=port)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pr-triage",
        description="Tell maintainers which pull requests are worth reviewing, and why.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="Triage one or more pull requests")
    check.add_argument("prs", nargs="+", help="owner/repo#123 or a pull request URL")
    check.add_argument("--json", action="store_true", help="Print JSON")
    back = sub.add_parser("backtest", help="Test the verdicts on a repo's past closed PRs")
    back.add_argument("repo", help="owner/repo")
    back.add_argument("--limit", type=int, default=100, help="How many closed PRs (default 100)")
    back.add_argument("--workers", type=int, default=6, help="Parallel requests (default 6)")
    serve = sub.add_parser("serve", help="Run the GitHub App webhook server")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    args = parser.parse_args(argv)

    if args.command == "serve":
        return run_serve(args.host, args.port)

    try:
        client = GitHubClient()
    except GitHubError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    try:
        if args.command == "check":
            return run_check(client, args.prs, args.json)
        return run_backtest(client, args.repo, args.limit, args.workers)
    except (GitHubError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
