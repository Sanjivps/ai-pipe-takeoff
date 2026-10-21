"""End-to-end export checks on the synthetic drawing sets, through the REAL pipeline.

For several generated variants (rotated pages, CAD layers, half-size prints, existing work):
every counted drawing item is listed once in the Excel "Items" tab and the per-item CSV, the
items of each takeoff line add up to its quantity, every location lies on its sheet, and a
client template is filled with exactly the takeoff's lines with its totals row still summing
them.
"""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import jobs
from app.main import create_app
from e2e_helpers import run_document
from pipe_helpers import GENERATED

TEMPLATES = Path(__file__).resolve().parent / "fixtures" / "templates"
VARIANTS = ("set_basic", "plan_rotated", "plan_layers", "plan_halfsize")

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    data = tmp_path_factory.mktemp("exports-e2e-data")
    env = {
        "DATA_DIR": str(data),
        "DATABASE_URL": f"sqlite:///{data}/app.db",
        "LLM_DISABLED": "1",
        "ANTHROPIC_API_KEY": "",
        "FRONTEND_DIST": str(data / "no-dist"),
    }
    with pytest.MonkeyPatch.context() as mp:
        for k, v in env.items():
            mp.setenv(k, v)
        with TestClient(create_app()) as c:
            yield c
        jobs.wait_all(30)
        jobs.shutdown(wait=True)


_RUNS: dict = {}


@pytest.fixture(scope="module")
def runs(client):
    def get(name: str):
        if name not in _RUNS:
            _RUNS[name] = run_document(client, GENERATED / f"{name}.pdf", name)
        return _RUNS[name]

    yield get
    _RUNS.clear()


def _items_tab(content: bytes) -> list[dict]:
    ws = load_workbook(io.BytesIO(content))["Items"]
    head = [c.value for c in ws[1]]
    return [dict(zip(head, r)) for r in ws.iter_rows(min_row=2, values_only=True) if r[head.index("Item ID")]]


@pytest.mark.parametrize("include_existing", [False, True])
@pytest.mark.parametrize("name", VARIANTS)
def test_items_trace_every_quantity(client, runs, name, include_existing):
    run = runs(name)
    assert run.job["status"] == "done"
    q = f"?include_existing={'true' if include_existing else 'false'}"
    takeoff = run.takeoff_with_existing if include_existing else run.takeoff
    items = _items_tab(client.get(f"/api/projects/{run.project_id}/export.xlsx{q}").content)
    assert items, name

    for line in takeoff["lines"]:
        mine = [i for i in items if i["Takeoff Line"] == line["description"]]
        if line["category"] == "hanger" or (line.get("basis") and line.get("item_type") in ("riser", "coupling")):
            assert not mine  # derived from pipe length / riser marks: no drawing item rows of their own
            continue
        assert sum(i["Quantity"] for i in mine) == pytest.approx(line["quantity"], abs=0.05), line["description"]
        assert {i["Sheet"] for i in mine} == set(line["sheets"]), line["description"]
        # the classification columns repeat the line's own
        for i in mine:
            assert (i["System Code"], i["Size"], i["Existing"]) == (
                line["system"], line["size_label"], "Yes" if line["existing"] else "No")

    # each counted item once, and only items of this project's sheets
    ids = [i["Item ID"] for i in items]
    assert len(ids) == len(set(ids))
    known = {it["id"]: sid for sid, d in run.details.items() for kind in ("pipes", "fittings", "fixtures")
             for it in d[kind]}
    assert set(ids) <= set(known)
    sheets = {s["id"]: s for s in run.sheets}
    for i in items:  # locations lie on the sheet
        sheet = sheets[known[i["Item ID"]]]
        ppf = sheet["scale"]["pts_per_ft"] if i["Location Unit"].startswith("ft") else 1.0
        assert ppf and -1 <= i["X"] <= sheet["width"] / ppf + 1 and -1 <= i["Y"] <= sheet["height"] / ppf + 1

    text = client.get(f"/api/projects/{run.project_id}/export.csv{q}&detail=items&comments=false").content
    rows = list(csv.DictReader(io.StringIO(text.decode("utf-8-sig"))))
    assert sorted(r["Item ID"] for r in rows) == sorted(ids)


@pytest.mark.parametrize("name", ["set_basic", "plan_layers"])
def test_client_template_holds_every_line_and_its_totals(client, runs, name):
    run = runs(name)
    pid = run.project_id
    data = (TEMPLATES / "northwind_plumbing_estimate.xlsx").read_bytes()
    r = client.post(f"/api/projects/{pid}/export-template",
                    files={"file": ("northwind.xlsx", data, "application/octet-stream")})
    assert r.status_code == 201, r.text
    info = r.json()
    n = len(run.takeoff["lines"])
    assert info["line_count"] == n and info["rows_available"] == 5

    wb = load_workbook(io.BytesIO(client.get(f"/api/projects/{pid}/export.xlsx?template=1").content))
    ws = wb["Takeoff"]
    lines = run.takeoff["lines"]
    assert [ws.cell(6 + i, 4).value for i in range(n)] == [ln["description"] for ln in lines]
    assert [ws.cell(6 + i, 6).value for i in range(n)] == pytest.approx(
        [round(ln["quantity"], 2) if ln["unit"] == "LF" else int(round(ln["quantity"])) for ln in lines])
    total = 6 + n
    assert ws.cell(total, 1).value == "TOTAL"
    assert ws.cell(total, 8).value == f"=SUM(H6:H{total - 1})"
    assert wb["Cover"]["B8"].value == f"=Takeoff!H{total}"
    items = wb["Takeoff Items"]
    assert items.max_row >= 2 and items["A1"].value == "Takeoff Line"
    assert client.delete(f"/api/projects/{pid}/export-template").status_code == 204


def test_exports_have_no_pricing_by_default(client, runs):
    run = runs("set_basic")
    assert run.takeoff["summary"]["total_cost"] is None
    text = client.get(f"/api/projects/{run.project_id}/export.csv?comments=false").content.decode("utf-8-sig")
    assert not re.search(r"Cost", text.splitlines()[0])
