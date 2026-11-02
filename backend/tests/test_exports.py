"""Export upgrades: pricing hidden by default, source references (Items tab / CSV), the
approval stamp, consistent technical classifications and client Excel templates.

Pure-function tests use the takeoff factories (tests/takeoff_helpers.py); API tests run the
service against the fake pipeline (tests/api_helpers.py). The client templates are the
synthetic forms in tests/fixtures/templates/ (built by build_templates.py there).
"""
from __future__ import annotations

import csv
import io
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.hyperlink import Hyperlink

import pdf_testkit as kit
from api_helpers import make_pdf, standard_pipeline, upload, wait_job
from app import jobs
from app.main import create_app
from app.schemas_exports import ExportTemplate
from app.takeoff import export_template as et
from app.takeoff.compute import build_takeoff
from app.takeoff.export import csv_columns, to_csv, to_marked_pdf, to_xlsx
from app.takeoff.export_items import ITEM_COLUMNS, item_rows, items_csv
from app.takeoff.report import approval_stamp, is_priced, without_pricing
from takeoff_helpers import NO_SCALE, NTS, fitting, fixture, pipe, settings, sheet, view

TEMPLATES = Path(__file__).resolve().parent / "fixtures" / "templates"
APPROVED_AT = datetime(2026, 10, 20, 15, 30, tzinfo=timezone.utc)


def _approval(**kw):
    base = dict(approved=True, stale=False, approved_by="Dana Ruiz", approved_at=APPROVED_AT, note=None)
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture()
def project():
    """Two sheets with every kind of item, prices, a riser view, existing and hand-drawn work."""
    s1 = sheet("P1.0", page_index=0, title="PLUMBING PLAN", views=[view(1, bbox=(0, 0, 900, 792))])
    s2 = sheet("P1.1", page_index=1, title="WASTE & VENT",
               views=[view(1, bbox=(0, 0, 600, 792)), view(2, "riser", bbox=(600, 0, 1224, 792), scale=NTS)])
    s3 = sheet("P9.9", page_index=2, included=False)
    pipes = [
        pipe(s1.id, 30.0, "SAN", 4.0, points=((100, 100), (640, 100)), view_id=1),
        pipe(s1.id, 12.5, "VENT", 2.0, points=((100, 200), (100, 425))),
        pipe(s2.id, 22.0, "VENT", 2.0, points=((50, 50), (50, 446))),
        pipe(s1.id, 40.0, "CW", 0.75, existing=True),
        pipe(s2.id, None, "SAN", 3.0, view_id=2),  # NTS riser: unmeasured
        pipe(s2.id, 8.0, "CW", 0.75, view_id=2),  # auto pipe in a riser: repeats the plan
        pipe(s2.id, 6.0, "CW", 0.75, view_id=2, source="manual", points=((700, 100), (700, 208))),  # hand-drawn riser
        pipe(s3.id, 99.0, "SAN", 4.0),  # excluded sheet
    ]
    pipes[1] = pipes[1].model_copy(update={"status": "verified"})
    pipes[2] = pipes[2].model_copy(update={"status": "edited", "confidence": 0.7})
    fittings = [
        fitting(s1.id, "tee", "SAN", 4.0, 2.0, x=640, y=100),
        fitting(s2.id, "elbow_90", "VENT", 2.0, x=50, y=446),
        fitting(s2.id, "elbow_90", "VENT", 2.0, x=650, y=50, view_id=2),  # riser: not counted
        fitting(s1.id, "elbow_90", "CW", 0.75, existing=True),
    ]
    fixtures = [fixture(s1.id, "water_closet", "WC"), fixture(s2.id, "floor_drain", "FD", bbox=(90, 90, 110, 110)),
                fixture(s2.id, "floor_drain", "FD", source="manual")]
    st = settings(waste_factor_pct=10.0, hanger_spacing_ft=8.0, fitting_unit_cost={"tee": 12.5})
    t = build_takeoff("proj", [s1, s2, s3], pipes, fittings, fixtures, st)
    return SimpleNamespace(sheets=[s1, s2, s3], pipes=pipes, fittings=fittings, fixtures=fixtures, settings=st, t=t)


def _rows(p, t=None, **kw):
    return item_rows(t or p.t, p.sheets, p.pipes, p.fittings, p.fixtures, p.settings, **kw)


# ================================================================== approval stamp

class TestApprovalStamp:
    def test_variants(self):
        assert approval_stamp(None).text == "DRAFT — not approved"
        assert approval_stamp(_approval(approved=False)).state == "draft"
        ok = approval_stamp(_approval())
        assert (ok.state, ok.text) == ("approved", "APPROVED by Dana Ruiz on 2026-10-20")
        stale = approval_stamp(_approval(stale=True))
        assert stale.state == "changed"
        assert stale.text == "CHANGED SINCE APPROVAL — approved by Dana Ruiz on 2026-10-20"

    def test_open_review_work_at_approval(self):
        open_ = approval_stamp(_approval(open_sheets=3, open_items=38))
        assert open_.text == (
            "APPROVED, REVIEW OPEN by Dana Ruiz on 2026-10-20 — open at approval: 38 items to review, "
            "3 sheets not reviewed"
        )
        assert open_.headline == "APPROVED, REVIEW OPEN by Dana Ruiz on 2026-10-20"
        # still an approval, drawn in the changed stamp's amber; a clean approval stays green
        assert (open_.state, open_.tone) == ("approved", "changed")
        assert approval_stamp(_approval()).tone == "approved"
        assert approval_stamp(_approval(approved=False)).tone == "draft"
        one = approval_stamp(_approval(open_sheets=1))
        assert one.text.endswith("— open at approval: 1 sheet not reviewed")
        # nothing open, or an approval recorded before the counts were kept: no qualifier
        assert approval_stamp(_approval(open_sheets=0, open_items=0)).open_work is None
        # a changed takeoff says so; the old open work is not the point any more
        assert "open at approval" not in approval_stamp(_approval(stale=True, open_items=4)).text

    def test_dates_are_the_sites_day_not_utcs(self, monkeypatch):
        """7:32 PM CDT on Oct 21 is 00:32 UTC on Oct 22: every export dates it Oct 21."""
        from datetime import datetime, timezone

        from app import timefmt
        from app.config import reset_settings
        from app.takeoff import export as export_lib

        evening = datetime(2026, 10, 22, 0, 32, tzinfo=timezone.utc)
        assert approval_stamp(_approval(approved_at=evening)).text == "APPROVED by Dana Ruiz on 2026-10-21"
        assert export_lib._date_text(evening) == "2026-10-21 19:32 CDT"
        assert timefmt.long_day_text(evening.replace(tzinfo=None)) == "Oct 21, 2026"  # stored naive UTC
        monkeypatch.setenv("DISPLAY_TIMEZONE", "UTC")
        reset_settings()
        try:
            assert export_lib._date_text(evening) == "2026-10-22 00:32 UTC"
            monkeypatch.setenv("DISPLAY_TIMEZONE", "Not/AZone")
            reset_settings()
            assert approval_stamp(_approval(approved_at=evening)).text.endswith("on 2026-10-22")  # falls back to UTC
        finally:
            monkeypatch.delenv("DISPLAY_TIMEZONE")
            reset_settings()

    def test_dicts_iso_dates_and_missing_parts(self):
        assert approval_stamp({"approved": True, "approved_at": "2026-10-20T08:00:00+00:00"}).text == \
            "APPROVED on 2026-10-20"
        assert approval_stamp({"approved": True}).text == "APPROVED"
        stamp = approval_stamp(_approval(approved_by="  Dana\nRuiz ", note="Bid set rev 2\r\n"))
        assert stamp.text == "APPROVED by Dana Ruiz on 2026-10-20" and stamp.note == "Bid set rev 2"


# ================================================================== pricing

