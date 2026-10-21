"""HTTP routers (mounted under ``/api`` by ``app.main.create_app``)."""
from __future__ import annotations

from fastapi import APIRouter

from app.api import documents, items, meta, projects, sheets, takeoff

api_router = APIRouter()
for _module in (meta, projects, documents, sheets, items, takeoff):
    api_router.include_router(_module.router)

__all__ = ["api_router"]
