"""API app = the existing ncaab_machine.api app + /api/injuries/*  (uvicorn ncaab.injuries.api_app:app). No edit to api.py."""
from ncaab_machine.api import app  # noqa: F401
from .api_router import router

app.include_router(router)