class TestPricing:
    def test_without_pricing_blanks_every_cost_and_keeps_quantities(self, project):
        t = project.t
        assert is_priced(t) and t.summary.total_cost == pytest.approx(12.5)
        bare = without_pricing(t)
        assert not is_priced(bare)
        assert all(line.unit_cost is None and line.extended_cost is None for line in bare.lines)
        assert [line.quantity for line in bare.lines] == [line.quantity for line in t.lines]
        assert bare.summary.total_pipe_ft == t.summary.total_pipe_ft
        assert without_pricing(bare) is bare

    def test_csv_columns_without_pricing(self, project):
        assert "Unit Cost" not in csv_columns(False) and "Extended Cost" not in csv_columns(False)
        rows = list(csv.reader(io.StringIO(to_csv(project.t, pricing=False).decode("utf-8-sig"))))
        assert tuple(rows[0]) == csv_columns(False)
        assert all(len(r) == len(rows[0]) for r in rows)

    def test_xlsx_without_pricing_has_no_cost_columns_or_total(self, project):
        wb = load_workbook(io.BytesIO(to_xlsx(project.t, "Redwood", project.sheets, pricing=False)))
        for name in ("Pipe", "Fittings", "Fixtures"):
            headers = [c.value for c in wb[name][1]]
            assert not any("Cost" in h or "($)" in h for h in headers if h), (name, headers)
        labels = [r[0] for r in wb["Summary"].iter_rows(min_col=1, max_col=1, values_only=True)]
        assert "Total priced cost" not in labels

    def test_xlsx_with_pricing_keeps_cost_columns(self, project):
        wb = load_workbook(io.BytesIO(to_xlsx(project.t, "Redwood", project.sheets, pricing=True)))
        assert "Unit Cost ($/LF)" in [c.value for c in wb["Pipe"][1]]
        assert "Extended ($)" in [c.value for c in wb["Fittings"][1]]


# ================================================================== classifications

class TestClassifications:
    def test_every_tab_carries_codes_sizes_material_type_and_existing(self, project):
        t = project.t
        wb = load_workbook(io.BytesIO(to_xlsx(t, "Redwood", project.sheets, item_rows=_rows(project))))

        def table(name):
            ws = wb[name]
            head = [c.value for c in ws[1]]
            return head, [dict(zip(head, r)) for r in ws.iter_rows(min_row=2, values_only=True) if r[0] not in
                          (None, "Total", "No items")]

        head, pipes = table("Pipe")
        assert {"System", "System Code", "Size", "Material", "Existing"} <= set(head)
        assert {r["System Code"] for r in pipes} == {ln.system for ln in t.lines if ln.category == "pipe"}
        head, fits = table("Fittings")
        assert {"System", "System Code", "Fitting", "Size", "Branch / Reduced", "Existing"} <= set(head)
        assert "Type Code" not in head  # the fitting in words; the code (elbow_90) is on Items only
        tee = next(r for r in fits if r["Fitting"] == "Tee")
        assert (tee["System Code"], tee["Size"], tee["Branch / Reduced"]) == ("SAN", '4"', '2"')
        head, fixtures = table("Fixtures")
        assert "Tag" in head and "Type Code" not in head and {r["Tag"] for r in fixtures} == {"WC"}
        assert {r["Sub-category"] for r in fixtures} == {"Fixture"}
        head, specialties = table("Valves & Specialties")  # a floor drain is a specialty
        assert {"Kind", "System", "Size", "Item", "Tag"} <= set(head) and {r["Tag"] for r in specialties} == {"FD"}
        assert "Material" in table("Fittings")[0] and "Material" in table("Hangers")[0]
        head, hangers = table("Hangers")
        assert "System Code" in head and all(r["System Code"] for r in hangers)
        head, _ = table("Items")
        assert {"System Code", "System", "Material", "Size", "Size 2", "Item Type", "Existing", "Tag"} <= set(head)

    def test_columns_keep_the_positions_of_earlier_exports(self):
        """A spreadsheet reading a tab's columns by position keeps working: the columns that are
        always there come first, those of the exports before 1.0 in their order; Basis and
        Needs Data (only when a line has one) come last."""
        from app.takeoff import export as E

        earlier = {
            "Pipe": ["System", "System Code", "Size", "Material", "Description", "Existing", "LF", "Waste",
                     "LF w/ Waste", "Sticks", "Unit Cost ($/LF)", "Extended ($)", "Sheets"],
            "Fittings": ["System", "System Code", "Fitting", "Size", "Branch / Reduced", "Description", "Existing",
                         "Qty (EA)", "Unit Cost ($)", "Extended ($)", "Sheets"],
            "Fixtures": ["Fixture", "Tag", "Qty (EA)", "Unit Cost ($)", "Extended ($)", "Sheets"],
            "Hangers": ["System", "System Code", "Size", "Description", "Existing", "Qty (EA)", "Sheets"],
        }
        tabs = {"Pipe": E._PIPE_COLS, "Fittings": E._FITTING_COLS, E.VALVES_TAB: E._VALVE_COLS,
                "Fixtures": E._FIXTURE_COLS, "Hangers": E._HANGER_COLS}
        optional = {"Basis", "Needs Data"}
        for name, cols in tabs.items():
            headers = [c.header for c in cols]
            assert headers[:len(earlier.get(name, []))] == earlier.get(name, []), name
            first = min((headers.index(h) for h in optional if h in headers), default=len(headers))
            assert set(headers[first:]) <= optional, name  # nothing always there after Basis / Needs Data
        assert [c.header for c in E._PIPE_COLS][-3:] == ["Sheets", "Basis", "Needs Data"]
        assert [c.header for c in E._FITTING_COLS][-4:] == ["Sheets", "Material", "Basis", "Needs Data"]
        assert [c.header for c in E._FIXTURE_COLS][-3:] == ["Sheets", "Sub-category", "Needs Data"]
        assert [c.header for c in E._HANGER_COLS][-4:] == ["Sheets", "Material", "Needs Data", "Basis"]

    @pytest.mark.parametrize("pricing", [True, False])
    def test_column_positions_do_not_depend_on_basis_or_needs_data(self, project, pricing):
        """A coupling line (Basis) or a line missing data (Needs Data) adds its column at the
        end of the tab; every other column stays where it is."""
        def headers(t):
            wb = load_workbook(io.BytesIO(to_xlsx(t, "Proj", project.sheets, pricing=pricing)))
            return {tab: [c.value for c in wb[tab][1]] for tab in ("Pipe", "Fittings", "Fixtures", "Hangers")}

        plain = project.t.model_copy(update={"lines": [
            ln.model_copy(update={"basis": None, "needs_data": None}) for ln in project.t.lines]})
        flagged = plain.model_copy(update={"lines": [
            ln.model_copy(update={"basis": "sticks + fitting ends", "needs_data": "size"}) for ln in plain.lines]})
        before, after = headers(plain), headers(flagged)
        for tab, cols in before.items():
            assert "Basis" not in cols and "Needs Data" not in cols, tab
            assert after[tab][:len(cols)] == cols, tab
            assert "Needs Data" in after[tab][len(cols):], tab
            assert set(after[tab][len(cols):]) <= {"Basis", "Needs Data"}, tab
        assert after["Fittings"][-2:] == ["Basis", "Needs Data"]
        assert before["Fittings"].index("Material") == after["Fittings"].index("Material")

    def test_sheet_types_in_words(self):
        from app.takeoff.export import _sheet_type_text

        assert [_sheet_type_text(c) for c in ("riser", "specs", "enlarged_plan", "detail", None)] == [
            "Riser diagram", "Specifications", "Enlarged plan", "Details", ""]
        assert _sheet_type_text("site_utility") == "Site utility"

    def test_csv_carries_tag_and_codes(self, project):
        rows = list(csv.DictReader(io.StringIO(to_csv(project.t).decode("utf-8-sig"))))
        assert {r["Tag"] for r in rows if r["Category"] == "Fixture"} == {"WC", "FD"}
        piped = [r for r in rows if r["Category"] in ("Pipe", "Fitting", "Hanger")]
        # "System" is the name, as in the workbook; "System Code" the short code.
        assert all(r["System"] and r["System Code"] for r in piped)
        assert all(r["System"] != r["System Code"] for r in piped if r["System Code"] == "SAN")


