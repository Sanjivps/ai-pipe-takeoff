"""Build the synthetic estimator Excel templates used by the export-template tests.

    cd backend && .venv/bin/python tests/fixtures/templates/build_templates.py

Three made-up contractor forms (no client data), each exercising a different layout:

* ``acme_material_takeoff.xlsx`` — company header block with a logo, "Project:" / "Client:" /
  "Date:" labels, columns Item / Description / Size / Material / Qty / UOM / Notes, 20 banded
  blank rows and a signature line below a blank row.
* ``northwind_plumbing_estimate.xlsx`` — a Cover sheet with ``{{placeholders}}`` and a
  cross-sheet formula, and a Takeoff sheet with other header names (Line #, Sys, Pipe Size,
  Desc., Mat'l, Qty, U/M, Qty w/ Waste, Unit Price, Ext. Cost, Dwg Ref), only 5 data rows with
  a per-row ``=H*I`` price formula, a TOTAL row with ``SUM`` formulas, conditional formatting,
  a data-validation list, defined names and a print area.
* ``summit_mechanical_bom.xlsx`` — an instructions sheet first, then an Excel table
  (ListObject) with Category / System / Size / Branch Size / Material / Component Type /
  Quantity / Units / New/Existing / Drawing Ref / Mark / Remarks and a ``SUBTOTAL`` row.
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.drawing.image import Image
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table, TableStyleInfo
from PIL import Image as PILImage, ImageDraw

HERE = Path(__file__).resolve().parent
THIN = Side(style="thin", color="9CA3AF")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor="1F3864")
HEAD_FONT = Font(bold=True, color="FFFFFF")
BAND = PatternFill("solid", fgColor="EEF2F7")


def _logo(text: str, color: tuple[int, int, int]) -> io.BytesIO:
    img = PILImage.new("RGB", (180, 60), color)
    draw = ImageDraw.Draw(img)
    draw.rectangle((4, 4, 175, 55), outline=(255, 255, 255), width=2)
    draw.text((16, 22), text, fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def _header(ws, row: int, names: list[str], widths: list[float]) -> None:
    for c, (name, width) in enumerate(zip(names, widths), start=1):
        cell = ws.cell(row=row, column=c, value=name)
        cell.fill, cell.font, cell.border = HEAD_FILL, HEAD_FONT, BOX
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[cell.column_letter].width = width
    ws.row_dimensions[row].height = 22


def build_acme(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Material Takeoff"
    ws.merge_cells("A1:D1")
    ws["A1"] = "ACME MECHANICAL, INC."
    ws["A1"].font = Font(bold=True, size=16, color="1F3864")
    ws.merge_cells("A2:D2")
    ws["A2"] = "1200 Industrial Way · Fargo, ND 58102 · (701) 555-0100"
    ws["A2"].font = Font(italic=True, color="6B7280")
    ws.add_image(Image(_logo("ACME MECH", (31, 56, 100))), "F1")
    for row, label in ((4, "Project:"), (5, "Client:")):
        ws.cell(row=row, column=1, value=label).font = Font(bold=True)
        ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=4)
        ws.cell(row=row, column=2).border = Border(bottom=THIN)
    ws["F4"] = "Date:"
    ws["F4"].font = Font(bold=True)
    ws["F5"] = "Estimator:"
    ws["F5"].font = Font(bold=True)
    _header(ws, 7, ["Item", "Description", "Size", "Material", "Qty", "UOM", "Notes"], [7, 46, 9, 24, 11, 8, 30])
    for r in range(8, 28):
        for c in range(1, 8):
            cell = ws.cell(row=r, column=c)
            cell.border = BOX
            if r % 2 == 1:
                cell.fill = BAND
        ws.cell(row=r, column=5).number_format = "#,##0.00"
        ws.cell(row=r, column=1).alignment = Alignment(horizontal="center")
    ws["A29"] = "Prepared by: ______________________"
    ws["E29"] = "Checked by: ______________"
    ws.freeze_panes = "A8"
    ws.print_area = "A1:G30"
    ws.print_title_rows = "7:7"
    notes = wb.create_sheet("Notes")
    notes["A1"] = "General notes"
    notes["A1"].font = Font(bold=True)
    notes["A2"] = "Quantities are taken from the bid drawings; field verify before ordering."
    wb.save(path)


def build_northwind(path: Path) -> None:
    wb = Workbook()
    cover = wb.active
    cover.title = "Cover"
    cover["A1"] = "NORTHWIND PLUMBING & HEATING"
    cover["A1"].font = Font(bold=True, size=14)
    cover["A3"] = "Project: {{project}}"
    cover["A4"] = "Client: {{ client }}"
    cover["A5"] = "Takeoff date:"
    cover["B5"] = "{{date}}"
    cover["A6"] = "Status:"
    cover["B6"] = "{{status}}"
    cover["A8"] = "Total LF with waste (from Takeoff):"
    cover["B8"] = "=Takeoff!H11"
    cover["A9"] = "Priced total:"
    cover["B9"] = "=Takeoff!$J$11"
    cover.column_dimensions["A"].width = 36
    cover.column_dimensions["B"].width = 30

    ws = wb.create_sheet("Takeoff")
    ws.merge_cells("A1:K1")
    ws["A1"] = "PLUMBING TAKEOFF"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = "Job Name:"
    ws.merge_cells("B2:E2")
    ws["A3"] = "Customer:"
    ws.merge_cells("B3:E3")
    ws["G2"] = "Date:"
    names = ["Line #", "Sys", "Pipe Size", "Desc.", "Mat'l", "Qty", "U/M", "Qty w/ Waste", "Unit Price", "Ext. Cost",
             "Dwg Ref"]
    _header(ws, 5, names, [8, 8, 10, 44, 22, 10, 7, 13, 11, 13, 14])
    for r in range(6, 11):
        for c in range(1, 12):
            ws.cell(row=r, column=c).border = BOX
        ws.cell(row=r, column=6).number_format = "#,##0.00"
        ws.cell(row=r, column=8).number_format = "#,##0.00"
        ws.cell(row=r, column=9).number_format = '"$"#,##0.00'
        ws.cell(row=r, column=10, value=f"=H{r}*I{r}").number_format = '"$"#,##0.00'
    ws["D6"] = "SAMPLE ROW — replace"
    ws["F6"] = 10
    ws["A11"] = "TOTAL"
    ws["A11"].font = Font(bold=True)
    ws["H11"] = "=SUM(H6:H10)"
    ws["J11"] = "=SUM(J6:J10)"
    for c in range(1, 12):
        ws.cell(row=11, column=c).border = Border(top=Side(style="medium", color="111827"))
    ws.merge_cells("A13:K13")
    ws["A13"] = "Notes: prices exclude sales tax. Quantities per the bid drawings."
    ws.conditional_formatting.add(
        "F6:F10", CellIsRule(operator="greaterThan", formula=["100"], fill=PatternFill("solid", fgColor="FDE68A"))
    )
    dv = DataValidation(type="list", formula1='"LF,EA"', allow_blank=True)
    dv.add("G6:G10")
    ws.add_data_validation(dv)
    wb.defined_names["TakeoffTotal"] = DefinedName("TakeoffTotal", attr_text="Takeoff!$H$11")
    wb.defined_names["TakeoffQty"] = DefinedName("TakeoffQty", attr_text="Takeoff!$F$6:$F$10")
    ws.print_area = "A1:K13"
    wb.save(path)


def build_summit(path: Path) -> None:
    wb = Workbook()
    intro = wb.active
    intro.title = "Instructions"
    intro["A1"] = "How to use this form"
    intro["A2"] = "Enter one line per material on the BOM sheet. Keep the header row as it is."
    ws = wb.create_sheet("BOM")
    ws["A1"] = "SUMMIT MECHANICAL — BILL OF MATERIALS"
    ws["A1"].font = Font(bold=True, size=13)
    ws.add_image(Image(_logo("SUMMIT", (22, 101, 52))), "J1")
    ws["A2"] = "Project:"
    ws["A3"] = "Status:"
    names = ["Category", "System", "Size", "Branch Size", "Material", "Component Type", "Quantity", "Units",
             "New/Existing", "Drawing Ref", "Mark", "Remarks"]
    for c, name in enumerate(names, start=1):
        ws.cell(row=5, column=c, value=name)
        ws.column_dimensions[ws.cell(row=5, column=c).column_letter].width = 14
    ws.column_dimensions["E"].width = 26
    for r in (6, 7):
        ws.cell(row=r, column=7).number_format = "#,##0.00"
    table = Table(displayName="BOMTable", ref="A5:L7")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
    ws.add_table(table)
    ws["F9"] = "Total quantity"
    ws["G9"] = "=SUBTOTAL(109,BOMTable[Quantity])"
    ws["F9"].font = Font(bold=True)
    wb.save(path)


BUILDERS = {
    "acme_material_takeoff.xlsx": build_acme,
    "northwind_plumbing_estimate.xlsx": build_northwind,
    "summit_mechanical_bom.xlsx": build_summit,
}


def main(out_dir: Path = HERE) -> None:
    for name, build in BUILDERS.items():
        build(out_dir / name)
        print(out_dir / name)


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE)
