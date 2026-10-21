"""Validation against an estimator's manual takeoff: upload, column mapping, comparison, exports."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, File, Form, Response, UploadFile, status
from fastapi.responses import FileResponse

from app.api.deps import DB, get_or_404
from app.models import Project
from app.models_benchmark import Benchmark
from app.schemas_benchmark import BenchmarkDetail, BenchmarkOut, BenchmarkUpdate, Comparison
from app.services import benchmarks as service
from app.services.errors import NotFound
from app.services.takeoff import slug

router = APIRouter(tags=["benchmarks"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
#: The report is a standalone page: no scripts, no external loads (it shows uploaded text).
REPORT_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"


def _benchmark(session, benchmark_id: str) -> Benchmark:
    bm = session.get(Benchmark, benchmark_id) if isinstance(benchmark_id, str) and len(benchmark_id) <= 64 else None
    if bm is None:
        raise NotFound("Manual takeoff not found")
    return bm


def _filename(project_name: str, kind: str, suffix: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"{slug(project_name)}-{kind}-{stamp}.{suffix}"


@router.get("/projects/{project_id}/benchmarks", response_model=list[BenchmarkOut])
def list_benchmarks(project_id: str, session: DB) -> list[BenchmarkOut]:
    project = get_or_404(session, Project, project_id)
    return service.list_benchmarks(session, project)


@router.post("/projects/{project_id}/benchmarks", response_model=BenchmarkDetail, status_code=status.HTTP_201_CREATED)
def upload_benchmark(
    project_id: str, session: DB, file: UploadFile = File(...), name: Optional[str] = Form(default=None)
) -> BenchmarkDetail:
    project = get_or_404(session, Project, project_id)
    bm = service.create(session, project, file.file, file.filename, name)
    return service.benchmark_detail(bm)


@router.get("/benchmarks/{benchmark_id}", response_model=BenchmarkDetail)
def get_benchmark(benchmark_id: str, session: DB) -> BenchmarkDetail:
    return service.benchmark_detail(_benchmark(session, benchmark_id))


@router.patch("/benchmarks/{benchmark_id}", response_model=BenchmarkDetail)
def update_benchmark(benchmark_id: str, body: BenchmarkUpdate, session: DB) -> BenchmarkDetail:
    bm = service.update(session, _benchmark(session, benchmark_id), body)
    return service.benchmark_detail(bm)


@router.delete("/benchmarks/{benchmark_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_benchmark(benchmark_id: str, session: DB) -> Response:
    service.delete(session, _benchmark(session, benchmark_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/benchmarks/{benchmark_id}/file")
def benchmark_file(benchmark_id: str, session: DB) -> FileResponse:
    bm = _benchmark(session, benchmark_id)
    path = service.source_path(bm)
    if not path.is_file():
        raise NotFound("The uploaded file is no longer on the server")
    media = "text/csv" if bm.stored_name.endswith(".csv") else XLSX
    return FileResponse(path, media_type=media, filename=bm.filename, headers={"Cache-Control": "no-store"})


@router.get("/benchmarks/{benchmark_id}/comparison", response_model=Comparison)
def get_comparison(benchmark_id: str, session: DB) -> Comparison:
    return service.comparison(session, _benchmark(session, benchmark_id)).comparison


@router.get("/benchmarks/{benchmark_id}/comparison.xlsx")
def comparison_xlsx(benchmark_id: str, session: DB) -> Response:
    run = service.comparison(session, _benchmark(session, benchmark_id))
    return Response(
        content=service.comparison_xlsx(run),
        media_type=XLSX,
        headers={
            "Content-Disposition": f'attachment; filename="{_filename(run.project.name, "comparison", "xlsx")}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/benchmarks/{benchmark_id}/report")
def feasibility_report(
    benchmark_id: str, session: DB, format: Literal["html", "md"] = "html", download: bool = False
) -> Response:
    run = service.comparison(session, _benchmark(session, benchmark_id))
    body = service.report(session, run, format)
    media = "text/markdown; charset=utf-8" if format == "md" else "text/html; charset=utf-8"
    headers = {"Cache-Control": "no-store", "Content-Security-Policy": REPORT_CSP, "X-Content-Type-Options": "nosniff"}
    if download or format == "md":
        name = _filename(run.project.name, "feasibility-report", "md" if format == "md" else "html")
        headers["Content-Disposition"] = f'attachment; filename="{name}"'
    return Response(content=body.encode("utf-8"), media_type=media, headers=headers)