# ================================================================== source references

class TestItemRows:
    def test_rows_add_up_to_every_line(self, project):
        rows = _rows(project)
        for index, line in enumerate(project.t.lines):
            mine = [r for r in rows if r.line_index == index]
            if line.category == "hanger":
                assert not mine
                continue
            assert mine, line.description
            assert sum(r.quantity for r in mine) == pytest.approx(line.quantity, abs=0.01)
            assert {r.sheet_label for r in mine} == set(line.sheets)

    def test_derived_assignment_matches_item_refs(self, project):
        with_refs = {(r.kind, r.item_id): r.line_index for r in _rows(project)}
        bare = project.t.model_copy(update={"lines": [ln.model_copy(update={"item_refs": []}) for ln in project.t.lines]})
        derived = {(r.kind, r.item_id): r.line_index for r in _rows(project, bare)}
        assert derived == with_refs and derived

    def test_only_counted_items_are_listed(self, project):
        p = project
        ids = {r.item_id for r in _rows(p)}
        assert p.pipes[3].id not in ids  # existing, not included by default
        assert p.pipes[4].id not in ids  # unmeasured
        assert p.pipes[5].id not in ids  # auto pipe in a riser
        assert p.pipes[6].id in ids  # hand-drawn riser pipe counts
        assert p.pipes[7].id not in ids  # excluded sheet
        assert p.fittings[2].id not in ids and p.fittings[3].id not in ids
        with_existing = build_takeoff("proj", p.sheets, p.pipes, p.fittings, p.fixtures, p.settings,
                                      include_existing=True)
        ids = {r.item_id for r in _rows(p, with_existing, include_existing=True)}
        assert {p.pipes[3].id, p.fittings[3].id} <= ids

    def test_location_status_confidence_and_view(self, project):
        rows = {r.item_id: r for r in _rows(project)}
        san = rows[project.pipes[0].id]
        # midpoint of (100,100)-(640,100) is (370,100) pt; 18 pt per ft
        assert (san.x, san.y, san.location_unit) == (pytest.approx(20.56), pytest.approx(5.56), "ft")
        assert san.view_title == "Plan view" and san.status == "Detected" and san.source == "automatic"
        assert rows[project.pipes[1].id].status == "Verified"
        edited = rows[project.pipes[2].id]
        assert edited.status == "Edited" and edited.confidence == pytest.approx(0.7)
        manual = rows[project.pipes[6].id]
        assert manual.status == "Added by hand" and manual.source == "manual" and manual.confidence is None
        assert manual.view_title == "Riser diagram"
        assert rows[project.fittings[0].id].x == pytest.approx(640 / 18, abs=0.01)
        fd = rows[project.fixtures[1].id]
        assert (fd.x, fd.y) == (pytest.approx(100 / 18, abs=0.01), pytest.approx(100 / 18, abs=0.01))

    def test_unscaled_sheet_reports_points(self):
        s = sheet("P2.0", scale=NO_SCALE)
        p = pipe(s.id, 10.0, points=((0, 0), (100, 0)))  # length set by hand on an unscaled sheet
        t = build_takeoff("p", [s], [p], [], [], settings())
        (row,) = item_rows(t, [s], [p], [], [], settings())
        assert (row.x, row.y, row.location_unit) == (50.0, 0.0, "pt")

    def test_derived_rows_leave_out_reference_only_views_like_the_takeoff(self):
        """Without item refs the Items rows are derived with the takeoff's own rule: pipe in an
        enlarged-callout area (counted on the enlarged sheet) is not listed on the level plan."""
        from app.schemas_views import ViewReference

        area = view(1).model_copy(update={"reference": ViewReference(kind="enlarged", sheet="P1.1")})
        level = sheet("P1.0", views=[area, view(2)])
        enlarged = sheet("P1.1", page_index=1, views=[view(1)])
        pipes = [pipe(level.id, 28.0, view_id=1), pipe(level.id, 50.0, view_id=2), pipe(enlarged.id, 28.0, view_id=1)]
        t = build_takeoff("p", [level, enlarged], pipes, [], [], settings())
        bare = t.model_copy(update={"lines": [ln.model_copy(update={"item_refs": []}) for ln in t.lines]})
        rows = item_rows(bare, [level, enlarged], pipes, [], [], settings())
        assert {r.item_id for r in rows} == {pipes[1].id, pipes[2].id}
        assert sum(r.quantity for r in rows) == pytest.approx(t.summary.total_pipe_ft) == pytest.approx(78.0)

    def test_items_csv(self, project):
        data = items_csv(_rows(project), ["Redwood — piping takeoff", "Status: DRAFT — not approved"])
        text = data.decode("utf-8-sig")
        assert text.startswith("# Redwood — piping takeoff\r\n# Status: DRAFT")
        rows = list(csv.DictReader(line for line in io.StringIO(text) if not line.startswith("#")))
        assert list(rows[0].keys()) == [c.header for c in ITEM_COLUMNS]
        lf = sum(float(r["Quantity"]) for r in rows if r["Category"] == "Pipe")
        assert lf == pytest.approx(project.t.summary.total_pipe_ft, abs=0.05)

    def test_untrusted_text_is_neutralized(self):
        s = sheet("=cmd|' /C calc'!A0")
        f = fixture(s.id, "water_closet", "@SUM(1)")
        t = build_takeoff("p", [s], [], [], [f], settings())
        rows = item_rows(t, [s], [], [], [f], settings())
        text = items_csv(rows).decode("utf-8-sig")
        assert "'=cmd" in text and "'@SUM(1)" in text
        wb = load_workbook(io.BytesIO(to_xlsx(t, "p", [s], item_rows=rows)))
        assert wb["Items"]["M2"].value.startswith("=cmd") and wb["Items"]["M2"].data_type == "s"


class TestItemsTab:
    def test_items_tab_lists_every_item_and_adds_up(self, project):
        t = project.t
        wb = load_workbook(io.BytesIO(to_xlsx(t, "Redwood", project.sheets, item_rows=_rows(project))))
        assert wb.sheetnames[-1] == "Items"
        ws = wb["Items"]
        head = [c.value for c in ws[1]]
        assert head == [c.header for c in ITEM_COLUMNS]
        assert ws.freeze_panes == "B2" and ws.auto_filter.ref.startswith("A1:U")
        rows = [dict(zip(head, r)) for r in ws.iter_rows(min_row=2, values_only=True) if r[head.index("Item ID")]]
        for line in t.lines:
            if line.category == "hanger":
                continue
            got = sum(r["Quantity"] for r in rows if r["Takeoff Line"] == line.description)
            assert got == pytest.approx(line.quantity, abs=0.01), line.description
        qty = head.index("Quantity") + 1
        fmts = {ws.cell(row=r, column=qty).number_format for r in range(2, len(rows) + 2)}
        assert fmts == {"#,##0.00", "#,##0"}

    def test_no_items_tab_unless_rows_are_given(self, project):
        wb = load_workbook(io.BytesIO(to_xlsx(project.t, "Redwood", project.sheets)))
        assert "Items" not in wb.sheetnames
        wb = load_workbook(io.BytesIO(to_xlsx(project.t, "Redwood", project.sheets, item_rows=[])))
        assert wb["Items"]["A2"].value == "No counted drawing items"


# ================================================================== approval in exports

