"""DWG intake: Estimator's converter (tools/dwg2dxf, app/pipeline/dwg_convert.py) and the
sandbox it runs in (app.sandbox.run_program).

The converter tests need ``estimator-dwg2dxf`` (``tools/dwg2dxf/build.sh``, or the Docker
image) and skip without it. They write DWG twins of the synthetic DXF plans in each DWG
version the converter writes, convert them back the way an upload is converted, and require
the same sheets, geometry and text as the DXF (tests/dwg_helpers.py); one twin goes through
the whole API and must meet the DXF thresholds. ``scripts/eval_dwg.py`` runs the full matrix,
the full analysis of every twin and AutoCAD's own DWG files of every version.
"""
from __future__ import annotations

import io
import json
import os
import stat
import sys
import time
from collections import Counter
from pathlib import Path

import pytest

import dwg_helpers as H
from app import sandbox
from app.pipeline import dwg_convert, dxf_extract
from fixtures.cad import plumbing_dxf

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning", "ignore::DeprecationWarning")

needs_converter = pytest.mark.skipif(not H.converter_available(),
                                     reason="estimator-dwg2dxf is not built (tools/dwg2dxf/build.sh)")


def _script(path: Path, body: str) -> Path:
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


# ====================================================================== sandbox.run_program

def test_run_program_returns_the_exit_status_and_stderr(tmp_path):
    exe = _script(tmp_path / "prog", "import sys\nsys.stderr.write('x' * 9000 + 'END')\nsys.exit(3)\n")
    res = sandbox.run_program([str(exe)], timeout=20)
    assert res.returncode == 3
    assert res.stderr.endswith("END") and len(res.stderr) <= sandbox.STDERR_TAIL


def test_run_program_stops_a_hang_at_the_timeout(tmp_path):
    exe = _script(tmp_path / "hang", "import time\nwhile True:\n    time.sleep(0.05)\n")
    t0 = time.monotonic()
    with pytest.raises(sandbox.ChildTimedOut) as e:
        sandbox.run_program([str(exe)], timeout=1)
    assert time.monotonic() - t0 < 10
    assert "took longer than 1 second" in str(e.value)


def test_run_program_stops_a_runaway_allocation(tmp_path):
    exe = _script(tmp_path / "hog", "import time\nchunks = []\nwhile True:\n"
                                    "    chunks.append(b'\\x01' * (32 * 1024 * 1024))\n    time.sleep(0.01)\n")
    with pytest.raises(sandbox.ChildOutOfMemory):
        sandbox.run_program([str(exe)], timeout=60, limits=sandbox.Limits(memory_mb=200))


def test_run_program_kills_the_program_when_the_job_is_stopped(tmp_path):
    exe = _script(tmp_path / "hang", "import time\nwhile True:\n    time.sleep(0.05)\n")
    token = sandbox.StopToken()
    token.cancel("Stopped by the estimator.")
    with sandbox.stop_scope(token), pytest.raises(sandbox.JobCancelled):
        sandbox.run_program([str(exe)], timeout=60)


def test_run_program_applies_the_file_size_limit(tmp_path):
    out = tmp_path / "big"
    exe = _script(tmp_path / "writer", f"open({str(out)!r}, 'wb').write(b'0' * (3 * 1024 * 1024))\n")
    try:
        res = sandbox.run_program([str(exe)], timeout=20, limits=sandbox.Limits(file_mb=1))
        assert res.returncode != 0 and "File too large" in res.stderr  # Python ignores SIGXFSZ: EFBIG
    except sandbox.ChildCrashed:  # killed by SIGXFSZ
        pass
    assert out.stat().st_size <= 1024 * 1024


# ====================================================================== converter search and fallback

