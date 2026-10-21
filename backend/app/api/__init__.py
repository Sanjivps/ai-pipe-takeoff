"""HTTP routers (mounted under ``/api`` by ``app.main.create_app``)."""
from __future__ import annotations

from fastapi import APIRouter

from app.api import (
    auth,
    benchmarks,
    documents,
    exports,
    find_similar,
    history,
    items,
    meta,
    projects,
    risers,
    sheets,
    specs,
    takeoff,
    users,
)

api_router = APIRouter()
for _module in (meta, auth, users, projects, documents, sheets, items, find_similar, takeoff, exports, history, benchmarks,
                specs, risers):
    api_router.include_router(_module.router)

__all__ = ["api_router"]