class TestApprovalInExports:
    @pytest.mark.parametrize(
        ("approval", "text", "fill"),
        [
            (None, "DRAFT — not approved", "F3F4F6"),
            (_approval(), "APPROVED by Dana Ruiz on 2026-10-20", "DCFCE7"),
            (_approval(stale=True), "CHANGED SINCE APPROVAL — approved by Dana Ruiz on 2026-10-20", "FEF3C7"),
            (_approval(open_items=38), "APPROVED, REVIEW OPEN by Dana Ruiz on 2026-10-20 — open at approval: "
                                       "38 items to review", "FEF3C7"),
        ],
    )
    def test_summary_tab_banner(self, project, approval, text, fill):
        t = project.t.model_copy(update={"approval": approval})
        wb = load_workbook(io.BytesIO(to_xlsx(t, "Redwood", project.sheets)))
        ws = wb["Summary"]
        assert ws["A3"].value == text and ws["A3"].fill.fgColor.rgb.endswith(fill)
        ink = {"F3F4F6": "374151", "DCFCE7": "166534", "FEF3C7": "92400E"}[fill]
        assert ws["A3"].font.color.rgb.endswith(ink)
        values = {r[0]: r[1] for r in ws.iter_rows(min_col=1, max_col=2, values_only=True) if r[0]}
        assert values["Status"] == text
        status = next(r[1] for r in ws.iter_rows(min_col=1, max_col=2) if r[0].value == "Status")
        if approval is not None:  # the status cell reads in the stamp's colour; a draft in ink
            assert status.font.color.rgb.endswith(ink)

    def test_approval_note_and_explicit_argument(self, project):
        wb = load_workbook(io.BytesIO(to_xlsx(project.t, "Redwood", project.sheets,
                                              approval=_approval(note="Issued for bid"))))
        values = {r[0]: r[1] for r in wb["Summary"].iter_rows(min_col=1, max_col=2, values_only=True) if r[0]}
        assert values["Approval note"] == "Issued for bid"

    def test_csv_comment_lines(self, project):
        text = to_csv(project.t, comment_lines=["Redwood — piping takeoff", "Status: APPROVED by Dana"]).decode(
            "utf-8-sig")
        first, second, header = text.split("\r\n")[:3]
        assert (first, second) == ("# Redwood — piping takeoff", "# Status: APPROVED by Dana")
        assert header.split(",")[0] == "Category"

    @pytest.mark.parametrize(
        ("approval", "text"),
        [(None, "DRAFT — not approved"), (_approval(), "APPROVED by Dana Ruiz on 2026-10-20"),
         (_approval(stale=True), "CHANGED SINCE APPROVAL")],
    )
    def test_pdf_summary_page_stamp(self, project, approval, text):
        t = without_pricing(project.t).model_copy(update={"approval": approval})
        pdf = to_marked_pdf([], t, "Redwood")
        first = kit.Document(pdf)[0].get_text()
        assert text in first
        assert "Unit $" not in first and "Extended $" not in first  # pricing hidden

    def test_pdf_keeps_price_columns_when_priced(self, project):
        assert "Extended $" in kit.Document(to_marked_pdf([], project.t, "Redwood"))[0].get_text()


# ================================================================== template: matching

class TestTemplateDetection:
    @pytest.mark.parametrize(
        ("name", "sheet_name", "header", "start", "columns"),
        [
            ("acme_material_takeoff.xlsx", "Material Takeoff", 7, 8,
             {"line_no": "A", "description": "B", "size_label": "C", "material": "D", "quantity": "E", "unit": "F",
              "notes": "G"}),
            ("northwind_plumbing_estimate.xlsx", "Takeoff", 5, 6,
             {"line_no": "A", "system": "B", "size_label": "C", "description": "D", "material": "E",
              "quantity": "F", "unit": "G", "quantity_with_waste": "H", "sheets": "K"}),
            ("summit_mechanical_bom.xlsx", "BOM", 5, 6,
             {"category": "A", "system_name": "B", "size_label": "C", "size2_label": "D", "material": "E",
              "item_type": "F", "quantity": "G", "unit": "H", "existing": "I", "sheets": "J", "tag": "K",
              "notes": "L"}),
        ],
    )
    def test_fixture_layouts(self, name, sheet_name, header, start, columns):
        wb, notes = et.load_template((TEMPLATES / name).read_bytes())
        layout = et.detect_layout(wb)
        assert layout is not None
        assert (layout.sheet, layout.header_row, layout.start_row) == (sheet_name, header, start)
        assert layout.letters() == columns
        assert notes == []

    @pytest.mark.parametrize(
        ("header", "field"),
        [
            ("Description", "description"), ("Desc.", "description"), ("DESCRIPTION OF WORK", "description"),
            ("Qty", "quantity"), ("Quanity", "quantity"), ("QTY (LF)", "quantity"),
            ("Qty w/ Waste", "quantity_with_waste"), ("Order Qty", "quantity_with_waste"),
            ("UOM", "unit"), ("U/M", "unit"), ("Units", "unit"),
            ("Pipe Size", "size_label"), ("Dia.", "size_label"), ("Branch Size", "size2_label"),
            ("Mat'l", "material"), ("Pipe Material", "material"),
            ("Sys", "system"), ("System", "system_name"), ("Service", "system_name"),
            ("Item #", "line_no"), ("Line No.", "line_no"),
            ("Dwg Ref", "sheets"), ("Sheet No.", "sheets"), ("Mark", "tag"), ("Fixture Tag", "tag"),
            ("New/Existing", "existing"), ("Remarks", "notes"), ("No. of Sticks", "sticks"),
            ("Fitting Type", "item_type"), ("Category", "category"),
        ],
    )
    def test_fuzzy_header_names(self, header, field):
        assert et.detect_columns({1: header}) == {field: 1}

    @pytest.mark.parametrize("header", ["Unit Cost", "Unit Price", "Ext. Cost", "Labor Hours", "Amount ($)", "", None])
    def test_pricing_and_blank_headers_are_not_matched(self, header):
        assert et.detect_columns({1: header}) == {}

    def test_each_field_and_column_used_once_and_lone_item_is_the_description(self):
        cols = et.detect_columns({1: "Qty", 2: "Quantity", 3: "Description", 4: "Desc"})
        assert sorted(cols) == ["description", "quantity"] and len(set(cols.values())) == 2
        assert et.detect_columns({1: "Item", 2: "Qty"}) == {"description": 1, "quantity": 2}
        assert et.detect_columns({1: "Item", 2: "Description", 3: "Qty"})["line_no"] == 1

    def test_nothing_recognizable(self):
        wb = Workbook()
        wb.active["A1"] = "Hello"
        wb.active["B2"] = "World"
        assert et.detect_layout(wb) is None

    def test_data_block(self):
        for name, start, expected in (("acme_material_takeoff.xlsx", 8, (29, 21)),
                                      ("northwind_plumbing_estimate.xlsx", 6, (11, 5)),
                                      ("summit_mechanical_bom.xlsx", 6, (9, 3))):
            wb, _ = et.load_template((TEMPLATES / name).read_bytes())
            ws = et.worksheet(wb, et.detect_layout(wb).sheet)
            assert et.data_block(ws, start, (1, 12)) == expected, name
        wb = Workbook()
        ws = wb.active
        ws.append(["Description", "Qty"])
        assert et.data_block(ws, 2) == (None, None)  # open-ended
        ws["A2"] = "Total"
        assert et.data_block(ws, 2) == (2, 0)  # totals right under the header


# ================================================================== template: rejecting files

