# Privacy policy

_Last updated: 8 December 2026_

PRTriage is a free, open-source GitHub App. This page explains what it sees and what happens to it.

## What PRTriage reads

When a pull request is opened or updated in a repository where you installed the app, GitHub sends PRTriage a notification. To score that pull request, PRTriage reads from the GitHub API:

- the pull request's title, description, size, changed file names, draft status and check results
- the issues it links to, their labels and assignees, and other pull requests for the same issues
- how many pull requests the author has had merged in that repository before
- the repository's `CONTRIBUTING.md`, to see whether it accepts outside pull requests

It does not read the contents of your code files.

## What PRTriage writes

One label (`triage: review`, `triage: maybe` or `triage: skip`) and one comment on the pull request. Nothing else.

## What PRTriage stores

Nothing. There is no database. Each pull request is scored in memory and the result is written back to GitHub as the label and comment.

The server runs on Vercel. Like any web host, Vercel keeps short-lived request logs. PRTriage's own log lines contain only the repository name, pull request number, verdict and score, and are kept for Vercel's standard log retention period.

PRTriage does not use cookies, analytics or tracking, and never sells or shares data.

## Removing the app

Uninstall PRTriage at any time from **GitHub → Settings → Applications → Installed GitHub Apps**. Its labels and comments stay on your pull requests until you delete them.

## Contact

Questions about privacy: [open an issue](https://github.com/Algo-Ankit/pr-triage/issues). For anything sensitive, use [private security reporting](https://github.com/Algo-Ankit/pr-triage/security/advisories/new).
