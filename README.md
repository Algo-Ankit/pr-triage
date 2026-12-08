<img src="logo.png" alt="PRTriage logo" width="96" align="right" />

# PRTriage

[![tests](https://github.com/Algo-Ankit/pr-triage/actions/workflows/tests.yml/badge.svg)](https://github.com/Algo-Ankit/pr-triage/actions/workflows/tests.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Maintainers now get more pull requests than they can review, many of them written by AI agents. `pr-triage` looks at each incoming pull request and says whether it is worth a maintainer's time: **review**, **maybe** or **skip**. Every verdict comes with reasons in plain words.

It only uses what is known when a pull request is opened, such as whether it fixes a tracked issue, whether someone else is already working on it, whether it adds tests, whether checks pass, how big it is, and whether the project accepts outside pull requests at all. Being a first-time contributor is never a penalty on its own.

## Install the app (free, one click)

<a href="https://github.com/apps/prtriage/installations/new"><img src="https://img.shields.io/badge/Install%20PRTriage-on%20GitHub-1F883D?style=for-the-badge&logo=github" alt="Install PRTriage on GitHub" /></a>

<img src="docs/marketplace/shot-1-review.png" alt="Example PRTriage comment marking a pull request worth reviewing" width="49%" /> <img src="docs/marketplace/shot-2-skip.png" alt="Example PRTriage comment explaining why a pull request likely needs work" width="49%" />

Pick the repositories you want sorted. From then on, every new pull request from an outside contributor gets one label (`triage: review`, `triage: maybe` or `triage: skip`) and one comment with the reasons. Filter by `triage: review` to see your queue.

### What it can and can't do

| | |
|---|---|
| **Can** | Read pull request details, linked issues, check results and your `CONTRIBUTING.md`. Add a label and a comment on pull requests. |
| **Can't** | Change code, push or merge (it has no write access to code), touch your settings, or see secrets. |
| **Never does** | Close, approve or edit pull requests. The code only ever adds a label and writes one comment. |
| **Stores** | Nothing. Each pull request is scored and forgotten; there is no database. |
| **Leaves alone** | Pull requests from owners, members, collaborators and regular contributors. |

Read the full [privacy policy](PRIVACY.md). Need help? See [SUPPORT.md](SUPPORT.md). You can remove the app at any time from your GitHub settings (Settings → Applications). All the code is in this repository, so you can also run your own copy (see below), for example with labels only and no comments.

## Try it from the command line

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

## Run your own copy of the app

The app sorts every new pull request from outside contributors automatically:

- It adds one label: `triage: review`, `triage: maybe` or `triage: skip`. Filter by `triage: review` and you have the queue of pull requests worth your time.
- It posts one comment with the reasons, and edits that same comment when the pull request changes.
- It leaves pull requests from the team and from regular contributors alone.
- A maintainer can comment `/pr-triage` on any pull request to rescore it.

### 1. Register the app

On GitHub: **Settings → Developer settings → GitHub Apps → New GitHub App**.

| Setting | Value |
|---|---|
| Webhook URL | `https://<your-server>/webhook` |
| Webhook secret | any long random string |
| Repository permissions | Pull requests: Read and write · Issues: Read and write · Contents: Read · Checks: Read · Commit statuses: Read · Metadata: Read |
| Subscribe to events | Pull request · Issue comment |

Then generate a private key (a `.pem` file) and note the App ID.

### 2. Run the server

Easiest: import this repository into [Vercel](https://vercel.com/new) (free). It finds `main.py` on its own. Add `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY` (the whole PEM text) and `GITHUB_WEBHOOK_SECRET` as environment variables, then redeploy. Opening the deployment URL shows `{"status": "ok"}` once everything is set.

Or run it yourself:

```bash
pip install "pr-triage[app]"
export GITHUB_APP_ID=123456
export GITHUB_APP_PRIVATE_KEY_PATH=./pr-triage.private-key.pem   # or GITHUB_APP_PRIVATE_KEY with the PEM text
export GITHUB_WEBHOOK_SECRET=...
pr-triage serve --port 8000
```

Or with Docker:

```bash
docker build -t pr-triage .
docker run -p 8000:8000 -e GITHUB_APP_ID -e GITHUB_APP_PRIVATE_KEY -e GITHUB_WEBHOOK_SECRET pr-triage
```

Set `PR_TRIAGE_COMMENTS=off` to only add labels, without comments.

### 3. Install it

Install the app on the repositories you maintain. New and updated pull requests get sorted from then on.

## Results so far

Backtests on recent closed pull requests from outside contributors (team members and regular contributors left out):

| Repository | PRs | "review" merged | "skip" merged | Reviews saved by skipping | Merged PRs it would skip |
|---|---|---|---|---|---|
| streamlit/streamlit | 14 | 8 of 8 | 0 of 5 | 36% | 0 |
| langchain-ai/langchain | 149 | 14 of 14 | 2 of 34 | 23% | 2 |

The "review" verdict has been right every time so far. The "maybe" group is still too large on busy projects; tuning it is the next step.

## Status

Early prototype, rule-based, with a CLI and a GitHub App. Planned next: tune the "maybe" group on busy projects, and a learned model trained on merged versus closed pull requests across many projects.

## License

MIT