class TestTemplateFiles:
    def _zip(self, files: dict[str, bytes]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, data in files.items():
                zf.writestr(name, data)
        return buf.getvalue()

    @pytest.mark.parametrize(
        ("data", "message"),
        [
            (b"\xd0\xcf\x11\xe0" + b"\0" * 100, "old-style .xls"),
            (b"%PDF-1.7 not a workbook", "not an Excel workbook"),
            (None, "not an Excel workbook"),  # a zip without xl/workbook.xml
            ("macro", "Macro-enabled"),
            (b"PK" + b"\0" * (et.MAX_TEMPLATE_BYTES + 1), "larger than"),
        ],
    )
    def test_unusable_files_are_refused_in_plain_words(self, data, message):
        if data is None:
            data = self._zip({"word/document.xml": b"<x/>"})
        elif data == "macro":
            data = self._zip({"xl/workbook.xml": b"<x/>", "xl/vbaProject.bin": b"\0"})
        with pytest.raises(et.TemplateError, match=message):
            et.load_template(data)

    @pytest.mark.parametrize(("shape", "reported"), [(b"<xdr:sp>", True), (b"<sp macro=''>", True),
                                                      (b"<xdr:grpSp>", True), (b"<xdr:spPr>", False)])
    def test_shapes_are_reported(self, shape, reported):
        src = (TEMPLATES / "acme_material_takeoff.xlsx").read_bytes()
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(src)) as zin, zipfile.ZipFile(out, "w") as zout:
            for info in zin.infolist():
                data = zin.read(info)
                if info.filename == "xl/drawings/drawing1.xml":
                    data = data.replace(b"</wsDr>", shape + b"</wsDr>")
                zout.writestr(info, data)
        assert any("Text boxes" in n for n in et.package_warnings(out.getvalue())) is reported
        assert et.package_warnings(src) == []


# ================================================================== template: filling

def _tpl(name: str, **kw) -> tuple[bytes, ExportTemplate]:
    data = (TEMPLATES / name).read_bytes()
    wb, _ = et.load_template(data)
    layout = et.detect_layout(wb)
    base = dict(filename=name, sheet=layout.sheet, header_row=layout.header_row, start_row=layout.start_row,
                columns=layout.letters())
    base.update(kw)
    return data, ExportTemplate(**base)


def _ctx(**kw):
    base = dict(project_name="Redwood Clinic", client="Hartwell GC", status="DRAFT — not approved",
                when=datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc))  # 10 AM in Chicago
    base.update(kw)
    return et.FillContext(**base)


def _fill(name: str, t, **kw):
    data, tpl = _tpl(name, **kw)
    return load_workbook(io.BytesIO(et.fill_template(data, tpl, t, _ctx()))), tpl


@pytest.fixture()
def big(project):
    """A takeoff with more lines than the Northwind form has rows (5) — with hangers: 13 lines."""
    p = project
    t = build_takeoff("proj", p.sheets, p.pipes, p.fittings, p.fixtures, p.settings, include_existing=True)
    assert len(t.lines) > 5
    return t


class TestTemplateFill:
    def test_acme_form_keeps_its_layout(self, big):
        wb, tpl = _fill("acme_material_takeoff.xlsx", big)
        ws = wb["Material Takeoff"]
        n = len(big.lines)
        assert n <= 20  # fits the 20 blank rows: nothing is inserted
        assert len(ws._images) == 1  # the logo
        assert {str(m) for m in ws.merged_cells.ranges} == {"A1:D1", "A2:D2", "B4:D4", "B5:D5"}
        assert ws["A29"].value.startswith("Prepared by") and ws.print_area == "'Material Takeoff'!$A$1:$G$30"
        assert ws["B4"].value == "Redwood Clinic" and ws["B5"].value == "Hartwell GC"
        assert ws["G4"].value.date().isoformat() == "2026-10-21" and ws["G5"].value is None
        assert ws["A7"].value == "Item" and ws["A7"].fill.fgColor.rgb.endswith("1F3864")
        for i, line in enumerate(big.lines):
            r = 8 + i
            assert (ws.cell(r, 1).value, ws.cell(r, 2).value, ws.cell(r, 5).value, ws.cell(r, 6).value) == (
                i + 1, line.description, pytest.approx(line.quantity, abs=0.005), line.unit)
            assert ws.cell(r, 5).number_format == ("#,##0.00" if line.unit == "LF" else "#,##0")
        assert ws.cell(9, 2).fill.fgColor.rgb.endswith("EEF2F7")  # banding kept
        assert ws.cell(8, 2).fill.fgColor.rgb in ("00000000", None) or not ws.cell(8, 2).fill.fill_type
        assert ws.cell(8 + n, 2).value is None and ws.cell(8 + n, 2).border.left.style == "thin"
        # the form has no "Status:" field: the approval status gets a tab of its own
        assert wb.sheetnames == ["Material Takeoff", "Notes", "Approval"]
        assert wb["Approval"]["A1"].value == "Takeoff status" and wb["Approval"]["B1"].value == _ctx().status
        assert wb.properties.subject == _ctx().status

    def test_northwind_inserts_rows_and_everything_below_follows(self, big):
        n = len(big.lines)
        extra = n - 5
        wb, _ = _fill("northwind_plumbing_estimate.xlsx", big)
        ws = wb["Takeoff"]
        last = 5 + n
        total = last + 1
        assert ws.cell(total, 1).value == "TOTAL" and ws.cell(total, 1).font.bold
        assert ws.cell(total, 8).value == f"=SUM(H6:H{last})" and ws.cell(total, 10).value == f"=SUM(J6:J{last})"
        assert ws.cell(total, 8).border.top.style == "medium"
        for r in range(6, last + 1):  # the per-row price formula follows every written row
            assert ws.cell(r, 10).value == f"=H{r}*I{r}"
            assert ws.cell(r, 4).border.left.style == "thin"
        assert ws["D6"].value == big.lines[0].description  # the sample row is overwritten
        assert ws["B6"].value == big.lines[0].system and ws["K6"].value == ", ".join(big.lines[0].sheets)
        assert ws["H6"].value == pytest.approx(big.lines[0].quantity_with_waste)
        assert f"A{13 + extra}:K{13 + extra}" in {str(m) for m in ws.merged_cells.ranges}
        assert ws.cell(13 + extra, 1).value.startswith("Notes:")
        assert ws.print_area == f"'Takeoff'!$A$1:$K${13 + extra}"
        assert [str(c.sqref) for c in ws.conditional_formatting] == [f"F6:F{last}"]
        assert [str(d.sqref) for d in ws.data_validations.dataValidation] == [f"G6:G{last}"]
        names = {k: v.attr_text for k, v in wb.defined_names.items()}
        assert names == {"TakeoffTotal": f"Takeoff!$H${total}", "TakeoffQty": f"Takeoff!$F$6:$F${last}"}
        cover = wb["Cover"]
        assert cover["B8"].value == f"=Takeoff!H{total}" and cover["B9"].value == f"=Takeoff!$J${total}"
        assert cover["A3"].value == "Project: Redwood Clinic" and cover["A4"].value == "Client: Hartwell GC"
        assert cover["B5"].value.date().isoformat() == "2026-10-21" and cover["B6"].value == "DRAFT — not approved"
        assert ws["B2"].value == "Redwood Clinic" and ws["B3"].value == "Hartwell GC"
        assert wb.calculation.fullCalcOnLoad

    def test_short_takeoff_clears_sample_rows_and_keeps_totals(self, project):
        p = project
        t = build_takeoff("proj", p.sheets, p.pipes[:1], [], [], settings())
        assert len(t.lines) == 1
        wb, _ = _fill("northwind_plumbing_estimate.xlsx", t)
        ws = wb["Takeoff"]
        assert ws["D6"].value == t.lines[0].description and ws["F6"].value == pytest.approx(30.0)
        assert all(ws.cell(r, 4).value is None for r in range(7, 11))
        assert ws["H11"].value == "=SUM(H6:H10)" and ws["J10"].value == "=H10*I10"

    def test_summit_table_grows_and_new_existing_reads_naturally(self, big):
        wb, _ = _fill("summit_mechanical_bom.xlsx", big)
        ws = wb["BOM"]
        n = len(big.lines)
        assert dict(ws.tables.items()) == {"BOMTable": f"A5:L{5 + n}"}
        assert ws.cell(6 + n, 7).value == "=SUBTOTAL(109,BOMTable[Quantity])"
        assert {ws.cell(r, 9).value for r in range(6, 6 + n)} == {"New", "Existing"}
        assert ws["B2"].value == "Redwood Clinic" and ws["B3"].value == "DRAFT — not approved"
        assert len(ws._images) == 1

    def test_categories_extra_tab_and_text_safety(self, project):
        p = project
        bad = sheet("=HYPERLINK(\"http://x\",\"y\")")
        t = build_takeoff("proj", [bad], [pipe(bad.id, 10.0)], [], [fixture(bad.id, "water_closet", "WC")], settings())
        data, tpl = _tpl("acme_material_takeoff.xlsx", categories=["fixture"])
        tpl = tpl.model_copy(update={"columns": {**tpl.columns, "sheets": "G"}})
        tpl = tpl.model_copy(update={"columns": {k: v for k, v in tpl.columns.items() if k != "notes"}})

        def extra(wb):
            wb.create_sheet("Takeoff Items")["A1"] = "added"

        wb = load_workbook(io.BytesIO(et.fill_template(data, tpl, t, _ctx(), extra_sheets=extra)))
        ws = wb["Material Takeoff"]
        assert ws["B8"].value == "Water closet (WC)" and ws["B9"].value is None  # pipe lines left out
        assert ws["G8"].value.startswith("=HYPERLINK") and ws["G8"].data_type == "s"
        assert wb.sheetnames[-1] == "Takeoff Items"

    def test_bad_mappings_are_refused(self, big):
        data, tpl = _tpl("acme_material_takeoff.xlsx")
        with pytest.raises(et.TemplateError, match="No template column"):
            et.fill_template(data, tpl.model_copy(update={"columns": {}}), big, _ctx())
        with pytest.raises(et.TemplateError, match="below the header"):
            et.fill_template(data, tpl.model_copy(update={"start_row": 7}), big, _ctx())
        with pytest.raises(et.TemplateError, match="no worksheet"):
            et.fill_template(data, tpl.model_copy(update={"sheet": "Nope"}), big, _ctx())

    def test_preview_rows(self, big):
        data, tpl = _tpl("summit_mechanical_bom.xlsx")
        wb, _ = et.load_template(data)
        headers = et.header_cells(et.worksheet(wb, "BOM"), 5)
        rows = et.preview_rows(big, tpl, headers, limit=3)
        assert len(rows) == 3 and rows[0]["A"] == "Pipe" and rows[0]["E"] == big.lines[0].material
        assert rows[0]["I"] in ("New", "Existing")


