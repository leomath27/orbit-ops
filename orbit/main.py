"""ASGI entrypoint: `uvicorn orbit.main:app` (DATABASE_URL selects SQLite or PostgreSQL)."""
from .api import create_app

app = create_app()
