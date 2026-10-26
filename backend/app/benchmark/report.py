"""Comparison report: automatic takeoff vs. the estimator's manual takeoff.

The app calls it the comparison report; it is also the Milestone 1 (Phase 1) feasibility
deliverable and follows that scope: drawing characteristics (vector / scanned /
outlined text per sheet), what was detected, the comparison tables, false positives,
missed items, ambiguous labels, repeated details, correction effort, limitations and a
proposed acceptance checklist with measurable criteria.

The report is built once as a list of blocks and rendered to Markdown (:func:`to_markdown`)
or a standalone, print-ready HTML page (:func:`to_html`). Every piece of text that came
from an upload (file names, spreadsheet descriptions, sheet titles) is escaped by the
renderers; the HTML has no scripts.
"""
from __future__ import annotations

import html
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Sequence, Union

from app.benchmark.compare import CATEGORY_LABELS, STATUS_LABELS, fitting_name, fixture_name
from app.pipeline.scale_views import describe_scale, parse_scale_text
from app.schemas import DocumentOut, SheetOut, Takeoff
from app.sheet_labels import sheet_label
from app.schemas_benchmark import Comparison, ComparisonRow, ManualLine
from app.systems import SYSTEMS, size_label
from app.takeoff.compute import report_note

# ============================================================================ blocks


@dataclass
class Heading:
    text: str
    level: int = 2


@dataclass
class Para:
    text: str
    muted: bool = False


@dataclass
class Bullets:
    items: list[str]


@dataclass
class Table:
    headers: list[str]
    rows: list[list[str]]
    numeric: set[int] = field(default_factory=set)  # right-aligned columns
    status_col: Optional[int] = None  # column holding a status label (colored in HTML)
    caption: Optional[str] = None


@dataclass
class Figures:
    """Key figures shown as tiles in HTML, a two-column table in Markdown."""

    items: list[tuple[str, str, str]]  # (label, value, note)


Block = Union[Heading, Para, Bullets, Table, Figures]


@dataclass
class SheetText:
    """Text content of one sheet, from the extracted page (None when unknown)."""

    spans: int
    shx: int


@dataclass
class ReportInput:
    project_name: str
    benchmark_name: str
    benchmark_filename: str
    comparison: Comparison
    takeoff: Takeoff
    sheets: Sequence[SheetOut]
    documents: Sequence[DocumentOut]
    labels: dict[str, str]  # sheet id -> label used by the takeoff (included sheets)
    lines: Sequence[ManualLine] = ()  # every line read from the manual takeoff
    sheet_text: dict[str, Optional[SheetText]] = field(default_factory=dict)
    generated_at: Optional[datetime] = None


# ======================================================================== formatting

def _num(v: Optional[float], digits: int = 0) -> str:
    if v is None:
        return "—"
    if digits == 0:
        return f"{v:,.0f}"
    return f"{v:,.{digits}f}"


def _qty(v: float, unit: str) -> str:
    return f"{_num(v, 1 if unit == 'LF' else 0)} {unit}"


def _whole(v: float, unit: str) -> str:
    return f"{_num(v, 0)} {unit}"


def _signed(v: float, unit: str) -> str:
    digits = 1 if unit == "LF" else 0
    if abs(v) < (0.05 if unit == "LF" else 0.5):
        return "0"
    return _minus(f"{v:+,.{digits}f}")


def _minus(text: str) -> str:
    """A true minus sign (−), as the app shows differences, not a hyphen."""
    return "−" + text[1:] if text.startswith("-") else text


def _pct(v: Optional[float]) -> str:
    if v is None:
        return "—"
    return "0.0%" if abs(v) < 0.05 else _minus(f"{v:+.1f}%")


