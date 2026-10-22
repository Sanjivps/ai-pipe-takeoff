"""Shared FastAPI dependencies and lookup helpers for the routers."""
from __future__ import annotations

from typing import Annotated, TypeVar

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Document, Fitting, Fixture, Job, Pipe, Project, Sheet
from app.services.errors import NotFound


def get_request_db(request: Request, session: Session = Depends(get_db)) -> Session:
    """The request's DB session, with the signed-in user bound for the change history."""
    from app.services.audit import bind_request

    bind_request(session, request)
    return session


DB = Annotated[Session, Depends(get_request_db)]

T = TypeVar("T", Project, Document, Sheet, Pipe, Fitting, Fixture, Job)

_LABELS = {  # how a missing row reads in "This … no longer exists."
    Project: "project",
    Document: "drawing set",
    Sheet: "sheet",
    Pipe: "pipe",
    Fitting: "fitting",
    Fixture: "fixture",
    Job: "analysis",
}


def get_or_404(session: Session, model: type[T], id_: str) -> T:
    obj = session.get(model, id_) if isinstance(id_, str) and len(id_) <= 64 else None
    if obj is None:
        raise NotFound(f"This {_LABELS[model]} no longer exists. Reload the page to see the latest.")
    return obj
