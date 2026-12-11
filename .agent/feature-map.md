# Feature map

Every user-facing feature, written from the user's side, with the cheapest way
to prove it works. Agents use this to verify; reviewers check the evidence
against it. Keep one line per feature.

| Feature | How a user reaches it | Proof (command, URL or steps) | Evidence to attach |
| --- | --- | --- | --- |
| Score one PR from the CLI | `pr-triage check owner/repo#N` | `uv run pytest -q tests/test_triage.py` | test output |
| Label and comment on new outside PRs | GitHub App webhook | `uv run pytest -q tests/test_app.py` | test output |