def _plural(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _status(s: str) -> str:
    return STATUS_LABELS.get(s, s)


def _sheet_kind(s: SheetOut) -> str:
    if s.is_raster and s.has_vector:
        return "Scanned (traced)"
    if s.is_raster:
        return "Scanned (image)"
    if s.has_vector:
        return "Vector"
    return "Vector, little linework"


def text_kind(s: SheetOut, t: Optional[SheetText]) -> str:
    if s.is_raster and s.has_vector:  # traced from its image: no text layer, its text read from the picture
        return "Read from the image"
    if s.is_raster:
        return "None (image only)"
    if t is None:
        return "Not checked"
    if t.spans == 0:
        return "Outlined (no text layer)"
    if t.shx and t.shx >= 0.5 * t.spans:
        return "Outlined SHX text, read from CAD comments"
    if t.spans < 15:
        return "Mostly outlined (very little text)"
    return "Text layer"


def _scale(s: SheetOut) -> str:
    sc = s.scale
    if sc.nts:
        return "Not to scale"
    if not sc.pts_per_ft:
        return "Not found"
    source = {
        "text": "from the scale note",
        "measured": "measured from dimensions",
        "inferred": "estimated from lettering size (half-size print)",
        "calibrated": "calibrated by the estimator",
        "llm": "read by the AI assist",
        "default": "default",
    }.get(sc.source, sc.source)
    # The scale in use wins over the note: a half-size print measures (or is estimated) at
    # half the noted scale.
    text = sc.text or describe_scale(sc.pts_per_ft)
    noted = parse_scale_text(sc.text) if sc.text else None
    if noted is not None and noted.pts_per_ft and abs(noted.pts_per_ft / sc.pts_per_ft - 1.0) > 0.03:
        text = f"{describe_scale(sc.pts_per_ft)}, noted as {sc.text}"
    return f"{text} ({source})"


def _status_text(s: SheetOut) -> str:
    if s.status == "ready":
        return "Analyzed" if s.included else "Analyzed, not counted"
    if s.status == "skipped":
        if s.sheet_type == "riser":
            return "Riser diagram, counted from the plans"
        return "Listed, not analyzed" if not s.included else "Manual takeoff only"
    if s.status == "error":
        return "Analysis failed"
    return s.status.capitalize()


def _type_text(code: str) -> str:
    return code.replace("_", " ").capitalize()


# ============================================================================ build

def build(inp: ReportInput) -> tuple[str, list[Block]]:
    """(title, blocks) of the report."""
    c = inp.comparison
    title = f"Comparison report — {inp.project_name}"
    blocks: list[Block] = []
    stamp = inp.generated_at or c.generated_at
    when = f"{stamp:%B} {stamp.day}, {stamp.year}"
    blocks.append(Para(
        f"Automatic takeoff compared with the estimator’s manual takeoff “{inp.benchmark_name}” "
        f"({inp.benchmark_filename}). Prepared {when}. Quantities are compared, not priced.",
        muted=True,
    ))
    blocks += _summary(inp)
    blocks += _drawing_set(inp)
    blocks += _detected(inp)
    blocks += _comparison_tables(c)
    blocks += _discrepancies(inp)
    blocks += _effort(c)
    blocks += _limitations(inp)
    blocks += _checklist(c)
    return title, blocks


def _summary(inp: ReportInput) -> list[Block]:
    c = inp.comparison
    out: list[Block] = [Heading("Summary")]
    figures: list[tuple[str, str, str]] = []
    for total in c.categories:
        figures.append((
            total.label,
            f"{_whole(total.ours, total.unit)} vs {_whole(total.theirs, total.unit)}",
            f"{_pct(total.difference_pct)} · {total.rows_matched} of {total.rows} rows match",
        ))
    n_rows = len(c.rows)
    matched = c.status_counts.get("match", 0)
    figures.append(("Rows within tolerance", f"{matched} of {n_rows}", f"{100 * matched / n_rows:.0f}%" if n_rows else "—"))
    if c.pipe_agreement_pct is not None:
        figures.append(("Pipe agreement", f"{c.pipe_agreement_pct:.1f}%", "LF found in both takeoffs, by system and size"))
    out.append(Figures(figures))
    passed = [a for a in c.acceptance if a.passed is True]
    failed = [a for a in c.acceptance if a.passed is False]
    open_ = [a for a in c.acceptance if a.passed is None]
    out.append(Para(
        f"Against the proposed acceptance checklist (section 7): {len(passed)} {'criterion' if len(passed) == 1 else 'criteria'} met, {len(failed)} not met, "
        f"{len(open_)} to be measured or confirmed by the estimator."
    ))
    issues = [r for r in c.rows if r.status != "match"]
    if issues:
        worst = sorted(issues, key=lambda r: -abs(r.difference) * (1 if r.unit == "EA" else 0.1))[:5]
        out.append(Para("Largest differences:"))
        out.append(Bullets([
            f"{r.label}: takeoff {_qty(r.ours, r.unit)}, manual {_qty(r.theirs, r.unit)} — {_status(r.status)}" for r in worst
        ]))
    return out


#: How each sheet was produced, in a client's words (the table keeps the precise terms).
_KIND_WORDS = {
    "Vector": "drawn in CAD",
    "Vector, little linework": "little linework",
    "Scanned (image)": "scanned",
    "Scanned (traced)": "scanned, traced from the image",
}


#: How readable each sheet's text is, in plain words.
_TEXT_WORDS = {
    "None (image only)": "image only, no text",
    "Read from the image": "text read from the scanned image",
    "Outlined (no text layer)": "text drawn as outlines",
    "Mostly outlined (very little text)": "text mostly drawn as outlines",
    "Outlined SHX text, read from CAD comments": "CAD (SHX) text read from comments",
    "Not checked": "text not checked",
}


def _set_summary(kinds: Counter, texts: Counter, total: int) -> str:
    """'Drawn in CAD (4), little linework (3); text readable on all 7 sheets.'"""
    made = ", ".join(f"{_KIND_WORDS.get(k, k.lower())} ({n})" for k, n in kinds.most_common())
    readable = texts.get("Text layer", 0)
    if readable == total:
        text = f"text readable on all {total} sheets" if total > 1 else "text readable"
    else:
        others = [f"{_TEXT_WORDS.get(k, k.lower())} ({n})" for k, n in texts.most_common() if k != "Text layer"]
        text = (f"text readable on {readable} of {total} sheets; " if readable else "") + ", ".join(others)
    return (made[:1].upper() + made[1:] + "; " + text + ".") if made else text[:1].upper() + text[1:] + "."


def _report_warning(text: str) -> str:
    """A takeoff warning without its in-app next step ("Open the sheet and check them…",
    "Set the size before you export."): the report is read outside the app."""
    return report_note(text, review_at=None)


def _drawing_set(inp: ReportInput) -> list[Block]:
    out: list[Block] = [Heading("1. Drawing set")]
    docs = list(inp.documents)
    if docs:
        out.append(Table(
            ["File", "Sheets", "Content", "Status"],
            [[d.filename, str(d.page_count), (d.kind or "—").capitalize(), d.status.capitalize()] for d in docs],
            numeric={1},
        ))
    sheets = list(inp.sheets)
    kinds = Counter(_sheet_kind(s) for s in sheets)
    texts = Counter(text_kind(s, inp.sheet_text.get(s.id)) for s in sheets)
    out.append(Para(f"{_plural(len(sheets), 'sheet')}. " + _set_summary(kinds, texts, len(sheets))))
    multi = len({s.document_id for s in sheets}) > 1
    file_names = {d.id: d.filename for d in docs}
    rows = []
    for s in sheets:
        label = inp.labels.get(s.id) or sheet_label(s.sheet_number, s.page_index)
        if multi and s.id not in inp.labels:
            label = f"{label} ({file_names.get(s.document_id, 'file')})"
        rows.append([
            label,
            s.title or "—",
            _type_text(s.sheet_type),
            _sheet_kind(s),
            text_kind(s, inp.sheet_text.get(s.id)),
            _scale(s),
            _status_text(s),
            _num(s.counts.pipe_ft, 0) if s.counts.pipes else "—",
        ])
    out.append(Table(
        ["Sheet", "Title", "Type", "Content", "Text", "Scale", "Status", "New pipe LF"], rows, numeric={7},
        caption="Drawing characteristics per sheet",
    ))
    return out


def _detected(inp: ReportInput) -> list[Block]:
    t = inp.takeoff
    out: list[Block] = [Heading("2. What was detected")]
    pipe = [line for line in t.lines if line.category == "pipe"]
    by_system: dict[str, float] = defaultdict(float)
    sizes: dict[str, set[float]] = defaultdict(set)
    unsized: set[str] = set()
    for line in pipe:
        code = line.system or "UNKNOWN"
        by_system[code] += line.quantity
        if line.size_in is not None:
            sizes[code].add(line.size_in)
        else:
            unsized.add(code)
    if by_system:
        out.append(Table(
            ["System", "Pipe LF", "Sizes"],
            [
                [
                    (SYSTEMS[code].name if code in SYSTEMS else code),
                    _num(lf, 1),
                    ", ".join([size_label(v) or "" for v in sorted(sizes[code])] + (["no size"] if code in unsized else [])),
                ]
                for code, lf in sorted(by_system.items(), key=lambda kv: list(SYSTEMS).index(kv[0]) if kv[0] in SYSTEMS else 99)
            ],
            numeric={1},
            caption="Pipe measured (before waste)",
        ))
    fittings: Counter[str] = Counter()
    fixtures: Counter[str] = Counter()
    for line in t.lines:
        if line.category == "fitting":
            fittings[line.item_type or "other"] += int(line.quantity)
        elif line.category == "fixture":
            fixtures[line.item_type or "other"] += int(line.quantity)
    if fittings:
        out.append(Para("Fittings: " + ", ".join(f"{fitting_name(k)} {v}" for k, v in fittings.most_common()) + "."))
    if fixtures:
        out.append(Para("Fixtures and equipment: " + ", ".join(f"{fixture_name(k)} {v}" for k, v in fixtures.most_common()) + "."))
    analyzed = [s for s in inp.sheets if s.status == "ready"]
    skipped = [s for s in inp.sheets if s.status != "ready"]
    out.append(Para(
        f"{_plural(len(analyzed), 'sheet')} analyzed automatically; {len(skipped)} listed but not analyzed "
        "(covers, legends, schedules, other trades, scans)."
    ))
    if t.warnings:
        out.append(Para("Open review notes from the takeoff:"))
        out.append(Bullets([_report_warning(w) for w in t.warnings]))
    return out


def _row_table(rows: Sequence[ComparisonRow], with_system: bool = True) -> Table:
    data = []
    for r in rows:
        refs = ", ".join(f"{ref.worksheet} r{ref.row}" for ref in r.manual_refs[:4])
        if len(r.manual_refs) > 4:
            refs += f" +{len(r.manual_refs) - 4}"
        data.append([
            r.label,
            _qty(r.ours, r.unit),
            _qty(r.theirs, r.unit),
            _signed(r.difference, r.unit),
            _pct(r.difference_pct),
            _status(r.status),
            ", ".join(r.our_sheets) or "—",
            refs or "—",
        ])
    return Table(
        ["Item", "Takeoff", "Manual", "Difference", "%", "Status", "Takeoff sheets", "Manual rows"],
        data,
        numeric={1, 2, 3, 4},
        status_col=5,
    )


def _is_review_warning(text: str) -> bool:
    """The takeoff's "items still need review" warning (older wording: "flagged for review")."""
    return any(p in text for p in ("still need review", "still needs review", "flagged for review"))


def _comparison_tables(c: Comparison) -> list[Block]:
    out: list[Block] = [Heading("3. Comparison with the manual takeoff")]
    s = c.settings
    out.append(Para(
        f"Tolerances: pipe ±{s.pipe_tolerance_pct:g}% (or ±{s.pipe_tolerance_lf:g} LF for whole-foot rounding), "
        f"fittings ±{s.fitting_tolerance_pct:g}%, valves ±{s.valve_tolerance_pct:g}%, fixtures ±{s.fixture_tolerance_pct:g}% "
        f"(0% = exact). Existing work {'included' if c.include_existing else 'left out'}.",
        muted=True,
    ))
    for note in c.notes:
        out.append(Para(note, muted=True))
    if c.systems:
        out.append(Table(
            ["System", "Takeoff LF", "Manual LF", "Difference", "%", "Status", "Sizes matching"],
            [
                [t.label, _num(t.ours, 1), _num(t.theirs, 1), _signed(t.difference, "LF"), _pct(t.difference_pct),
                 _status(t.status), f"{t.rows_matched} of {t.rows}"]
                for t in c.systems
            ],
            numeric={1, 2, 3, 4},
            status_col=5,
            caption="Pipe by system",
        ))
    for cat in ("pipe", "fitting", "valve", "fixture"):
        rows = [r for r in c.rows if r.category == cat]
        if not rows:
            continue
        out.append(Heading(CATEGORY_LABELS[cat] + (" by system and size" if cat == "pipe" else ""), level=3))
        out.append(_row_table(rows))
    return out


def _discrepancies(inp: ReportInput) -> list[Block]:
    c = inp.comparison
    out: list[Block] = [Heading("4. Discrepancies")]
    missed = [r for r in c.rows if r.status in ("missing", "under")]
    extra = [r for r in c.rows if r.status in ("extra", "over")]

    out.append(Heading("Missed items (in the manual takeoff, missing or short in the takeoff)", level=3))
    if missed:
        out.append(Bullets([
            f"{r.label}: {_qty(r.theirs - r.ours, r.unit)} short "
            f"({'not detected' if r.status == 'missing' else _pct(r.difference_pct)})"
            for r in missed
        ]))
    else:
        out.append(Para("None."))

    out.append(Heading("Possible false positives (only in the takeoff, or more than the manual takeoff)", level=3))
    if extra:
        out.append(Bullets([
            f"{r.label}: {_qty(r.ours - r.theirs, r.unit)} more"
            + (f" on {', '.join(r.our_sheets)}" if r.our_sheets else "")
            + (" — not in the manual takeoff" if r.status == "extra" else f" ({_pct(r.difference_pct)})")
            for r in extra
        ]))
        out.append(Para("Open each one on its sheet and confirm or delete it; the manual takeoff may also be short.", muted=True))
    else:
        out.append(Para("None."))

    out.append(Heading("Ambiguous labels and items without a system", level=3))
    amb: list[str] = []
    unknown = [r for r in c.rows if r.category == "pipe" and r.system == "UNKNOWN"]
    for r in unknown:
        if r.ours:
            amb.append(f"{_qty(r.ours, 'LF')} of pipe has no system in the takeoff ({r.label}).")
    unsized = [r for r in c.rows if r.category == "pipe" and r.size_in is None and r.ours]
    for r in unsized:
        amb.append(f"{_qty(r.ours, 'LF')} of {r.system_name or 'pipe'} has no size in the takeoff.")
    compared_lines = [line for line in inp.lines if line.compared]
    several = [line for line in inp.lines if any("several systems" in n for n in line.notes)]
    for line in several[:10]:
        amb.append(f"Manual row {line.worksheet} r{line.row} “{line.text}” names several systems.")
    no_system = [line for line in compared_lines if "No system found." in line.notes]
    if no_system:
        amb.append(f"{len(no_system)} manual lines name no system (compared on the No system rows or across systems).")
    flagged = next((w for w in c.takeoff_warnings if _is_review_warning(w)), None)
    if flagged:
        amb.append(_report_warning(flagged))
    out.append(Bullets(amb) if amb else Para("None found."))

    out.append(Heading("Repeated details and double counting", level=3))
    rep = [
        _report_warning(w) for w in c.takeoff_warnings
        if any(k in w.lower() for k in ("not-to-scale", "riser", "detail", "counted twice", "share", "repeated", "included twice"))
    ]
    rep.append(
        "Pipe, fittings and fixtures drawn in riser diagrams and details repeat the plans; detected ones there are not "
        "counted (hand-drawn ones are)."
    )
    out.append(Bullets(rep))

    out.append(Heading("Manual takeoff lines not compared", level=3))
    if c.not_compared:
        by_reason: dict[str, list[ManualLine]] = defaultdict(list)
        for line in c.not_compared:
            by_reason[line.reason or "Not compared"].append(line)
        out.append(Table(
            ["Reason", "Lines", "Examples"],
            [
                [reason, str(len(lines)), "; ".join(f"r{line.row} “{line.text[:40]}”" for line in lines[:3])]
                for reason, lines in sorted(by_reason.items(), key=lambda kv: -len(kv[1]))
            ],
            numeric={1},
        ))
    else:
        out.append(Para("Every line was compared."))
    return out


def _effort(c: Comparison) -> list[Block]:
    out: list[Block] = [Heading("5. Correction effort")]
    e = c.correction
    if e is None or (not e.sheets and not e.events):
        out.append(Para("No corrections recorded yet. Review the sheets in the viewer; this section fills in as you work."))
        return out
    out.append(Para(e.note, muted=True))
    rows = [
        [
            s.sheet, str(s.additions), str(s.edits), "—" if e.deletions is None else str(s.deletions), str(s.verified),
            "—" if s.active_minutes is None else f"{s.active_minutes:.0f}",
        ]
        for s in e.sheets
    ]
    rows.append([
        "Total", str(e.additions), str(e.edits), "—" if e.deletions is None else str(e.deletions), str(e.verified),
        "—" if e.active_minutes is None else f"{e.active_minutes:.0f}",
    ])
    out.append(Table(["Sheet", "Added", "Edited", "Deleted", "Verified", "Minutes"], rows, numeric={1, 2, 3, 4, 5}))
    return out


def _limitations(inp: ReportInput) -> list[Block]:
    c = inp.comparison
    items: list[str] = []
    # A scan traced from its image keeps is_raster and gets has_vector (app.pipeline.raster_extract);
    # one that could not be traced has no linework, so nothing on it is detected.
    traced = [s for s in inp.sheets if s.is_raster and s.has_vector]
    untraced = [s for s in inp.sheets if s.is_raster and not s.has_vector]
    if traced:
        items.append(
            f"{_plural(len(traced), 'scanned sheet was', 'scanned sheets were')} traced from the image: every item "
            "found there is flagged for review, and at scan resolution the trace is a starting point the estimator "
            "checks and completes, not a finished takeoff."
        )
    if untraced:
        items.append(
            f"{_plural(len(untraced), 'scanned sheet has', 'scanned sheets have')} nothing traced automatically: "
            "available for manual takeoff (calibrate, draw, count)."
        )
    outlined = [s for s in inp.sheets if text_kind(s, inp.sheet_text.get(s.id)).startswith(("Outlined", "Mostly"))]
    if outlined:
        items.append(
            f"{_plural(len(outlined), 'sheet has', 'sheets have')} outlined (stroked) text: labels, tags and scale notes there can only be read "
            "from CAD comments, OCR or the AI assist; check sizes and scales on them."
        )
    nts = sum(1 for s in inp.sheets if any(v.kind in ("riser", "detail") for v in s.views))
    if nts:
        items.append(
            f"{_plural(nts, 'sheet carries', 'sheets carry')} riser diagrams or details: they are not to scale, so "
            "their pipe is not measured and plan pipe is not counted twice. Vertical pipe is measured floor to floor "
            "from riser marks and level elevations; on a single-storey job it is read from the riser diagrams with "
            "heights from the project settings, and riser-only fittings found there are listed on their own."
        )
    assumed = [ln for ln in inp.takeoff.lines if "height assumed" in (ln.basis or "")]
    if assumed:
        lf = sum(ln.quantity for ln in assumed if ln.unit == "LF")
        items.append(
            f"{_num(lf, 1)} LF of vertical pipe is on lines with at least one assumed height (piping elevation, "
            "roof, depth below the slab, fixture rough-in or receptor rim) until the job's heights are entered in "
            "the project settings."
        )
    if any(r.category == "valve" and r.ours == 0 and r.theirs for r in c.rows):
        items.append(
            "Valves are detected from their symbols on the pipe; a valve drawn with a symbol the set's legend does "
            "not explain can be missed: count it with the count tools or by example."
        )
    no_scale = [s for s in inp.sheets if s.included and s.status == "ready" and not s.scale.pts_per_ft and not s.scale.nts]
    if no_scale:
        items.append(
            f"{_plural(len(no_scale), 'analyzed sheet has', 'analyzed sheets have')} no scale: pipe there has no "
            "length until the sheet is calibrated."
        )
    items += [
        "Pipe material comes from the drawing’s pipe labels, the specification sheets and the legend’s below-floor "
        "line type where the set gives them; otherwise from the project’s material settings by system and size.",
        "Hangers and couplings are calculated by rule (hangers from pipe length and spacing, couplings per stick and "
        "fitting end for each material), not counted on the drawings.",
        "Results describe this drawing set only; they are not an accuracy guarantee for other sets.",
        "The estimator reviews and approves every takeoff; the tool flags uncertainty instead of inventing quantities.",
    ]
    return [Heading("6. Limitations"), Bullets(items)]


def _checklist(c: Comparison) -> list[Block]:
    out: list[Block] = [Heading("7. Proposed acceptance checklist")]
    out.append(Para(
        "Thresholds are proposals to agree with the client after preliminary testing. Each criterion is measured the "
        "same way on every validation project.",
        muted=True,
    ))
    rows = []
    for a in c.acceptance:
        result = "Pass" if a.passed is True else "Fail" if a.passed is False else "To confirm"
        rows.append([a.criterion, a.threshold, a.method, a.measured, result])
    out.append(Table(["Criterion", "Proposed threshold", "How it is measured", "This project", "Result"], rows, status_col=4))
    return out


# ========================================================================= renderers

def _md_cell(text: str) -> str:
    out = str(text).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ")
    return out.replace("<", "\\<").replace(">", "\\>")


def _md_text(text: str) -> str:
    # Neutralize Markdown/HTML control characters coming from uploads.
    out = str(text).replace("\\", "\\\\")
    for ch in ("*", "_", "`", "[", "]", "<", ">", "#"):
        out = out.replace(ch, "\\" + ch)
    return out.replace("\n", " ")


def to_markdown(title: str, blocks: Sequence[Block]) -> str:
    lines = [f"# {_md_text(title)}", ""]
    for b in blocks:
        if isinstance(b, Heading):
            lines += ["#" * b.level + " " + _md_text(b.text), ""]
        elif isinstance(b, Para):
            lines += [f"*{_md_text(b.text)}*" if b.muted else _md_text(b.text), ""]
        elif isinstance(b, Bullets):
            lines += [f"- {_md_text(i)}" for i in b.items] + [""]
        elif isinstance(b, Figures):
            lines += ["| Figure | Value | |", "|---|---|---|"]
            lines += [f"| {_md_cell(a)} | {_md_cell(v)} | {_md_cell(n)} |" for a, v, n in b.items]
            lines.append("")
        elif isinstance(b, Table):
            if b.caption:
                lines += [f"**{_md_text(b.caption)}**", ""]
            lines.append("| " + " | ".join(_md_cell(h) for h in b.headers) + " |")
            lines.append("|" + "|".join("---:" if i in b.numeric else "---" for i in range(len(b.headers))) + "|")
            for row in b.rows:
                lines.append("| " + " | ".join(_md_cell(v) for v in row) + " |")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


_STATUS_CLASS = {
    "Match": "ok", "Pass": "ok",
    "Over": "warn", "Under": "warn",
    "Only in manual": "bad", "Fail": "bad",
    "Only in takeoff": "info", "To confirm": "muted",
}

_CSS = """
:root{--ink:#111827;--muted:#4b5563;--subtle:#6b7280;--line:#e5e7eb;--canvas:#ffffff;--head:#f8fafc;--accent:#1f4bb5;
--ok:#166534;--ok-bg:#dcfce7;--warn:#92400e;--warn-bg:#fef3c7;--bad:#991b1b;--bad-bg:#fee2e2;--info:#5b21b6;--info-bg:#ede9fe;
--mut:#374151;--mut-bg:#f3f4f6}
@media (prefers-color-scheme: dark){:root{--ink:#e5e7eb;--muted:#cbd5e1;--subtle:#94a3b8;--line:#334155;--canvas:#0f172a;
--head:#1e293b;--accent:#93b4ff;--ok:#86efac;--ok-bg:#14532d;--warn:#fcd34d;--warn-bg:#78350f;--bad:#fca5a5;--bad-bg:#7f1d1d;
--info:#c4b5fd;--info-bg:#4c1d95;--mut:#e5e7eb;--mut-bg:#334155}}
*{box-sizing:border-box}
body{margin:0;background:var(--canvas);color:var(--ink);font:14px/1.5 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1100px;margin:0 auto;padding:32px 24px 64px}
h1{font-size:24px;margin:0 0 4px}
h2{font-size:18px;margin:32px 0 8px;padding-top:16px;border-top:1px solid var(--line)}
h3{font-size:15px;margin:20px 0 6px}
p{margin:6px 0}
.muted{color:var(--subtle);font-size:13px}
ul{margin:6px 0 6px 20px;padding:0}
li{margin:2px 0}
.table-wrap{overflow-x:auto;margin:8px 0 12px;border:1px solid var(--line);border-radius:6px}
table{border-collapse:collapse;width:100%;font-size:13px}
caption{caption-side:top;text-align:left;font-weight:600;padding:8px 10px}
th,td{padding:6px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{background:var(--head);font-weight:600;white-space:nowrap}
tr:last-child td{border-bottom:0}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.status{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;font-weight:600;white-space:nowrap}
.status.ok{color:var(--ok);background:var(--ok-bg)}.status.warn{color:var(--warn);background:var(--warn-bg)}
.status.bad{color:var(--bad);background:var(--bad-bg)}.status.info{color:var(--info);background:var(--info-bg)}
.status.muted{color:var(--mut);background:var(--mut-bg)}
.figures{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:8px;margin:12px 0}
.figure{border:1px solid var(--line);border-radius:6px;padding:10px 12px}
.figure .label{font-size:12px;color:var(--subtle)}.figure .value{font-size:16px;font-weight:600;font-variant-numeric:tabular-nums}
.figure .note{font-size:12px;color:var(--muted)}
@media print{main{padding:0;max-width:none}h2{break-after:avoid}.table-wrap{border:0;overflow:visible}tr{break-inside:avoid}
body{font-size:11px}}
@media (max-width:640px){main{padding:16px}}
"""


def to_html(title: str, blocks: Sequence[Block]) -> str:
    e = html.escape
    parts = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{e(title)}</title><style>{_CSS}</style></head><body><main>",
        f"<h1>{e(title)}</h1>",
    ]
    for b in blocks:
        if isinstance(b, Heading):
            level = min(max(b.level, 2), 4)
            parts.append(f"<h{level}>{e(b.text)}</h{level}>")
        elif isinstance(b, Para):
            parts.append(f'<p class="muted">{e(b.text)}</p>' if b.muted else f"<p>{e(b.text)}</p>")
        elif isinstance(b, Bullets):
            parts.append("<ul>" + "".join(f"<li>{e(i)}</li>" for i in b.items) + "</ul>")
        elif isinstance(b, Figures):
            parts.append('<div class="figures">' + "".join(
                f'<div class="figure"><div class="label">{e(a)}</div><div class="value">{e(v)}</div>'
                f'<div class="note">{e(n)}</div></div>'
                for a, v, n in b.items
            ) + "</div>")
        elif isinstance(b, Table):
            head = "".join(f'<th{" class=num" if i in b.numeric else ""}>{e(h)}</th>' for i, h in enumerate(b.headers))
            body = []
            for row in b.rows:
                cells = []
                for i, v in enumerate(row):
                    if i == b.status_col:
                        cls = _STATUS_CLASS.get(v, "muted")
                        cells.append(f'<td><span class="status {cls}">{e(v)}</span></td>')
                    else:
                        cells.append(f'<td{" class=num" if i in b.numeric else ""}>{e(v)}</td>')
                body.append("<tr>" + "".join(cells) + "</tr>")
            caption = f"<caption>{e(b.caption)}</caption>" if b.caption else ""
            parts.append(f'<div class="table-wrap"><table>{caption}<thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>')
    parts.append("</main></body></html>")
    return "\n".join(parts)