@pytest.fixture
def no_installed_converters(monkeypatch, tmp_path):
    """Only the converters a test puts on PATH / in DWG_CONVERTER."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin")
    monkeypatch.delenv("DWG_CONVERTER", raising=False)
    monkeypatch.setattr(dwg_convert, "_repo_build", lambda: [])
    monkeypatch.setattr(dwg_convert, "ESTIMATOR_PATHS", ())
    monkeypatch.setattr(dwg_convert, "_executable",
                        lambda c: (str(Path(c)) if os.path.isabs(c) and os.access(c, os.X_OK) and Path(c).is_file()
                                   else (str(bin_dir / c) if (bin_dir / c).is_file() else None)))
    return bin_dir


def test_search_order_and_kinds(no_installed_converters, monkeypatch):
    bin_dir = no_installed_converters
    assert dwg_convert.available() == [] and dxf_extract.dwg_converter() is None
    oda = _script(bin_dir / "ODAFileConverter", "")
    lib = _script(bin_dir / "dwg2dxf", "")
    ours = _script(bin_dir / "estimator-dwg2dxf", "")
    assert [c.kind for c in dwg_convert.available()] == ["estimator", "oda", "libredwg"]
    monkeypatch.setenv("DWG_CONVERTER", str(oda))  # the administrator's choice comes first
    assert dxf_extract.dwg_converter() == ("oda", str(oda))
    assert [c.exe for c in dwg_convert.available()] == [str(oda), str(ours), str(lib)]


def test_a_failing_converter_falls_back_to_the_next(no_installed_converters, tmp_path, monkeypatch):
    bin_dir = no_installed_converters
    _script(bin_dir / "estimator-dwg2dxf", "import sys\nsys.stderr.write('cannot read the DWG')\nsys.exit(3)\n")
    # LibreDWG's command line: dwg2dxf -y -o OUT IN
    _script(bin_dir / "dwg2dxf", "import sys, shutil\nopen(sys.argv[3], 'w').write('  0\\nEOF\\n')\n")
    dwg = tmp_path / "a.dwg"
    dwg.write_bytes(b"AC1032" + b"\0" * 100)
    dwg_convert.convert(dwg, tmp_path / "a.dxf")
    assert (tmp_path / "a.dxf").read_text() == "  0\nEOF\n"


def test_no_converter_or_all_failing_gives_the_estimator_a_sentence(no_installed_converters, tmp_path):
    dwg = tmp_path / "a.dwg"
    dwg.write_bytes(b"AC1032" + b"\0" * 100)
    with pytest.raises(ValueError) as e:
        dwg_convert.convert(dwg, tmp_path / "a.dxf")
    assert str(e.value) == dxf_extract.NO_DWG_CONVERTER
    _script(no_installed_converters / "estimator-dwg2dxf", "import sys\nsys.exit(3)\n")
    with pytest.raises(ValueError) as e:
        dwg_convert.convert(dwg, tmp_path / "a.dxf")
    assert str(e.value) == dxf_extract.DWG_CONVERT_FAILED


def test_a_converter_that_hangs_is_stopped_with_a_reason(no_installed_converters, tmp_path):
    _script(no_installed_converters / "estimator-dwg2dxf", "import time\nwhile True:\n    time.sleep(0.05)\n")
    dwg = tmp_path / "a.dwg"
    dwg.write_bytes(b"AC1032" + b"\0" * 100)
    with pytest.raises(ValueError) as e:
        dwg_convert.convert(dwg, tmp_path / "a.dxf", timeout=1)
    assert str(e.value).startswith("The DWG file could not be converted: it took longer than 1 second.")


def test_the_dotnet_out_of_memory_exit_is_reported_as_memory(no_installed_converters, tmp_path):
    _script(no_installed_converters / "estimator-dwg2dxf", "import sys\nsys.stderr.write('out of memory')\nsys.exit(5)\n")
    dwg = tmp_path / "a.dwg"
    dwg.write_bytes(b"AC1032" + b"\0" * 100)
    with pytest.raises(ValueError, match="it needed more than .* MB of memory"):
        dwg_convert.convert(dwg, tmp_path / "a.dxf")


def test_the_converter_gets_no_server_secrets_and_a_heap_limit(no_installed_converters, tmp_path, monkeypatch):
    seen = tmp_path / "env.json"
    _script(no_installed_converters / "estimator-dwg2dxf",
            f"import json, os, sys\njson.dump(dict(os.environ), open({str(seen)!r}, 'w'))\nsys.exit(3)\n")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-a-real-key")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@db/estimator")
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    dwg = tmp_path / "a.dwg"
    dwg.write_bytes(b"AC1032" + b"\0" * 100)
    with pytest.raises(ValueError):
        dwg_convert.convert(dwg, tmp_path / "a.dxf")
    env = json.loads(seen.read_text())
    assert "ANTHROPIC_API_KEY" not in env and "DATABASE_URL" not in env
    assert env["LC_ALL"] == "C.UTF-8" and "PATH" in env
    from app.config import get_settings

    assert int(env["DOTNET_GCHeapHardLimit"], 16) == get_settings().reader_memory_mb * 3 // 4 * 2**20


@pytest.fixture
def no_memory_limit(monkeypatch):
    """READER_MEMORY_MB=0 (no limit) for one test."""
    from app.config import reset_settings

    monkeypatch.setenv("READER_MEMORY_MB", "0")
    reset_settings()
    yield
    monkeypatch.delenv("READER_MEMORY_MB")
    reset_settings()


def test_no_memory_limit_means_no_heap_limit(no_installed_converters, no_memory_limit, tmp_path):
    seen = tmp_path / "env.json"
    _script(no_installed_converters / "estimator-dwg2dxf",
            f"import json, os, sys\njson.dump(dict(os.environ), open({str(seen)!r}, 'w'))\nsys.exit(3)\n")
    dwg = tmp_path / "a.dwg"
    dwg.write_bytes(b"AC1032" + b"\0" * 100)
    with pytest.raises(ValueError):
        dwg_convert.convert(dwg, tmp_path / "a.dxf")
    env = json.loads(seen.read_text())
    assert "DOTNET_GCHeapHardLimit" not in env
    assert env["DOTNET_gcServer"] == "0" and env["DOTNET_SYSTEM_GLOBALIZATION_INVARIANT"] == "1"


def test_out_of_memory_without_a_memory_limit_names_no_limit(no_installed_converters, no_memory_limit, tmp_path):
    _script(no_installed_converters / "estimator-dwg2dxf", "import sys\nsys.stderr.write('out of memory')\nsys.exit(5)\n")
    dwg = tmp_path / "a.dwg"
    dwg.write_bytes(b"AC1032" + b"\0" * 100)
    with pytest.raises(ValueError) as e:
        dwg_convert.convert(dwg, tmp_path / "a.dxf")
    assert str(e.value).startswith("The DWG file could not be converted: it needed too much memory.")
    assert " MB" not in str(e.value)


# ====================================================================== R13 and older

@pytest.mark.parametrize("head, old", [
    (b"AC1012", True), (b"AC1009", True), (b"AC1006", True), (b"AC1014", False), (b"AC1015", False),
    (b"AC1032", False), (b"AC10xx", False), (b"%PDF-1", False), (b"", False),
])
def test_too_old(head, old):
    assert dwg_convert.too_old(head) is old


def test_r13_and_older_are_refused_with_their_own_sentence(no_installed_converters, tmp_path):
    ran = tmp_path / "ran"
    _script(no_installed_converters / "estimator-dwg2dxf", f"open({str(ran)!r}, 'w').write('x')\n")
    dwg = tmp_path / "old.dwg"
    dwg.write_bytes(b"AC1012" + b"\0" * 100)
    assert not dwg_convert.readable(dwg.read_bytes()[:6])
    with pytest.raises(ValueError) as e:
        dwg_convert.convert(dwg, tmp_path / "old.dxf")
    assert str(e.value) == dxf_extract.OLD_DWG and "R13 or older" in str(e.value)
    assert not ran.exists()  # Estimator's converter is not even started on it
    assert dwg_convert.readable(b"AC1014")


def test_r13_goes_to_an_installed_oda_converter(no_installed_converters, tmp_path):
    bin_dir = no_installed_converters
    _script(bin_dir / "estimator-dwg2dxf", "import sys\nsys.exit(3)\n")
    # ODA's command line: ODAFileConverter IN_DIR OUT_DIR ACAD2018 DXF 0 1 *.DWG
    _script(bin_dir / "ODAFileConverter",
            "import os, sys\nopen(os.path.join(sys.argv[2], 'drawing.dxf'), 'w').write('  0\\nEOF\\n')\n")
    dwg = tmp_path / "old.dwg"
    dwg.write_bytes(b"AC1012" + b"\0" * 100)
    assert dwg_convert.readable(dwg.read_bytes()[:6])
    dwg_convert.convert(dwg, tmp_path / "old.dxf")
    assert (tmp_path / "old.dxf").read_text() == "  0\nEOF\n"


@needs_converter
def test_the_converter_itself_refuses_r13(tmp_path):
    exe = next(c.exe for c in dwg_convert.available() if c.kind == "estimator")
    dwg = tmp_path / "old.dwg"
    dwg.write_bytes(b"AC1012" + os.urandom(2000))
    result = sandbox.run_program([exe, str(dwg), str(tmp_path / "old.dxf")], timeout=60)
    assert result.returncode == 3
    assert "DWG R13 and older are not supported" in result.stderr
    assert not (tmp_path / "old.dxf").exists()


def test_runtime_id_names_this_machine():
    rid = dwg_convert.runtime_id()
    assert rid is None or rid.split("-")[0] in ("osx", "linux") and rid.split("-")[1] in ("arm64", "x64")


# ====================================================================== the real converter

@pytest.fixture(scope="module")
def twins_dir(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("dwg")
    for v in plumbing_dxf.VARIANTS:
        plumbing_dxf.write(v, out)
    return out


@needs_converter
def test_self_check():
    assert dwg_convert.self_check().endswith("ok (DXF -> DWG 2018 -> DXF, 10 lines, 1 text)")


@needs_converter
@pytest.mark.parametrize("version", H.VERSIONS)
def test_layout_twin_reads_like_its_dxf(twins_dir, version):
    dxf = twins_dir / "cad_layout.dxf"
    dwg, back = H.round_trip(dxf, version, twins_dir)
    assert dwg.read_bytes()[:6] == version.encode()
    assert H.differences(H.summarize(back), H.summarize(dxf)) == []


@needs_converter
@pytest.mark.parametrize("variant", ["model_only", "junk"])
def test_other_twins_read_like_their_dxf(twins_dir, variant):
    dxf = twins_dir / f"cad_{variant}.dxf"
    _, back = H.round_trip(dxf, "AC1018", twins_dir)
    assert H.differences(H.summarize(back), H.summarize(dxf)) == []


@needs_converter
def test_a_damaged_dwg_is_refused_with_a_sentence(tmp_path):
    bad = tmp_path / "bad.dwg"
    bad.write_bytes(b"AC1032" + os.urandom(20000))
    with pytest.raises(ValueError) as e:
        dwg_convert.convert(bad, tmp_path / "bad.dxf", timeout=60)
    assert str(e.value) == dxf_extract.DWG_CONVERT_FAILED
    assert not (tmp_path / "bad.dxf").exists()


@needs_converter
def test_a_truncated_dwg_is_refused(twins_dir, tmp_path):
    dwg = H.make_twin(twins_dir / "cad_layout.dxf", "AC1032", tmp_path)
    cut = tmp_path / "cut.dwg"
    cut.write_bytes(dwg.read_bytes()[: dwg.stat().st_size // 3])
    with pytest.raises(ValueError):
        dwg_convert.convert(cut, tmp_path / "cut.dxf", timeout=60)


# ====================================================================== upload end to end

@pytest.fixture(scope="module")
def client(tmp_path_factory):
    from fastapi.testclient import TestClient

    from app import jobs
    from app.main import create_app

    data = tmp_path_factory.mktemp("dwg-data")
    env = {"DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(data / "no-dist"), "AUTH_REQUIRED": "0"}
    with pytest.MonkeyPatch.context() as mp:
        for k, v in env.items():
            mp.setenv(k, v)
        with TestClient(create_app()) as c:
            yield c
        jobs.wait_all(30)
        jobs.shutdown(wait=True)


@needs_converter
def test_dwg_upload_end_to_end_meets_the_dxf_thresholds(client, twins_dir, tmp_path):
    from e2e_helpers import score_sheet, wait_job

    dwg = H.make_twin(twins_dir / "cad_layout.dxf", "AC1024", tmp_path)
    pid = client.post("/api/projects", json={"name": "DWG twin"}).json()["id"]
    r = client.post(f"/api/projects/{pid}/documents",
                    files={"file": ("Level 1 plumbing.dwg", io.BytesIO(dwg.read_bytes()), "application/octet-stream")})
    assert r.status_code == 201, r.text
    assert r.json()["document"]["source_format"] == "dwg"
    job = wait_job(client, r.json()["job"]["id"], 300)
    assert job["status"] == "done", job
    (sheet,) = client.get(f"/api/projects/{pid}/sheets").json()
    assert sheet["sheet_number"] == "P1.01" and sheet["scale"]["pts_per_ft"] == 18.0
    detail = client.get(f"/api/sheets/{sheet['id']}").json()
    truth = json.loads((twins_dir / "cad_layout.truth.json").read_text())
    m = score_sheet(truth["pages"][0], sheet, detail)
    assert abs(m["lf_err"]) <= 0.03 and m["recall"] >= 0.97 and m["sys_acc"] >= 0.95 and m["size_acc"] >= 0.90, m
    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    for system, lf in truth["lf_by_system"].items():
        assert takeoff["summary"]["by_system_ft"][system] == pytest.approx(lf, rel=0.03), system
    fixtures = Counter()
    for line in takeoff["lines"]:
        if line["category"] == "fixture":
            fixtures[line["item_type"]] += int(round(line["quantity"]))
    assert dict(fixtures) == truth["fixtures_by_type"]
    docs = client.get(f"/api/projects/{pid}/documents").json()
    assert docs[0]["page_count"] == 1 and docs[0]["status"] == "ready"
    f = client.get(f"/api/documents/{docs[0]['id']}/file")
    assert f.status_code == 200 and f.content.startswith(b"%PDF-")
