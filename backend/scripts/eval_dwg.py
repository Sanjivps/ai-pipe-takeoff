#!/usr/bin/env python
"""DWG intake check: a DWG must read (and analyse) like the DXF of the same drawing.

    backend/.venv/bin/python backend/scripts/eval_dwg.py                 # synthetic twins (extraction)
    backend/.venv/bin/python backend/scripts/eval_dwg.py --e2e           # + full analysis of each twin
    backend/.venv/bin/python backend/scripts/eval_dwg.py --acad DIR      # + AutoCAD's DWG/DXF pairs in DIR
    backend/.venv/bin/python backend/scripts/eval_dwg.py --fetch-acad    # download those pairs first

Needs ``estimator-dwg2dxf`` (``tools/dwg2dxf/build.sh``, or the Docker image).

1. Synthetic twins: every plan of ``tests/fixtures/cad/plumbing_dxf.py`` (layout, model only,
   junk) is written as a DWG 2000, 2004, 2010, 2013 and 2018 by ``estimator-dwg2dxf --to-dwg``,
   converted back the way an upload is (``app.pipeline.dwg_convert``) and read by
   ``dxf_extract``: same sheets, exact scales, per layer the same segments and length, same text.
2. ``--e2e``: each twin and its DXF are uploaded to an in-process API and analysed; the
   takeoff (LF per system and size, fittings, fixtures, the sheet's scale) must be equal.
3. ``--acad``: the drawing AutoCAD saved as DWG R14, 2000, 2004, 2007, 2010, 2013 and 2018,
   with AutoCAD's own DXF of each (ACadSharp's ``samples/`` folder, MIT; ``--fetch-acad``
   downloads them at a pinned commit and checks their SHA-256). The converted DWG must give the
   same sheets and the same model-space geometry and text as AutoCAD's DXF. Leaders and
   multileaders are left out (AutoCAD's DXF carries its own drawing of them, see
   ``tests/dwg_helpers.ANNOTATION_TYPES``); R14, which has no DXF twin of its own, is compared
   with the 2000 DXF by length and text count.

Exit status 1 when anything differs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
for p in (BACKEND, BACKEND / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

#: ACadSharp v3.8.0 (the version tools/dwg2dxf builds with): samples/ at this commit.
ACAD_COMMIT = "3a1c66b9932f9e2dbfbbf3f03660c97d52e49b02"
ACAD_URL = f"https://raw.githubusercontent.com/DomCR/ACadSharp/{ACAD_COMMIT}/samples/"
ACAD_FILES = {
    "sample_AC1014.dwg": "d1ec4519be14ac49ecab5ec024ad951271e00261a1851f623a784a97ba6ede73",
    "sample_AC1015.dwg": "8ffbdc713f5838cbbb1596a8422e2b607e5c9e79921e852cbb5abee4af76ea4e",
    "sample_AC1015_ascii.dxf": "4f7d7f0d3957d4d32c6c43e4c600eea8e90fc0fcb1b36b11256095a9789a923f",
    "sample_AC1018.dwg": "7d26f908516ec5fb89cc8054af33aff233b68a7b63208bbc5b7f9f4d9bff9866",
    "sample_AC1018_ascii.dxf": "71117bafa8f0d9816607768c8fb21676c83f99892c537711a68c24aa7e06e798",
    "sample_AC1021.dwg": "70b5efec9a3c230a9892e810154a760fe72311b1e730fb582f22950135da770a",
    "sample_AC1021_ascii.dxf": "39ebdd9a48fef7a6240a04e3b5ca6d45ba5bb30b560fb9dadf26774e1af83731",
    "sample_AC1024.dwg": "53ecc28e54ff0bbfb022989c47fd1cb16eb07a98825309b66cdf316d900fe4ce",
    "sample_AC1024_ascii.dxf": "c97e857047ad4cecd84754ea1a8638e47508e339fd489f1e895ee7332127b372",
    "sample_AC1027.dwg": "4c63508dd794d5cdfb56c60aded47928999b02619ea8c2ef435a4b74e60d24d6",
    "sample_AC1027_ascii.dxf": "4f26752008643642c37f7bab410b23cfd8b6dd9ee3aaa19746b612ea956b61e6",
    "sample_AC1032.dwg": "0e8faaca949c9429c92240082d9ea4d3524aca5baf7c7815ec439245c321b528",
    "sample_AC1032_ascii.dxf": "c2934f616ecd7097e773b85e5d6e0548d21ccc635abcc8e7276f7d4a585a7ae2",
}
ACAD_CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "estimator" / "acadsharp-samples"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch_acad(dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for name, digest in ACAD_FILES.items():
        target = dest / name
        if target.is_file() and _sha256(target) == digest:
            continue
        print(f"downloading {name} ...", file=sys.stderr)
        tmp = target.with_suffix(target.suffix + ".part")
        with urllib.request.urlopen(ACAD_URL + name, timeout=120) as r, open(tmp, "wb") as fh:  # noqa: S310 - fixed https URL
            fh.write(r.read())
        if _sha256(tmp) != digest:
            tmp.unlink()
            raise SystemExit(f"{name}: SHA-256 does not match the pinned sample")
        tmp.replace(target)
    return dest


def synthetic(out: Path, e2e: bool) -> list[tuple[str, str, list[str]]]:
    import dwg_helpers as H
    from fixtures.cad import plumbing_dxf

    rows: list[tuple[str, str, list[str]]] = []
    twins: dict[str, list[tuple[str, Path]]] = {}
    for variant in plumbing_dxf.VARIANTS:
        dxf, _ = plumbing_dxf.write(variant, out)
        want = H.summarize(dxf)
        for version in H.VERSIONS:
            t0 = time.perf_counter()
            try:
                dwg, back = H.round_trip(dxf, version, out)
                diffs = H.differences(H.summarize(back), want)
                twins.setdefault(variant, []).append((version, dwg))
            except Exception as exc:  # noqa: BLE001 - reported as a failed row
                diffs = [f"error: {exc}"]
            rows.append((f"{variant} DWG {H.VERSION_NAMES[version]} ({version})",
                         f"extraction {time.perf_counter() - t0:.1f}s", diffs))
    if e2e:
        rows += _e2e(out, twins)
    return rows


def _takeoff_numbers(client, pid: str) -> dict:
    sheets = client.get(f"/api/projects/{pid}/sheets").json()
    details = [client.get(f"/api/sheets/{s['id']}").json() for s in sheets]
    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    from collections import Counter

    lines = Counter()
    for line in takeoff["lines"]:
        key = (line["category"], line.get("item_type"), line.get("system"), line.get("size_label"), line["description"],
               line.get("existing"))
        lines[json.dumps(key, default=str)] += round(float(line["quantity"]), 2)
    return {
        "sheets": [(s["sheet_number"], s["title"], s["sheet_type"], s["scale"]["pts_per_ft"]) for s in sheets],
        "pipe_ft": round(takeoff["summary"]["total_pipe_ft"], 2),
        "by_system_ft": {k: round(v, 2) for k, v in takeoff["summary"]["by_system_ft"].items()},
        "fittings": dict(Counter(f["type"] for d in details for f in d["fittings"])),
        "fixtures": dict(Counter(f["type"] for d in details for f in d["fixtures"])),
        "pipes": sum(len(d["pipes"]) for d in details),
        "lines": dict(lines),
    }


def _e2e(out: Path, twins: dict[str, list[tuple[str, Path]]]) -> list[tuple[str, str, list[str]]]:
    import io

    from fastapi.testclient import TestClient

    import dwg_helpers as H
    from app import jobs
    from app.main import create_app
    from e2e_helpers import wait_job

    rows: list[tuple[str, str, list[str]]] = []
    with tempfile.TemporaryDirectory(prefix="dwg-eval-") as data:
        os.environ.update({"DATA_DIR": data, "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
                           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(Path(data) / "no-dist"), "AUTH_REQUIRED": "0",
                           "ALLOWED_HOSTS": "localhost,127.0.0.1,testserver", "APP_PASSWORD": ""})
        from app.config import reset_settings

        reset_settings()  # the conversions above read the settings before DATA_DIR was set

        def analyse(path: Path) -> tuple[dict, float]:
            t0 = time.perf_counter()
            pid = client.post("/api/projects", json={"name": path.name}).json()["id"]
            r = client.post(f"/api/projects/{pid}/documents",
                            files={"file": (path.name, io.BytesIO(path.read_bytes()), "application/octet-stream")})
            assert r.status_code == 201, r.text
            job = wait_job(client, r.json()["job"]["id"], 600)
            assert job["status"] == "done", job
            return _takeoff_numbers(client, pid), time.perf_counter() - t0

        with TestClient(create_app()) as client:
            for variant, pairs in twins.items():
                want, _ = analyse(out / f"cad_{variant}.dxf")
                for version, dwg in pairs:
                    got, seconds = analyse(dwg)
                    diffs = [f"{k}: {got[k]} instead of {want[k]}" for k in want if got[k] != want[k]]
                    rows.append((f"{variant} DWG {H.VERSION_NAMES[version]} analysed",
                                 f"{want['pipe_ft']} LF, {sum(want['fittings'].values())} fittings, "
                                 f"{sum(want['fixtures'].values())} fixtures; {seconds:.1f}s", diffs))
        jobs.shutdown(wait=True)
    return rows


def autocad(src: Path, out: Path) -> list[tuple[str, str, list[str]]]:
    import dwg_helpers as H
    from app.pipeline import dwg_convert

    rows: list[tuple[str, str, list[str]]] = []
    for version in ("AC1014", "AC1015", "AC1018", "AC1021", "AC1024", "AC1027", "AC1032"):
        dwg = src / f"sample_{version}.dwg"
        twin = src / f"sample_{'AC1015' if version == 'AC1014' else version}_ascii.dxf"
        if not dwg.is_file() or not twin.is_file():
            rows.append((f"AutoCAD {H.VERSION_NAMES[version]} ({version})", "", [f"missing {dwg.name} or {twin.name}"]))
            continue
        back = out / f"acad_{version}.dxf"
        t0 = time.perf_counter()
        try:
            dwg_convert.convert(dwg, back, timeout=120)
            seconds = time.perf_counter() - t0
            if version == "AC1014":  # R14: one drawing saved again; no paper-space layouts before 2000
                diffs = H.differences(H.summarize_model(back, skip_types=H.ANNOTATION_TYPES, fold_case=True),
                                      H.summarize_model(twin, skip_types=H.ANNOTATION_TYPES, fold_case=True),
                                      rtol=0.02, exact=False)
            else:
                diffs = H.differences(H.summarize(back), H.summarize(twin))
                diffs += H.differences(H.summarize_model(back, skip_types=H.ANNOTATION_TYPES),
                                       H.summarize_model(twin, skip_types=H.ANNOTATION_TYPES))
        except Exception as exc:  # noqa: BLE001
            seconds, diffs = time.perf_counter() - t0, [f"error: {exc}"]
        rows.append((f"AutoCAD {H.VERSION_NAMES[version]} ({version}) vs {twin.name}", f"convert {seconds:.1f}s", diffs))
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--e2e", action="store_true", help="also analyse every twin through the API (minutes)")
    ap.add_argument("--acad", type=Path, help="folder with ACadSharp's sample_AC10xx.dwg / _ascii.dxf files")
    ap.add_argument("--fetch-acad", action="store_true", help=f"download the AutoCAD samples to {ACAD_CACHE}")
    ap.add_argument("--keep", type=Path, help="write the twins and converted files here (default: a temp dir)")
    args = ap.parse_args(argv)
    logging.disable(logging.WARNING)
    os.environ.setdefault("LLM_DISABLED", "1")

    import dwg_helpers as H

    if not H.converter_available():
        print("estimator-dwg2dxf is not installed: run tools/dwg2dxf/build.sh", file=sys.stderr)
        return 2
    acad = fetch_acad(args.acad or ACAD_CACHE) if args.fetch_acad else args.acad
    with tempfile.TemporaryDirectory(prefix="dwg-twins-") as tmp:
        out = args.keep or Path(tmp)
        out.mkdir(parents=True, exist_ok=True)
        t0 = time.perf_counter()
        rows = synthetic(out, args.e2e)
        if acad:
            rows += autocad(acad, out)
    failed = 0
    for name, info, diffs in rows:
        status = "same" if not diffs else "DIFFERS"
        failed += bool(diffs)
        print(f"{status:8} {name:48} {info}")
        for d in diffs[:8]:
            print(f"           {d}")
    print(f"\n{len(rows)} checks, {failed} with differences, {time.perf_counter() - t0:.0f}s")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
