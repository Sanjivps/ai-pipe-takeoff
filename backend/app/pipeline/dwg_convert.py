"""DWG -> DXF conversion for the CAD intake (:mod:`app.pipeline.dxf_extract` reads the DXF).

Converters, in the order they are looked for (``DWG_CONVERTER``, a path or command name,
is tried first and can pick any of them):

* ``estimator-dwg2dxf`` -- Estimator's own converter (``tools/dwg2dxf``: a small .NET
  program on ACadSharp, MIT). Built into the Docker image, so DWG uploads work out of the
  box. Reads DWG R14 to 2018 (AC1014-AC1032); 2018 is still the current DWG format. R13
  and older (AC1012 and before) are refused with a sentence (:data:`OLD_DWG`), at upload
  when no other converter is installed.
* ODA File Converter -- the Open Design Alliance's free (proprietary) converter, if an
  administrator prefers it and installs it.
* LibreDWG's ``dwg2dxf`` -- GPL, never shipped; used only if an administrator installs it.

When several are installed and one fails on a file, the next one is tried.

Every conversion runs as a separate program under :func:`app.sandbox.run_program`: a time
limit, the readers' memory budget (resident memory watched, address space capped on
Linux; when ``READER_MEMORY_MB`` is set, the .NET converter also gets a matching GC heap
limit, so it stops with "out of memory" instead of growing), no core dumps, a file-size cap,
and the job's Stop button.

``python -m app.pipeline.dwg_convert --self-check`` converts a small drawing both ways
(the Docker build runs it, so an image whose converter does not work is never built).
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app import sandbox

log = logging.getLogger(__name__)

#: Seconds allowed for one conversion.
CONVERT_TIMEOUT_S = 300
#: Executable name of Estimator's converter (tools/dwg2dxf).
ESTIMATOR_EXE = "estimator-dwg2dxf"
#: Where the Docker image installs it.
ESTIMATOR_PATHS = ("/usr/local/bin/estimator-dwg2dxf",)
#: Exit status of estimator-dwg2dxf when it ran out of (GC heap) memory.
EXIT_OUT_OF_MEMORY = 5
#: DWG versions estimator-dwg2dxf writes faithfully (test fixtures only; reading covers AC1014-AC1032).
#: ACadSharp also writes AC1014 (R14), but the sheet does not survive the trip back.
WRITABLE_VERSIONS = ("AC1015", "AC1018", "AC1024", "AC1027", "AC1032")
#: Oldest DWG version estimator-dwg2dxf reads (AC1014 = R14). ACadSharp has R13 code, but it is
#: untested, so R13 and older are refused here and in the converter itself.
OLDEST_READABLE = 1014

NO_DWG_CONVERTER = ("DWG files can’t be read here yet. Save the drawing as PDF or DXF from AutoCAD or Revit and "
                    "upload that. An administrator can turn on DWG uploads by installing Estimator’s DWG converter "
                    "(Admin guide, DWG files).")
DWG_CONVERT_FAILED = ("The DWG file could not be converted. Save it as DXF or PDF from AutoCAD/Revit "
                      "and upload that instead.")
OLD_DWG = ("This DWG was saved by AutoCAD R13 or older, which can’t be read here. Open it in AutoCAD and save it "
           "as DWG 2000 or later, DXF or PDF, then upload that.")


@dataclass(frozen=True)
class Converter:
    kind: str  # "estimator" | "oda" | "libredwg"
    exe: str

    def as_tuple(self) -> tuple[str, str]:
        return (self.kind, self.exe)


def too_old(head: bytes) -> bool:
    """True for a DWG (its first bytes, ``AC10nn``) older than R14 (AC1014)."""
    return head[:4] == b"AC10" and head[4:6].isdigit() and int(head[2:6]) < OLDEST_READABLE


def readable(head: bytes) -> bool:
    """Whether an installed converter can be expected to read the DWG starting with ``head``:
    False for R13 and older when Estimator's converter is the only one (ODA reads them)."""
    return not too_old(head) or any(c.kind != "estimator" for c in available())


def _head(path: Path) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(6)
    except OSError:
        return b""


def kind_of(exe: str) -> str:
    """Which converter an executable is, from its file name."""
    name = Path(exe).name.lower()
    if name.startswith(ESTIMATOR_EXE):
        return "estimator"
    if "oda" in name:
        return "oda"
    return "libredwg"


def runtime_id() -> Optional[str]:
    """.NET runtime id of this machine (``osx-arm64``, ``linux-x64`` ...), or None."""
    import platform
    import sys

    system = {"darwin": "osx", "linux": "linux"}.get(sys.platform)
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}.get(platform.machine().lower())
    return f"{system}-{arch}" if system and arch else None


