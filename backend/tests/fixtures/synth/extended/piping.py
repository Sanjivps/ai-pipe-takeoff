"""The extended building's plumbing, as data: runs, fixtures, components, connections.

One :class:`LevelModel` per level, in building feet. Runs are tagged with the *region*
they belong to:

* ``main``     - outside the restroom callout; drawn and counted on the level plan;
* ``restroom`` - inside the callout; drawn and counted on the enlarged plan (P1.1). The
  ``simplified`` ones (mains, headers, stacks) are ALSO drawn on the level plan as
  reference-only linework (truth: ``extra.reference_only``), like a real main plan that
  still shows the restroom piping it refers to the enlarged plan for.

Pipes that cross the callout edge are split exactly on it (``CALLOUT_EDGE_X``): the
level-plan part ends there and the enlarged-plan part starts there, so the set never
double counts.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from ..model import Label
from .common import CALLOUT_EDGE_X as EDGE, MISMATCH, in_callout

Pt = tuple[float, float]


# ----------------------------------------------------------------------------- fixtures
_WH_R = 1.15


def fixture_points(kind: str, at: Pt, facing: str) -> dict[str, Pt]:
    """Connection points of a plan fixture block (mirrors ``symbols.fixture``)."""
    f = {"S": (0.0, 1.0), "N": (0.0, -1.0), "E": (1.0, 0.0), "W": (-1.0, 0.0)}[facing]
    t = (f[1], -f[0])

    def m(a: float, b: float) -> Pt:
        return (round(at[0] + a * t[0] + b * f[0], 6), round(at[1] + a * t[1] + b * f[1], 6))

    if kind == "WC":
        return {"waste": m(0.0, 1.30), "cw": m(-0.55, 0.72), "vent": m(0.55, 0.72)}
    if kind == "UR":
        return {"waste": m(0.0, 0.60), "cw": m(0.0, 0.10), "vent": m(0.45, 0.30)}
    if kind == "LV":
        return {"waste": m(0.0, 0.85), "cw": m(-0.40, 0.30), "hw": m(0.40, 0.30), "vent": m(0.0, 0.30)}
    if kind == "FD":
        return {"waste": m(0.0, 0.0)}
    if kind == "JS":
        return {"waste": m(0.0, 1.10), "cw": m(-0.45, 0.15), "hw": m(0.45, 0.15), "vent": m(0.0, 0.15)}
    if kind == "EWC":
        return {"waste": m(0.0, 0.70), "cw": m(0.40, 0.12), "vent": m(-0.40, 0.12)}
    if kind == "WH":
        k = math.sqrt(_WH_R * _WH_R - 0.25)
        return {"cw": m(-0.5, k), "hw": m(0.5, k), "gas": m(0.0, -_WH_R), "hwr": m(_WH_R, 0.0)}
    raise KeyError(kind)


@dataclass(frozen=True)
class FixtureDef:
    key: str  # unique per level, e.g. 'WCM1'
    kind: str  # symbols.FIXTURE_KINDS key ('WC', 'UR' ...)
    at: Pt
    facing: str = "S"
    prefer: Optional[str] = None

    @property
    def region(self) -> str:
        return "restroom" if in_callout(self.at) else "main"

    @property
    def points(self) -> dict[str, Pt]:
        return fixture_points(self.kind, self.at, self.facing)


# ----------------------------------------------------------------------------- runs
LabelDef = tuple  # (mode, pref, seg, text)


def L(mode: str = "break", pref: float = 0.5, seg: Optional[int] = None, text: Optional[str] = None) -> LabelDef:
    return (mode, pref, seg, text)


@dataclass(frozen=True)
class RunDef:
    name: str
    system: str
    size: float
    pts: tuple[Pt, ...]
    labels: tuple[LabelDef, ...] = ()
    token: Optional[str] = None
    existing: bool = False
    riser_start: bool = False
    riser_end: bool = False
    simplified: bool = False  # restroom main also shown (reference only) on the level plan

    @property
    def region(self) -> str:
        mid = self.pts[len(self.pts) // 2] if len(self.pts) > 2 else (
            (self.pts[0][0] + self.pts[1][0]) / 2, (self.pts[0][1] + self.pts[1][1]) / 2)
        return "restroom" if in_callout(mid) else "main"

    def make_labels(self) -> list[Label]:
        return [Label(mode=m, pref=p, seg=s, text=t) for m, p, s, t in self.labels]


@dataclass(frozen=True)
class CompDef:
    kind: str
    run: str
    at: Pt
    tag: Optional[str] = None
    prefer: Optional[str] = None
    side: float = 1.0


@dataclass(frozen=True)
class ConnDef:
    """Fixture ``key`` is served by run ``run`` for ``system`` (schedule cross-check)."""
    fixture: str
    system: str
    run: str


@dataclass
class LevelModel:
    level: str
    runs: list[RunDef] = field(default_factory=list)
    fixtures: list[FixtureDef] = field(default_factory=list)
    comps: list[CompDef] = field(default_factory=list)
    conns: list[ConnDef] = field(default_factory=list)

    def run(self, name: str) -> RunDef:
        return next(r for r in self.runs if r.name == name)

    def fixture(self, key: str) -> FixtureDef:
        return next(f for f in self.fixtures if f.key == key)


# ============================================================================ restroom
def _restroom(level: str, m: LevelModel) -> None:
    """Back-to-back restroom group around a plumbing chase (walls at x = 11.0 / 13.4)."""
    l1 = level == "LEVEL 1"
    fx = [FixtureDef("WCM1", "WC", (10.8, 2.2), "W", "W"), FixtureDef("UR", "UR", (10.8, 5.4), "W", "W"),
          FixtureDef("LVM", "LV", (10.8, 9.4), "W", "W"), FixtureDef("WCW1", "WC", (13.6, 3.8), "E", "E"),
          FixtureDef("WCW2", "WC", (13.6, 7.0), "E", "E"), FixtureDef("LVW", "LV", (13.6, 10.6), "E", "E")]
    if l1:
        fx += [FixtureDef("FDM", "FD", (6.0, 6.6), "S", "SW"), FixtureDef("FDW", "FD", (19.0, 8.4), "S", "S"),
               FixtureDef("EWC", "EWC", (16.6, 14.2), "S", "E")]
    m.fixtures += fx
    P = {f.key: f.points for f in fx}
    p = "" if l1 else "2"
    R = m.runs.append
    C = m.conns.append

    # ---- sanitary / waste: stack in the chase (x = 12.2), WS-1 at its north end
    if l1:
        R(RunDef("san_stack", "SAN", 4, ((12.2, 1.4), (12.2, 16.4), (EDGE, 16.4)), riser_start=True,
                 labels=(L(pref=0.82, seg=1),), simplified=True))
    else:
        R(RunDef("san2_stack", "SAN", 4, ((12.2, 11.2), (12.2, 1.4)), riser_end=True,
                 labels=(L(pref=0.62, text='4" CI'),), simplified=True))
    for key, size, lab in (("WCM1", 3, (L(pref=0.3),)), ("UR", 2, ()), ("LVM", 2, ()), ("WCW1", 3, ()),
                           ("WCW2", 3, ()), ("LVW", 2, ())):
        w = P[key]["waste"]
        R(RunDef(f"san{p}_{key.lower()}", "SAN", size, (w, (12.2, w[1])), token="W", labels=lab))
        C(ConnDef(key, "SAN", f"san{p}_{key.lower()}"))
    if l1:
        R(RunDef("san_fdm", "SAN", 3, (P["FDM"]["waste"], (12.2, 6.6)), token="W",
                 labels=(L(pref=0.35, text='3" PVC'),)))
        R(RunDef("san_fdw", "SAN", 3, (P["FDW"]["waste"], (12.2, 8.4)), token="W", labels=(L(pref=0.4),)))
        R(RunDef("san_ewc", "SAN", 2, (P["EWC"]["waste"], (16.6, 16.4)), token="W"))
        C(ConnDef("FDM", "SAN", "san_fdm"))
        C(ConnDef("FDW", "SAN", "san_fdw"))
        C(ConnDef("EWC", "SAN", "san_ewc"))
        m.comps.append(CompDef("cleanout", "san_stack", (20.5, 16.4), prefer="N"))

    # ---- vent: header in the chase (x = 12.85)
    if l1:
        # the header grows from 2" to 3" toward VS-1: both sizes are called out (a size change
        # nobody labels cannot be counted)
        R(RunDef("vent_h1", "VENT", 2, ((12.85, 2.75), (12.85, 8.0)), labels=(L(pref=0.75),), simplified=True))
        R(RunDef("vent_h2", "VENT", 3, ((12.85, 8.0), (12.85, 12.6)), riser_end=True, labels=(L(pref=0.5),),
                 simplified=True))
    else:
        R(RunDef("vent2_h", "VENT", 2, ((12.85, 1.2), (12.85, 6.45)), riser_start=True,
                 labels=(L(pref=0.75, text='2"V CI'),), simplified=True))
    for key, size in (("WCM1", 2), ("WCW1", 2), ("UR", 1.5), ("WCW2", 2)):
        v = P[key]["vent"]
        lab = (L(mode="leader", pref=0.3),) if key == "UR" else ()
        R(RunDef(f"vent{p}_{key.lower()}", "VENT", size, (v, (12.85, v[1])), labels=lab))
        C(ConnDef(key, "VENT", f"vent{p}_{key.lower()}"))

    # ---- domestic cold water: header in the chase (x = 11.5)
    if l1:
        R(RunDef("cw_rr1", "CW", 1.25, ((EDGE, 9.0), (23.8, 9.0), (23.8, 13.3), (11.5, 13.3)),
                 labels=(L(pref=0.62, seg=2),), simplified=True))
    else:
        R(RunDef("cw2_rr1", "CW", 1.25, ((EDGE, 13.3), (11.5, 13.3)), labels=(L(pref=0.6),), simplified=True))
    R(RunDef(f"cw{p}_rr2", "CW", 1, ((11.5, 13.3), (11.5, 1.65), P["WCM1"]["cw"]), labels=(L(pref=0.3, seg=0),),
             simplified=True))
    C(ConnDef("WCM1", "CW", f"cw{p}_rr2"))
    mismatch = MISMATCH[0] == level
    for key, size, end, lab in (("WCW1", 1, P["WCW1"]["cw"], (L(mode="leader", pref=0.75),)),
                                ("UR", 0.75, (10.6, 5.0), ()),
                                ("WCW2", MISMATCH[3] if mismatch else 1, P["WCW2"]["cw"],
                                 (L(mode="leader", pref=0.75),)),
                                ("LVM", 0.5, P["LVM"]["cw"], ()), ("LVW", 0.5, P["LVW"]["cw"], ())):
        R(RunDef(f"cw{p}_{key.lower()}", "CW", size, ((11.5, end[1]), end), labels=lab))
        C(ConnDef(key, "CW", f"cw{p}_{key.lower()}"))
    if l1:
        R(RunDef("cw_ewc", "CW", 0.5, ((17.0, 13.3), P["EWC"]["cw"])))
        C(ConnDef("EWC", "CW", "cw_ewc"))

    # ---- domestic hot water: header in the chase (x = 11.75), lavatories only
    if l1:
        R(RunDef("hw_rr1", "HW", 0.75, ((EDGE, 7.0), (23.4, 7.0), (23.4, 12.9), (11.75, 12.9)),
                 labels=(L(pref=0.55, seg=2),), simplified=True))
        R(RunDef("hwr_in", "HWR", 0.5, ((23.4, 10.2), (EDGE, 10.2)), labels=(L(mode="leader", pref=0.5),),
                 simplified=True))
    else:
        R(RunDef("hw2_rr1", "HW", 0.75, ((EDGE, 12.9), (11.75, 12.9)), labels=(L(pref=0.62),), simplified=True))
    R(RunDef(f"hw{p}_rr2", "HW", 0.5, ((11.75, 12.9), (11.75, 9.8), P["LVM"]["hw"]), labels=(L(pref=0.3, seg=0),),
             simplified=True))
    C(ConnDef("LVM", "HW", f"hw{p}_rr2"))
    R(RunDef(f"hw{p}_lvw", "HW", 0.5, ((11.75, P["LVW"]["hw"][1]), P["LVW"]["hw"])))
    C(ConnDef("LVW", "HW", f"hw{p}_lvw"))


# ============================================================================ level 1
def level1() -> LevelModel:
    m = LevelModel("LEVEL 1")
    _restroom("LEVEL 1", m)
    js = FixtureDef("JS", "JS", (27.0, 0.67), "S", "E")
    wh = FixtureDef("WH", "WH", (34.0, 4.0), "S", "SW")
    fd1 = FixtureDef("FD1", "FD", (33.0, 12.6), "S", "W")
    m.fixtures += [js, wh, fd1]
    J, W = js.points, wh.points
    R = m.runs.append
    # sanitary (below grade): building drain from the restroom group to the site sewer
    R(RunDef("san_bldg", "SAN", 4, ((EDGE, 16.4), (60.0, 16.4), (60.0, 51.33)),
             labels=(L(pref=0.22, seg=0, text='4"S PVC'), L(pref=0.62, seg=1))))
    R(RunDef("san_js", "SAN", 3, (J["waste"], (27.0, 16.4)), token="W", labels=(L(pref=0.78),)))
    R(RunDef("san_fd1", "SAN", 3, (fd1.points["waste"], (33.0, 16.4)), token="W", labels=(L(pref=0.5),)))
    # storm (below grade) from roof leader SR-1
    R(RunDef("st_main", "STORM", 4, ((56.8, 1.6), (56.8, 12.0), (70.0, 12.0), (70.0, 51.33)), riser_start=True,
             labels=(L(pref=0.4, seg=1, text='4" PVC'), L(pref=0.72, seg=2))))
    # domestic cold water service, risers and branches
    R(RunDef("cw_svc", "CW", 2, ((40.4, 0.67), (40.4, 9.0), (39.2, 9.0)), labels=(L(pref=0.72, seg=0),)))
    R(RunDef("cw_rise", "CW", 1.25, ((39.2, 9.0), (39.2, 2.0)), riser_end=True, labels=(L(pref=0.22),)))
    R(RunDef("cw_w", "CW", 1.25, ((39.2, 9.0), (EDGE, 9.0)), labels=(L(pref=0.62, text='1 1/4"CW CU'),)))
    R(RunDef("cw_wh", "CW", 0.75, ((33.5, 9.0), W["cw"])))
    R(RunDef("cw_js", "CW", 0.75, ((26.55, 9.0), J["cw"]), labels=(L(mode="leader", pref=0.3),)))
    # hot water from WH-1, riser WR-2 and the restroom branch
    R(RunDef("hw_a", "HW", 0.75, (W["hw"], (34.5, 7.0))))
    R(RunDef("hw_e", "HW", 0.75, ((34.5, 7.0), (38.0, 7.0), (38.0, 2.0)), riser_end=True,
             labels=(L(pref=0.82, seg=1),)))
    R(RunDef("hw_w", "HW", 0.75, ((34.5, 7.0), (EDGE, 7.0)), labels=(L(pref=0.42, text='3/4" CU'),)))
    R(RunDef("hw_js", "HW", 0.75, ((27.45, 7.0), J["hw"])))
    R(RunDef("hwr", "HWR", 0.5, ((EDGE, 10.2), (36.4, 10.2), (36.4, 4.0), W["hwr"]),
             labels=(L(pref=0.5, seg=0),)))
    # gas: existing service, new branch to the water heater
    R(RunDef("gas_e", "GAS", 1, ((32.2, 0.67), (32.2, 2.0)), existing=True, labels=(L(mode="leader"),)))
    R(RunDef("gas_wh", "GAS", 0.75, ((32.2, 2.0), (34.0, 2.0), W["gas"]), labels=(L(mode="leader", seg=0),)))
    m.comps += [
        CompDef("gate_valve", "cw_svc", (40.4, 2.6)),
        CompDef("strainer", "cw_svc", (40.4, 4.4)),
        CompDef("ball_valve", "cw_rise", (39.2, 5.5)),
        CompDef("ball_valve", "hw_e", (38.0, 4.6)),
        CompDef("ball_valve", "cw_w", (30.0, 9.0)),
        CompDef("ball_valve", "hw_w", (29.6, 7.0)),
        CompDef("ball_valve", "cw_wh", (33.5, 8.2)),
        CompDef("union", "cw_wh", (33.5, 5.6)),
        CompDef("union", "hw_a", (34.5, 5.45)),
        CompDef("ball_valve", "hw_a", (34.5, 6.3)),
        CompDef("ball_valve", "gas_wh", (33.0, 2.0)),
        CompDef("union", "gas_wh", (34.0, 2.42)),
        CompDef("balancing_valve", "hwr", (29.4, 10.2), tag="BV-1", prefer="S"),
        CompDef("pt_port", "hwr", (30.3, 10.2), side=-1.0),
        CompDef("check_valve", "hwr", (36.4, 5.4), tag="CV", prefer="E"),
        CompDef("cleanout", "san_bldg", (46.0, 16.4), prefer="S"),
        CompDef("cleanout", "san_bldg", (60.0, 34.0), prefer="E"),
        CompDef("cleanout", "st_main", (70.0, 30.0), prefer="E"),
    ]
    m.conns += [ConnDef("JS", "SAN", "san_js"), ConnDef("JS", "CW", "cw_js"), ConnDef("JS", "HW", "hw_js"),
                ConnDef("WH", "CW", "cw_wh"), ConnDef("WH", "HW", "hw_a"), ConnDef("WH", "HWR", "hwr"),
                ConnDef("WH", "GAS", "gas_wh"), ConnDef("FD1", "SAN", "san_fd1")]
    return m


# ============================================================================ level 2
def level2() -> LevelModel:
    m = LevelModel("LEVEL 2")
    _restroom("LEVEL 2", m)
    R = m.runs.append
    R(RunDef("cw2_m", "CW", 1.25, ((39.2, 2.0), (39.2, 13.3), (EDGE, 13.3)), riser_start=True,
             labels=(L(pref=0.62, seg=1, text='1 1/4" CU'), L(pref=0.45, seg=0))))
    R(RunDef("hw2_m", "HW", 0.75, ((38.0, 2.0), (38.0, 12.9), (EDGE, 12.9)), riser_start=True,
             labels=(L(pref=0.8, seg=1), L(pref=0.5, seg=0))))
    m.comps += [CompDef("ball_valve", "cw2_m", (30.0, 13.3)), CompDef("ball_valve", "hw2_m", (32.0, 12.9))]
    return m


def level_model(level: str) -> LevelModel:
    m = level1() if level == "LEVEL 1" else level2()
    names = [r.name for r in m.runs]
    assert len(names) == len(set(names)), names
    assert len({f.key for f in m.fixtures}) == len(m.fixtures)
    return m
