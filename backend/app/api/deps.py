"""Shared FastAPI dependencies and lookup helpers for the routers."""
from __future__ import annotations

from typing import Annotated, TypeVar

from fastapi import Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Document, Fitting, Fixture, Job, Pipe, Project, Sheet
from app.services.errors import NotFound

DB = Annotated[Session, Depends(get_db)]

T = TypeVar("T", Project, Document, Sheet, Pipe, Fitting, Fixture, Job)

_LABELS = {
    Project: "Project",
    Document: "Document",
    Sheet: "Sheet",
    Pipe: "Pipe",
    Fitting: "Fitting",
    Fixture: "Fixture",
    Job: "Job",
}


def get_or_404(session: Session, model: type[T], id_: str) -> T:
    obj = session.get(model, id_) if isinstance(id_, str) and len(id_) <= 64 else None
    if obj is None:
        raise NotFound(f"{_LABELS[model]} not found")
    return obj