class TestRowInsertion:
    def _shift(self, at=10, count=3, block_end=9, sheet_name="Data"):
        return et._Shift(sheet_name, at, count, block_end)

    @pytest.mark.parametrize(
        ("formula", "expected"),
        [
            ("=SUM(F5:F9)", "=SUM(F5:F12)"),  # ends at the block end: grows
            ("=SUM(F5:F8)", "=SUM(F5:F8)"),  # inside the block: unchanged
            ("=F10*2", "=F13*2"),  # below: moves
            ("=$F$12+F$3", "=$F$15+F$3"),
            ("=SUM(F5:F20)", "=SUM(F5:F23)"),
            ("=SUM(A:A)", "=SUM(A:A)"),
            ("=SUM(10:11)", "=SUM(13:14)"),
            ("=Data!B10+'Other Sheet'!B10", "=Data!B13+'Other Sheet'!B10"),
            ("='Data'!B9", "='Data'!B9"),
            ('="F10 is text"&F10', '="F10 is text"&F13'),
            ("=BOMTable[Quantity]", "=BOMTable[Quantity]"),
        ],
    )
    def test_formula_references(self, formula, expected):
        assert et.shift_formula(formula, self._shift(), "Data") == expected

    def test_other_sheet_names_are_matched_case_insensitively(self):
        assert et.shift_formula("=data!A11", self._shift(), "Cover") == "=data!A14"
        assert et.shift_formula("=A11", self._shift(), "Cover") == "=A11"  # Cover's own A11

    def test_hyperlinks_heights_breaks_and_images_follow(self):
        from openpyxl.drawing.image import Image
        from openpyxl.worksheet.pagebreak import Break
        from PIL import Image as PILImage

        wb = Workbook()
        ws = wb.active
        ws.title = "Data"
        ws["A12"] = "link"
        ws["A12"].hyperlink = Hyperlink(ref="A12", target="https://example.com")
        ws.row_dimensions[12].height = 33
        ws.row_breaks.append(Break(id=11))
        buf = io.BytesIO()
        PILImage.new("RGB", (10, 10)).save(buf, format="PNG")
        buf.seek(0)
        ws.add_image(Image(buf), "B14")
        out = io.BytesIO()
        wb.save(out)
        wb = load_workbook(io.BytesIO(out.getvalue()))
        ws = wb["Data"]
        et.insert_rows(wb, ws, at=10, count=3, block_end=9)
        assert ws["A15"].value == "link" and ws["A15"].hyperlink.ref == "A15"
        assert ws.row_dimensions[15].height == 33
        assert [b.id for b in ws.row_breaks.brk] == [14]
        assert ws._images[0].anchor._from.row == 16  # 0-based: row 17
        saved = io.BytesIO()
        wb.save(saved)
        again = load_workbook(io.BytesIO(saved.getvalue()))
        assert again["Data"]["A15"].hyperlink.target == "https://example.com"


# ================================================================== API

@pytest.fixture()
def client(data_dir, monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))
    standard_pipeline().install(monkeypatch)
    app = create_app()
    with TestClient(app) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


@pytest.fixture()
def analyzed(client):
    r = client.post("/api/projects", json={"name": "Redwood Clinic", "client": "Hartwell GC"})
    pid = r.json()["id"]
    r = upload(client, pid, make_pdf(2), filename="Plumbing Set.pdf")
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    sheets = client.get(f"/api/projects/{pid}/sheets").json()
    return SimpleNamespace(pid=pid, plan=sheets[0]["id"])


def _settings(client, pid, **changes):
    current = client.get(f"/api/projects/{pid}/settings").json()
    current.update(changes)
    r = client.put(f"/api/projects/{pid}/settings", json=current)
    assert r.status_code == 200, r.text
    return r.json()


def _priced(client, pid):
    s = client.get(f"/api/projects/{pid}/settings").json()
    for m in s["materials"]:
        m["unit_cost_per_ft"] = 4.25
    s["fitting_unit_cost"] = {"tee": 12.5, "elbow_90": 3.0}
    return _settings(client, pid, materials=s["materials"], fitting_unit_cost=s["fitting_unit_cost"])


def _csv_rows(content: bytes) -> list[dict]:
    text = content.decode("utf-8-sig")
    return list(csv.DictReader(line for line in io.StringIO(text) if not line.startswith("#")))


class TestPricingApi:
    def test_hidden_by_default_everywhere(self, client, analyzed):
        pid = analyzed.pid
        s = _priced(client, pid)
        assert s["show_pricing"] is False and s["export_template"] is None
        t = client.get(f"/api/projects/{pid}/takeoff").json()
        assert t["lines"] and t["summary"]["total_cost"] is None
        assert all(line["unit_cost"] is None and line["extended_cost"] is None for line in t["lines"])
        header = next(line for line in client.get(f"/api/projects/{pid}/export.csv").text.splitlines()
                      if not line.startswith(("#", "﻿#")))
        assert "Cost" not in header
        wb = load_workbook(io.BytesIO(client.get(f"/api/projects/{pid}/export.xlsx").content))
        assert not any("Cost" in (c.value or "") for name in ("Pipe", "Fittings", "Fixtures") for c in wb[name][1])
        pdf = client.get(f"/api/projects/{pid}/export.pdf").content
        first = kit.Document(pdf)[0].get_text()
        assert "Extended $" not in first and "PRICED TOTAL" not in first

    def test_shown_when_enabled(self, client, analyzed):
        pid = analyzed.pid
        _priced(client, pid)
        assert _settings(client, pid, show_pricing=True)["show_pricing"] is True
        t = client.get(f"/api/projects/{pid}/takeoff").json()
        assert t["summary"]["total_cost"] > 0
        rows = _csv_rows(client.get(f"/api/projects/{pid}/export.csv").content)
        assert "Unit Cost" in rows[0] and any(r["Extended Cost"] for r in rows)
        wb = load_workbook(io.BytesIO(client.get(f"/api/projects/{pid}/export.xlsx").content))
        assert "Unit Cost ($/LF)" in [c.value for c in wb["Pipe"][1]]


