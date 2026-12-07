# pr-triage

Maintainers now get more pull requests than they can review, many of them written by AI agents. `pr-triage` looks at each incoming pull request and says whether it is worth a maintainer's time: **review**, **maybe** or **skip**. Every verdict comes with reasons in plain words.

It only uses what is known when a pull request is opened, such as whether it fixes a tracked issue, whether someone else is already working on it, whether it adds tests, whether checks pass, how big it is, and whether the project accepts outside pull requests at all. Being a first-time contributor is never a penalty on its own.

## Try it

```bash
uv run pr-triage check owner/repo#123
uv run pr-triage check https://github.com/owner/repo/pull/123 --json
```

## Check how well it works on a real project

`backtest` scores a repository's recent closed pull requests from outside contributors and compares the verdicts with what the maintainers actually did (merged or not):

```bash
uv run pr-triage backtest owner/repo --limit 200
```

Authentication uses `GITHUB_TOKEN`, `GH_TOKEN`, or `gh auth token`.

## Status

Early prototype, rule-based. Planned next: a GitHub App that labels new pull requests and keeps a "worth reviewing" queue, and a learned model trained on merged versus closed pull requests across many projects.

## License

MIT
