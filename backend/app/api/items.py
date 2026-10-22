"""Takeoff items: pipes, fittings, fixtures (CRUD), bulk operations and count-by-example."""
from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.api.deps import DB, get_or_404
from app.models import Fitting, Fixture, Pipe, Sheet
from app.schemas import (
    BulkItems,
    FindSimilarRequest,
    FindSimilarResult,
    FittingCreate,
    FittingOut,
    FittingUpdate,
    FixtureCreate,
    FixtureOut,
    FixtureUpdate,
    ItemsRestore,
    PipeCreate,
    PipeOut,
    PipeUpdate,
    SheetDetail,
)
from app.services import find_similar as find_similar_service
from app.services import items
from app.services.serializers import fitting_out, fixture_out, pipe_out, sheet_detail

router = APIRouter(tags=["items"])

NO_CONTENT = status.HTTP_204_NO_CONTENT


# -------------------------------------------------------------------------- pipes

@router.post("/sheets/{sheet_id}/pipes", response_model=PipeOut, status_code=status.HTTP_201_CREATED)
def create_pipe(sheet_id: str, body: PipeCreate, session: DB) -> PipeOut:
    sheet = get_or_404(session, Sheet, sheet_id)
    pipe = items.create_pipe(session, sheet, body)
    session.commit()
    return pipe_out(pipe)


@router.patch("/pipes/{pipe_id}", response_model=PipeOut)
def update_pipe(pipe_id: str, body: PipeUpdate, session: DB) -> PipeOut:
    pipe = items.update_pipe(session, get_or_404(session, Pipe, pipe_id), body)
    session.commit()
    return pipe_out(pipe)


@router.delete("/pipes/{pipe_id}", status_code=NO_CONTENT)
def delete_pipe(pipe_id: str, session: DB) -> Response:
    items.delete_pipe(session, get_or_404(session, Pipe, pipe_id))
    session.commit()
    return Response(status_code=NO_CONTENT)


# ----------------------------------------------------------------------- fittings

@router.post("/sheets/{sheet_id}/fittings", response_model=FittingOut, status_code=status.HTTP_201_CREATED)
def create_fitting(sheet_id: str, body: FittingCreate, session: DB) -> FittingOut:
    sheet = get_or_404(session, Sheet, sheet_id)
    fitting = items.create_fitting(session, sheet, body)
    session.commit()
    return fitting_out(fitting)


@router.patch("/fittings/{fitting_id}", response_model=FittingOut)
def update_fitting(fitting_id: str, body: FittingUpdate, session: DB) -> FittingOut:
    fitting = items.update_fitting(session, get_or_404(session, Fitting, fitting_id), body)
    session.commit()
    return fitting_out(fitting)


@router.delete("/fittings/{fitting_id}", status_code=NO_CONTENT)
def delete_fitting(fitting_id: str, session: DB) -> Response:
    items.delete_fitting(session, get_or_404(session, Fitting, fitting_id))
    session.commit()
    return Response(status_code=NO_CONTENT)


# ----------------------------------------------------------------------- fixtures

@router.post("/sheets/{sheet_id}/fixtures", response_model=FixtureOut, status_code=status.HTTP_201_CREATED)
def create_fixture(sheet_id: str, body: FixtureCreate, session: DB) -> FixtureOut:
    sheet = get_or_404(session, Sheet, sheet_id)
    fixture = items.create_fixture(session, sheet, body)
    session.commit()
    return fixture_out(fixture)


@router.patch("/fixtures/{fixture_id}", response_model=FixtureOut)
def update_fixture(fixture_id: str, body: FixtureUpdate, session: DB) -> FixtureOut:
    fixture = items.update_fixture(session, get_or_404(session, Fixture, fixture_id), body)
    session.commit()
    return fixture_out(fixture)


@router.delete("/fixtures/{fixture_id}", status_code=NO_CONTENT)
def delete_fixture(fixture_id: str, session: DB) -> Response:
    items.delete_fixture(session, get_or_404(session, Fixture, fixture_id))
    session.commit()
    return Response(status_code=NO_CONTENT)


# ------------------------------------------------------------------ bulk / similar

@router.post("/sheets/{sheet_id}/items/bulk", response_model=SheetDetail)
def bulk_items(sheet_id: str, body: BulkItems, session: DB) -> SheetDetail:
    sheet = get_or_404(session, Sheet, sheet_id)
    items.apply_bulk(session, sheet, body)
    session.commit()
    return sheet_detail(session, sheet)


@router.post("/sheets/{sheet_id}/items/restore", response_model=SheetDetail)
def restore_items(sheet_id: str, body: ItemsRestore, session: DB) -> SheetDetail:
    """Undo of a delete: the deleted items back with their ids, source and confidence."""
    sheet = get_or_404(session, Sheet, sheet_id)
    items.restore_items(session, sheet, body)
    session.commit()
    return sheet_detail(session, sheet)


@router.post("/sheets/{sheet_id}/fixtures/find-similar", response_model=FindSimilarResult)
def find_similar(sheet_id: str, body: FindSimilarRequest, session: DB) -> FindSimilarResult:
    sheet = get_or_404(session, Sheet, sheet_id)
    result = find_similar_service.find_similar(session, sheet, body)
    session.commit()
    return result