class TestSourceReferencesApi:
    def test_csv_lines_items_and_comments(self, client, analyzed):
        pid = analyzed.pid
        r = client.get(f"/api/projects/{pid}/export.csv")
        text = r.content.decode("utf-8-sig")
        assert text.startswith("# Redwood Clinic — piping takeoff, generated ")
        assert "\r\n# Status: DRAFT — not approved\r\n" in text
        plain = client.get(f"/api/projects/{pid}/export.csv?comments=false").content.decode("utf-8-sig")
        assert plain.startswith("Category,")
        r = client.get(f"/api/projects/{pid}/export.csv?detail=items")
        assert r.status_code == 200 and "takeoff-items-" in r.headers["content-disposition"]
        items = _csv_rows(r.content)
        t = client.get(f"/api/projects/{pid}/takeoff").json()
        lf = sum(float(i["Quantity"]) for i in items if i["Category"] == "Pipe")
        assert lf == pytest.approx(t["summary"]["total_pipe_ft"], abs=0.05)
        assert {i["Sheet"] for i in items} == {"Sheet 1 (unnumbered)"} or all(i["Sheet"] for i in items)
        assert all(len(i["Item ID"]) == 32 for i in items)
        assert client.get(f"/api/projects/{pid}/export.csv?detail=bogus").status_code == 422

    def test_xlsx_items_tab_traces_back_to_the_database(self, client, analyzed):
        pid = analyzed.pid
        wb = load_workbook(io.BytesIO(client.get(f"/api/projects/{pid}/export.xlsx").content))
        ws = wb["Items"]
        head = [c.value for c in ws[1]]
        rows = [dict(zip(head, r)) for r in ws.iter_rows(min_row=2, values_only=True) if r[head.index("Item ID")]]
        detail = client.get(f"/api/sheets/{analyzed.plan}").json()
        ids = {p["id"] for p in detail["pipes"]} | {f["id"] for f in detail["fittings"]} | {
            f["id"] for f in detail["fixtures"]}
        assert rows and {r["Item ID"] for r in rows} <= ids
        san = next(r for r in rows if r["System Code"] == "SAN" and r["Category"] == "Pipe")
        assert san["Quantity"] == pytest.approx(10.0, abs=0.01) and san["Location Unit"].startswith("ft")
        assert san["View"] == "PLUMBING PLAN" and san["Status"] == "Detected"


class TestApprovalApi:
    def test_exports_carry_the_current_approval(self, client, analyzed):
        pid = analyzed.pid
        r = client.post(f"/api/projects/{pid}/approve", json={"note": "Issued for bid"})
        if r.status_code in (404, 405):
            pytest.skip("approval endpoint not available")
        assert r.status_code in (200, 201), r.text
        wb = load_workbook(io.BytesIO(client.get(f"/api/projects/{pid}/export.xlsx").content))
        assert wb["Summary"]["A3"].value.startswith("APPROVED")
        text = client.get(f"/api/projects/{pid}/export.csv").content.decode("utf-8-sig")
        assert "# Status: APPROVED" in text and "# Approval note: Issued for bid" in text
        assert "APPROVED" in kit.Document(client.get(f"/api/projects/{pid}/export.pdf").content)[0].get_text()
        # a quantity change makes it stale
        client.post(f"/api/sheets/{analyzed.plan}/pipes", json={"points": [[100, 500], [280, 500]], "system": "SAN",
                                                                 "size_in": 4})
        wb = load_workbook(io.BytesIO(client.get(f"/api/projects/{pid}/export.xlsx").content))
        assert wb["Summary"]["A3"].value.startswith("CHANGED SINCE APPROVAL")


