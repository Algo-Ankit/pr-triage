"""Entry point for Vercel, which looks for a top-level FastAPI ``app`` in main.py."""

import sys
from pathlib import Path

from fastapi import FastAPI

sys.path.insert(0, str(Path(__file__).parent / "src"))

from pr_triage.app import AppError, create_app  # noqa: E402

app = FastAPI(title="pr-triage", docs_url=None, redoc_url=None)

try:
    app.mount("/", create_app())
except AppError as error:
    # Deployed before the settings were added: say what is missing instead of crashing.
    problem = str(error)

    @app.get("/")
    def not_configured() -> dict[str, str]:
        return {"status": "not configured", "problem": problem}