def _repo_build() -> list[str]:
    """``tools/dwg2dxf/out/<rid>/estimator-dwg2dxf`` of a source checkout (tools/dwg2dxf/build.sh)."""
    rid = runtime_id()
    exe = Path(__file__).resolve().parents[3] / "tools" / "dwg2dxf" / "out" / str(rid) / ESTIMATOR_EXE
    return [str(exe)] if rid else []


def _executable(candidate: str) -> Optional[str]:
    found = shutil.which(candidate)
    if found:
        return found
    if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
        return candidate
    return None


def available() -> list[Converter]:
    """Every converter installed on this server, in the order they are tried."""
    configured = os.environ.get("DWG_CONVERTER", "").strip()
    candidates: list[str] = [configured] if configured else []
    candidates += [ESTIMATOR_EXE, *ESTIMATOR_PATHS, *_repo_build(),
                   "ODAFileConverter", "/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter",
                   "/usr/bin/ODAFileConverter", "/usr/local/bin/ODAFileConverter", "dwg2dxf"]
    found: list[Converter] = []
    seen: set[str] = set()
    for c in candidates:
        exe = _executable(c)
        if exe is None:
            if c == configured:
                log.warning("DWG_CONVERTER=%r is not an executable; looking for another converter", c)
            continue
        real = os.path.realpath(exe)
        if real in seen:
            continue
        seen.add(real)
        found.append(Converter(kind_of(exe), exe))
    return found


def find() -> Optional[Converter]:
    """The converter tried first, or None when DWG cannot be read here."""
    conv = available()
    return conv[0] if conv else None


def _limits() -> tuple[sandbox.Limits, int]:
    from app.config import get_settings

    settings = get_settings()
    memory_mb = int(settings.reader_memory_mb)
    return sandbox.Limits(memory_mb=memory_mb, address_space_mb=int(settings.READER_ADDRESS_SPACE_MB)), memory_mb


#: Environment a converter gets: the server's secrets (API key, database URL ...) stay out
#: of a program that parses untrusted files. Display and library variables pass, for an ODA
#: install that needs them (xvfb, Qt).
_ENV_PASS = ("PATH", "HOME", "LANG", "TMPDIR", "TZ", "DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "LD_LIBRARY_PATH",
             "DYLD_LIBRARY_PATH")
_ENV_PASS_PREFIXES = ("LC_", "QT_")


