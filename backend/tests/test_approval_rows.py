"""Approvals made before Track I keep their meaning: the takeoff lines it regroups (fittings
and hangers with a material, fixture lines split by size code) are compared with an older
approval in the line identity that approval was made with (``approval.ROWS_VERSION``)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from app.schemas import ItemRef, Takeoff, TakeoffLine, TakeoffSummary
from app.services import approval
from app.takeoff import vertical_drops


def _line(category, qty, *, material=None, item_type=None, tag=None, by_sheet=None, basis=None, unit="EA"):
    return TakeoffLine(category=category, system="SAN" if category != "fixture" else None, description=f"{category}",
                       item_type=item_type, size_in=4.0, size_label='4"', material=material, quantity=qty, unit=unit,
                       quantity_with_waste=qty, tag=tag, by_sheet=by_sheet or {"P1": qty}, basis=basis,
                       item_refs=[ItemRef(sheet_id="s", sheet_label="P1", kind="fitting", id="x")])


def _takeoff(lines):
    return Takeoff(project_id="p", generated_at=datetime.now(timezone.utc), lines=lines, summary=TakeoffSummary())


HUB, NOHUB = "Cast Iron Hub & Spigot (ASTM A74)", "Cast Iron No-Hub (CISPI 301)"


def test_a_release_1_approval_still_holds_when_only_the_line_identity_changed():
    old = _takeoff([  # as release 1 listed it
        _line("fitting", 3, item_type="elbow_90"),
        _line("fitting", 4, item_type="coupling", material=NOHUB, basis="4 for 30.72 LF"),
        _line("hanger", 2, item_type="hanger"),
        _line("fixture", 5, item_type="other", tag="WHA"),
    ])
    new = _takeoff([  # the same quantities as release 2 lists them
        _line("fitting", 2, item_type="elbow_90", material=HUB),
        _line("fitting", 1, item_type="elbow_90", material=NOHUB),
        _line("fitting", 4, item_type="coupling", material=NOHUB, basis="4 for 30.72 LF"),
        _line("hanger", 2, item_type="hanger", material=NOHUB),
        _line("fixture", 3, item_type="other", tag="WHA"),
        _line("fixture", 2, item_type="other", tag="WHA"),
    ])
    legacy_rows = json.loads(json.dumps(approval.takeoff_rows(old)))  # release 1 stored these (no rows_version)
    assert approval.takeoff_hash(new) != approval.takeoff_hash(old)
    assert approval._same_quantities(legacy_rows, approval.takeoff_rows(new, approval._rows_version({})))
    assert not approval._same_quantities(legacy_rows, approval.takeoff_rows(new))  # compared as release 2


def test_a_real_change_still_voids_the_old_approval():
    old = _takeoff([_line("fitting", 3, item_type="elbow_90"), _line("hanger", 2, item_type="hanger")])
    fewer_hangers = _takeoff([_line("fitting", 3, item_type="elbow_90", material=HUB),
                              _line("hanger", 1, item_type="hanger", material=HUB)])
    stored = json.loads(json.dumps(approval.takeoff_rows(old)))
    assert not approval._same_quantities(stored, approval.takeoff_rows(fewer_hangers, 1))


def test_new_approvals_record_their_rows_version():
    assert approval._rows_version({"rows_version": approval.ROWS_VERSION}) == approval.ROWS_VERSION == 3
    assert approval._rows_version({}) == 1 and approval._rows_version({"rows_version": "x"}) == 1


def test_a_release_2_approval_holds_when_riser_only_fittings_gain_their_material():
    """Release 3 gives the riser-only fittings (read from the riser diagrams) the material of their
    vertical pipe; an approval made before keeps its meaning while the quantities are the same."""
    riser = dict(item_type="tee", basis=vertical_drops.FITTING_BASIS)
    old = _takeoff([_line("fitting", 3, item_type="elbow_90", material=HUB), _line("fitting", 2, **riser)])
    new = _takeoff([_line("fitting", 3, item_type="elbow_90", material=HUB),
                    _line("fitting", 2, material="PVC DWV (ASTM D2665)", **riser)])
    stored = json.loads(json.dumps(approval.takeoff_rows(old, 2)))
    assert approval._same_quantities(stored, approval.takeoff_rows(new, approval._rows_version({"rows_version": 2})))
    assert not approval._same_quantities(stored, approval.takeoff_rows(new))  # compared as release 3
    more = _takeoff([_line("fitting", 3, item_type="elbow_90", material=HUB),
                     _line("fitting", 3, material="PVC DWV (ASTM D2665)", **riser)])
    assert not approval._same_quantities(stored, approval.takeoff_rows(more, 2))  # a real change still counts
