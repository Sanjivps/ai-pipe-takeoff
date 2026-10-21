"""ORM table for manual takeoffs uploaded for validation (``benchmarks``).

One row per uploaded estimator takeoff (.xlsx / .csv). The file itself is kept under
``$DATA_DIR/projects/{project_id}/benchmarks/{id}/`` (removed with the project); the row
holds how it is read (``mapping``), the lines read from it (``lines``, replaced wholesale
whenever the mapping changes) and the comparison settings. Deleting the project deletes
its benchmarks (``ON DELETE CASCADE``).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base, new_id, utcnow


class Benchmark(Base):
    __tablename__ = "benchmarks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(300))
    filename: Mapped[str] = mapped_column(String(300))
    #: Stored file name inside the benchmark directory (``source.xlsx`` / ``source.csv``).
    stored_name: Mapped[str] = mapped_column(String(50))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[Optional[str]] = mapped_column(String(64))
    mapping: Mapped[list[Any]] = mapped_column(default=list)  # [WorksheetMapping]
    settings: Mapped[dict[str, Any]] = mapped_column(default=dict)  # BenchmarkSettings (explicit values only)
    lines: Mapped[list[Any]] = mapped_column(default=list)  # [ManualLine]
    stats: Mapped[dict[str, Any]] = mapped_column(default=dict)  # BenchmarkStats
    warnings: Mapped[list[Any]] = mapped_column(default=list)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