def _env(conv: Converter, memory_mb: int) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in _ENV_PASS or k.startswith(_ENV_PASS_PREFIXES)}
    if conv.kind == "estimator":
        # .NET: stop at 3/4 of the budget with an OutOfMemoryException (exit 5) instead of
        # being killed from outside; workstation GC, no ICU, no telemetry or first-run files.
        # READER_MEMORY_MB=0 means no limit: no GC limit either.
        if memory_mb > 0:
            env["DOTNET_GCHeapHardLimit"] = format(max(256, memory_mb * 3 // 4) * 2**20, "x")
        env["DOTNET_gcServer"] = "0"
        env["DOTNET_SYSTEM_GLOBALIZATION_INVARIANT"] = "1"
        env["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1"
        env["DOTNET_NOLOGO"] = "1"
    return env


def _command(conv: Converter, src: Path, out_dir: Path) -> list[str]:
    if conv.kind == "oda":
        return [conv.exe, str(src.parent), str(out_dir), "ACAD2018", "DXF", "0", "1", "*.DWG"]
    if conv.kind == "estimator":
        return [conv.exe, str(src), str(out_dir / "drawing.dxf")]
    return [conv.exe, "-y", "-o", str(out_dir / "drawing.dxf"), str(src)]


def _convert_with(conv: Converter, dwg: Path, dest: Path, timeout: float) -> None:
    if conv.kind == "estimator" and too_old(_head(dwg)):
        raise ValueError("estimator-dwg2dxf: DWG R13 and older are not supported")
    limits, memory_mb = _limits()
    with tempfile.TemporaryDirectory(prefix="dwg-") as tmp:
        tin, tout = Path(tmp) / "in", Path(tmp) / "out"
        tin.mkdir()
        tout.mkdir()
        src = tin / "drawing.dwg"
        shutil.copyfile(dwg, src)
        result = sandbox.run_program(_command(conv, src, tout), timeout=timeout, limits=limits,
                                     env=_env(conv, memory_mb), cwd=tmp, name=f"DWG converter ({conv.kind})")
        if conv.kind == "estimator" and result.returncode == EXIT_OUT_OF_MEMORY:
            # With no limit set (READER_MEMORY_MB=0) the machine ran out: no number to name.
            raise sandbox.out_of_memory(max(256, memory_mb * 3 // 4) if memory_mb > 0 else 0,
                                        f"estimator-dwg2dxf: {result.stderr.strip()[-300:]}")
        produced = [p for p in tout.iterdir() if p.suffix.lower() == ".dxf" and p.stat().st_size > 0]
        if result.returncode != 0 or not produced:
            raise ValueError(f"{conv.kind} converter: exit status {result.returncode}: {result.stderr.strip()[-500:]}")
        shutil.move(str(produced[0]), str(dest))


def convert(dwg: Path | str, dest: Path | str, *, timeout: float = CONVERT_TIMEOUT_S) -> Path:
    """Convert ``dwg`` to the DXF ``dest`` (``ValueError`` with a message for the estimator).

    Tries each installed converter in turn; a timeout, the memory limit or a stopped job
    ends the attempt at once (the next converter would hit the same wall).
    """
    dwg, dest = Path(dwg), Path(dest)
    converters = available()
    if not converters:
        raise ValueError(NO_DWG_CONVERTER)
    last: Optional[BaseException] = None
    for conv in converters:
        try:
            _convert_with(conv, dwg, dest, timeout)
            return dest
        except (sandbox.ChildTimedOut, sandbox.ChildOutOfMemory) as exc:
            log.warning("DWG conversion with %s stopped: %s (%s)", conv.exe, exc.reason, exc.detail)
            raise ValueError(f"The DWG file could not be converted: {exc.reason}. Save it as DXF or PDF from "
                             "AutoCAD/Revit and upload that instead.") from exc
        except (ValueError, OSError, sandbox.SandboxError) as exc:
            log.warning("DWG conversion with %s failed: %s", conv.exe, getattr(exc, "detail", "") or exc)
            last = exc
    raise ValueError(OLD_DWG if too_old(_head(dwg)) else DWG_CONVERT_FAILED) from last


def to_dwg(dxf: Path | str, dest: Path | str, version: str = "AC1032", *, timeout: float = CONVERT_TIMEOUT_S) -> Path:
    """Write the DXF ``dxf`` as a DWG of ``version`` with estimator-dwg2dxf (test fixtures, self-check)."""
    conv = next((c for c in available() if c.kind == "estimator"), None)
    if conv is None:
        raise RuntimeError("estimator-dwg2dxf is not installed (tools/dwg2dxf/build.sh)")
    limits, memory_mb = _limits()
    result = sandbox.run_program([conv.exe, "--to-dwg", version, str(dxf), str(dest)], timeout=timeout,
                                 limits=limits, env=_env(conv, memory_mb), name="DWG writer")
    if result.returncode != 0:
        raise RuntimeError(f"estimator-dwg2dxf --to-dwg {version} failed ({result.returncode}): {result.stderr.strip()}")
    return Path(dest)


def self_check() -> str:
    """Convert a small drawing DXF -> DWG -> DXF with estimator-dwg2dxf; raise if anything is lost."""
    import ezdxf

    doc = ezdxf.new("R2018", units=2)
    msp = doc.modelspace()
    doc.layers.add("P-DOMW-CPIP", color=5)
    for i in range(10):
        msp.add_line((i * 10.0, 0.0), (i * 10.0, 50.0), dxfattribs={"layer": "P-DOMW-CPIP"})
    msp.add_text('3/4"CW', dxfattribs={"height": 0.3, "layer": "P-DOMW-CPIP", "insert": (5.0, 25.0)})
    with tempfile.TemporaryDirectory(prefix="dwg-check-") as tmp:
        src, dwg, back = Path(tmp) / "a.dxf", Path(tmp) / "a.dwg", Path(tmp) / "b.dxf"
        doc.saveas(src)
        to_dwg(src, dwg, "AC1032", timeout=120)
        if not dwg.read_bytes().startswith(b"AC1032"):
            raise RuntimeError("the converter did not write a DWG")
        conv = next(c for c in available() if c.kind == "estimator")
        _convert_with(conv, dwg, back, 120)
        out = ezdxf.readfile(back)
        lines = [e for e in out.modelspace().query("LINE") if e.dxf.layer == "P-DOMW-CPIP"]
        texts = [e.dxf.text for e in out.modelspace().query("TEXT")]
        if len(lines) != 10 or texts != ['3/4"CW'] or out.header.get("$INSUNITS") != 2:
            raise RuntimeError(f"round trip lost content: {len(lines)} lines, texts {texts}")
        return f"{conv.exe}: ok (DXF -> DWG 2018 -> DXF, {len(lines)} lines, 1 text)"


if __name__ == "__main__":  # pragma: no cover - the Docker build's check
    import sys

    if sys.argv[1:] != ["--self-check"]:
        raise SystemExit("usage: python -m app.pipeline.dwg_convert --self-check")
    print(self_check())
