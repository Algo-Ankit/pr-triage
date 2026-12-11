# AGENTS.md

Keep this file under 40 lines. Anything a tool can check lives in a check, not here.

## Commands
- All checks, quiet: `bash scripts/agent/agent-check.sh`
- Run the app: `uv run pr-triage check owner/repo#123`
- One test: `uv run pytest -q tests/test_triage.py -k NAME`

## How to work
- Find before you read: code graph (Graphify) or `rg -l`, then read only the lines you need.
- One task, one small PR. Done means agent-check is green and the feature-map proof passes.
- When I correct you, run the correction-to-check skill: the fix is a check, not a line here.
- No comments that explain workarounds. Fix the cause or add a check.
- Start with the agent-loop skill; it names the one skill each step needs.
- Delegate wide reads (logs, big files, many search hits) to a subagent that returns a summary.

## Map
- Features and how to prove them: .agent/feature-map.md
- Banned patterns: .agent/banned-patterns.tsv
- Architecture rules: scoring stays pure in `src/pr_triage/scoring.py`; GitHub calls only in `github.py`; the app only adds a label and one comment, never closes, approves or edits.
