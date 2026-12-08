"""Entry point for Vercel, which looks for a FastAPI ``app`` in main.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from fastapi import FastAPI  # noqa: E402

from pr_triage.app import AppError, create_app  # noqa: E402

try:
    app = create_app()
except AppError as error:
    # Deployed before the settings were added: say what is missing instead of crashing.
    app = FastAPI(title="pr-triage (not configured)")
    problem = str(error)

    @app.get("/")
    def not_configured() -> dict[str, str]:
        return {"status": "not configured", "problem": problem}