class TestTemplateApi:
    def _upload(self, client, pid, name="acme_material_takeoff.xlsx", data=None, filename=None):
        content = data if data is not None else (TEMPLATES / name).read_bytes()
        return client.post(f"/api/projects/{pid}/export-template",
                           files={"file": (filename or name, content, "application/octet-stream")})

    def test_lifecycle(self, client, analyzed, data_dir):
        pid = analyzed.pid
        assert client.get(f"/api/projects/{pid}/export-template").status_code == 404
        assert client.get(f"/api/projects/{pid}/export.xlsx?template=1").status_code == 404

        r = self._upload(client, pid)
        assert r.status_code == 201, r.text
        info = r.json()
        assert info["template"]["sheet"] == "Material Takeoff" and info["template"]["header_row"] == 7
        assert info["template"]["columns"]["description"] == "B" and info["sheets"] == ["Material Takeoff", "Notes"]
        assert [c["column"] for c in info["columns"]] == list("ABCDEFG")
        assert next(c for c in info["columns"] if c["column"] == "E")["field"] == "quantity"
        assert info["rows_available"] == 21 and info["footer_row"] == 29
        assert info["line_count"] >= 1 and info["preview"][0]["B"]
        assert {f["key"] for f in info["fields"]} >= {"description", "quantity", "unit", "tag", "existing"}
        assert (data_dir / "projects" / pid / "export_template.xlsx").is_file()

        s = client.get(f"/api/projects/{pid}/settings").json()
        assert s["export_template"]["filename"] == "acme_material_takeoff.xlsx"
        # PUT /settings never drops the template (the settings form may hold a stale copy)
        s["export_template"] = None
        s["waste_factor_pct"] = 12
        assert client.put(f"/api/projects/{pid}/settings", json=s).json()["export_template"]["sheet"] == \
            "Material Takeoff"

        r = client.get(f"/api/projects/{pid}/export.xlsx?template=1")
        assert r.status_code == 200 and "takeoff-template-" in r.headers["content-disposition"]
        wb = load_workbook(io.BytesIO(r.content))
        assert wb.sheetnames == ["Material Takeoff", "Notes", "Takeoff Items"]
        # the form has no "Status:" field: the stamp goes below the rows of the tab we add
        items_tab = wb["Takeoff Items"]
        assert [items_tab.cell(r, 2).value for r in range(1, items_tab.max_row + 1)
                if items_tab.cell(r, 1).value == "Takeoff status"] == ["DRAFT — not approved"]
        assert client.post(f"/api/projects/{pid}/approve", json={}).status_code == 200
        approved = load_workbook(io.BytesIO(client.get(f"/api/projects/{pid}/export.xlsx?template=1").content))
        assert approved["Material Takeoff"]["G5"].value == "Unknown user"  # "Estimator:" = the approver
        # approved with review open (a fresh analysis): the stamp says so
        assert approved.properties.subject.startswith("APPROVED, REVIEW OPEN by Unknown user on ")
        assert client.delete(f"/api/projects/{pid}/approve").status_code == 204
        ws = wb["Material Takeoff"]
        assert ws["B4"].value == "Redwood Clinic" and ws["B8"].value and ws["E8"].value > 0
        assert len(ws._images) == 1

        # remap: quantity with waste into the Qty column, no items tab, pipe only
        cols = dict(info["template"]["columns"])
        cols.pop("quantity")
        cols["quantity_with_waste"] = "E"
        r = client.put(f"/api/projects/{pid}/export-template",
                       json={"columns": cols, "add_items_sheet": False, "categories": ["pipe"]})
        assert r.status_code == 200, r.text
        assert r.json()["template"]["columns"]["quantity_with_waste"] == "E"
        wb = load_workbook(io.BytesIO(client.get(f"/api/projects/{pid}/export.xlsx?template=1").content))
        t = client.get(f"/api/projects/{pid}/takeoff").json()
        pipe_lines = [ln for ln in t["lines"] if ln["category"] == "pipe"]
        assert wb.sheetnames == ["Material Takeoff", "Notes", "Approval"]
        assert wb["Material Takeoff"]["E8"].value == pytest.approx(pipe_lines[0]["quantity_with_waste"])
        assert wb["Material Takeoff"].cell(8 + len(pipe_lines), 2).value is None

        assert client.delete(f"/api/projects/{pid}/export-template").status_code == 204
        assert client.get(f"/api/projects/{pid}/export-template").status_code == 404
        assert client.get(f"/api/projects/{pid}/settings").json()["export_template"] is None
        assert not (data_dir / "projects" / pid / "export_template.xlsx").exists()
        assert client.delete(f"/api/projects/{pid}/export-template").status_code == 404

    def test_moving_the_header_row_redetects_columns(self, client, analyzed):
        pid = analyzed.pid
        info = self._upload(client, pid, "northwind_plumbing_estimate.xlsx").json()
        assert info["template"]["sheet"] == "Takeoff" and (info["rows_available"], info["footer_row"]) == (5, 11)
        assert info["template"]["columns"]["quantity_with_waste"] == "H" and info["warnings"] == []
        r = client.put(f"/api/projects/{pid}/export-template", json={"sheet": "Cover", "header_row": 1})
        assert r.status_code == 200
        moved = r.json()
        assert moved["template"]["sheet"] == "Cover" and moved["template"]["start_row"] == 2
        assert moved["template"]["columns"] == {}
        assert any("No column is matched" in w for w in moved["warnings"])
        r = client.put(f"/api/projects/{pid}/export-template", json={"sheet": "takeoff", "header_row": 5})
        assert r.json()["template"]["columns"]["description"] == "D"

    @pytest.mark.parametrize(
        ("body", "status", "message"),
        [
            ({"columns": {"description": "B", "quantity": "B"}}, 422, "two fields"),
            ({"columns": {"description": "B1"}}, 422, "not an Excel column"),
            ({"columns": {"price": "B"}}, 422, "Unknown takeoff field"),
            ({"sheet": "Nope"}, 422, "no worksheet"),
            ({"start_row": 7}, 422, "below the header"),
            ({"categories": []}, 422, "at least one"),
        ],
    )
    def test_bad_mapping_changes(self, client, analyzed, body, status, message):
        pid = analyzed.pid
        self._upload(client, pid)
        r = client.put(f"/api/projects/{pid}/export-template", json=body)
        assert r.status_code == status and message in r.json()["detail"], r.text

    @pytest.mark.parametrize(
        ("data", "filename", "status", "message"),
        [
            (b"%PDF-1.7", "drawings.pdf", 415, ".xlsx"),
            (b"\xd0\xcf\x11\xe0" + b"\0" * 64, "old.xls", 422, "old-style"),
            (b"", "empty.xlsx", 422, "empty"),
            (b"not a zip", "fake.xlsx", 422, "not an Excel workbook"),
        ],
    )
    def test_upload_refusals(self, client, analyzed, data, filename, status, message):
        r = self._upload(client, analyzed.pid, data=data, filename=filename)
        assert r.status_code == status and message in r.json()["detail"], r.text
        assert client.get(f"/api/projects/{analyzed.pid}/settings").json()["export_template"] is None

    def test_a_missing_file_is_reported_plainly(self, client, analyzed, data_dir):
        pid = analyzed.pid
        assert self._upload(client, pid).status_code == 201
        (data_dir / "projects" / pid / "export_template.xlsx").unlink()
        for r in (client.get(f"/api/projects/{pid}/export-template"),
                  client.get(f"/api/projects/{pid}/export.xlsx?template=1")):
            assert r.status_code == 404 and "missing" in r.json()["detail"]
        assert client.delete(f"/api/projects/{pid}/export-template").status_code == 204
        assert client.get(f"/api/projects/{pid}/settings").json()["export_template"] is None

    def test_unrecognizable_template_is_kept_for_manual_mapping(self, client, analyzed):
        wb = Workbook()
        wb.active.title = "Form"
        wb.active["A1"] = "Our form"
        buf = io.BytesIO()
        wb.save(buf)
        r = self._upload(client, analyzed.pid, data=buf.getvalue(), filename="form.xlsx")
        assert r.status_code == 201
        info = r.json()
        assert info["template"]["columns"] == {} and info["template"]["sheet"] == "Form"
        assert any("No column is matched" in w for w in info["warnings"])
        r = client.get(f"/api/projects/{analyzed.pid}/export.xlsx?template=1")
        assert r.status_code == 422 and "No template column" in r.json()["detail"]


# ================================================================== review notes in exports

class TestReviewNotesInExports:
    NOTES = [
        "38 items still need review (P1.0A: 23, P1.1: 15). Open the sheet and check them before you export.",
        "1 pipe (7.5 LF) on P1.1 has no size. Set the size before you export.",
        "2 pipes (12.0 LF) on P1.0 have no system. Set the system before you export.",
        "Sheet P1.0 is included 2 times, so its quantities are counted 2 times. "
        "Turn off In takeoff on the copy you don’t need on the Sheets tab.",
        "P1.1 has no scale, so 3 pipes have no length. Set the sheet scale to include them.",
        "1 existing pipe (40.0 LF) is not included.",
        "4 sheets in the takeoff are not marked reviewed yet (P1.0, P1.1, P1.2, P2.1).",
    ]
    FACTS = [
        "38 items were not reviewed at export (P1.0A: 23, P1.1: 15).",
        "1 pipe (7.5 LF) on P1.1 has no size.",
        "2 pipes (12.0 LF) on P1.0 have no system.",
        "Sheet P1.0 is included 2 times, so its quantities are counted 2 times.",
        "P1.1 has no scale, so 3 pipes have no length.",
        "1 existing pipe (40.0 LF) is not included.",
        "4 sheets in the takeoff were not marked reviewed at export (P1.0, P1.1, P1.2, P2.1).",
    ]

    def test_report_note_states_the_fact(self):
        from app.takeoff.compute import report_note

        assert [report_note(n) for n in self.NOTES] == self.FACTS
        assert report_note("1 item still needs review (P1: 1). Open the sheet and check them before you export.") == (
            "1 item was not reviewed at export (P1: 1).")
        # a report of the takeoff as it is now keeps "still need review"
        assert report_note(self.NOTES[0], review_at=None) == "38 items still need review (P1.0A: 23, P1.1: 15)."
        # a sentence that is all fact keeps its decimals and sheet numbers
        assert report_note("P1.0 (Area A): 2 pipes are in not-to-scale views.") == (
            "P1.0 (Area A): 2 pipes are in not-to-scale views.")

    def test_workbook_and_pdf_review_notes_have_no_app_instructions(self, project):
        t = project.t.model_copy(update={"warnings": self.NOTES})
        ws = load_workbook(io.BytesIO(to_xlsx(t, "Redwood", project.sheets)))["Summary"]
        cells = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
        notes = [c.removeprefix("•  ") for c in cells if c.startswith("•  ")]
        assert notes == self.FACTS
        assert not any("before you export" in c or "Open the sheet" in c for c in cells)
        text = " ".join(kit.Document(to_marked_pdf([], t, "Redwood"))[0].get_text().split())
        assert "were not reviewed at export" in text and "1 pipe (7.5 LF) on P1.1 has no size." in text
        assert "before you export" not in text and "Turn off In takeoff" not in text


def test_provisional_scale_text_names_the_scale_in_use():
    from app.schemas import ScaleOut
    from app.takeoff.export import provisional_scale_text

    s = ScaleOut(pts_per_ft=9.0, text='1/4" = 1\'-0"', source="inferred", needs_calibration=True,
                 printed_pts_per_ft=18.0)
    assert provisional_scale_text(s) == '1/8" = 1\'-0" (provisional)'
    assert provisional_scale_text(ScaleOut(pts_per_ft=9.0, text='1/8" = 1\'-0"', source="text")) is None
    assert provisional_scale_text(ScaleOut(nts=True, needs_calibration=True)) is None
