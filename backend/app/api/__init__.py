"""HTTP routers (mounted under ``/api`` by ``app.main.create_app``)."""
from __future__ import annotations

from fastapi import APIRouter

from app.api import auth, documents, history, items, meta, projects, sheets, takeoff, users

api_router = APIRouter()
for _module in (meta, auth, users, projects, documents, sheets, items, takeoff, history):
    api_router.include_router(_module.router)

__all__ = ["api_router"]
