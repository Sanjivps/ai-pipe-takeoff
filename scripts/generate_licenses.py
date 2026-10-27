#!/usr/bin/env python3
"""Generate THIRD_PARTY_LICENSES.md: every runtime dependency with its licence and URL.

    python3 scripts/generate_licenses.py                         # rewrite THIRD_PARTY_LICENSES.md
    python3 scripts/generate_licenses.py --check                 # policy check only (CI)
    python3 scripts/generate_licenses.py --image estimator:ci-local         # + the Docker image's
    python3 scripts/generate_licenses.py --check-image estimator:ci-local   #   Debian packages

``--check`` exits 1 on a strong-copyleft or unrecognised licence, on a weak-copyleft
component nobody has reviewed (``WEAK_COPYLEFT_REVIEWED``) and on a dependency missing from
THIRD_PARTY_LICENSES.md (re-run this script to list it).

Python: the runtime requirements the Docker image installs
(``backend/requirements-postgres.txt`` + ``backend/requirements-monitoring.txt``, which
include ``requirements.txt``) are installed into a throw-away virtualenv together with
``pip-licenses`` (a dev tool: it never reaches the product), and every installed
distribution except the tool itself and pip is listed.

Training only: ``backend/requirements-train.txt`` (PyTorch, ONNX, onnxscript for the symbol
detector, docs/DETECTOR.md) is resolved with ``pip install --dry-run --report`` in the same
throw-away virtualenv (package metadata only, nothing large is downloaded) and listed in a
section of its own: those packages run on a training machine and are never shipped, so the
policy check does not apply to them (``--no-train`` leaves the section out).

npm: the production dependency tree of the web app (``npm ls --omit=dev --all``; run
``npm ci`` in ``frontend/`` first), each package's licence and URL read from its own
``package.json``. These are what the built web app bundles.

.NET (the DWG converter, ``tools/dwg2dxf``): every package in its ``packages.lock.json``,
with the licence from the package's own ``.nuspec`` (the local NuGet cache, else nuget.org).
The .NET runtime it carries is in the curated table.

Native libraries bundled inside Python wheels, the OCR models, fonts and the Docker base
image / system packages are listed from a curated table (``CURATED`` below): review it when
a dependency changes.

Docker image (``--image TAG`` / ``--check-image TAG``, needs Docker and the built image): every
Debian package in the image with the licences its ``copyright`` file declares, and the Debian
packages whose shared libraries the product loads (the Python server with every ``app`` module
imported and the OCR self-check run, the libraries the wheels link against, and the DWG
converter). Each of those must be in ``LINKED_DEBIAN`` (reviewed licences); the rest of the
image is separate programs (shell, package manager, ``pg_dump`` ...), not linked into the product.

Policy (the product may ship closed-source): permissive licences pass; weak copyleft
(MPL-2.0 used unmodified, LGPL libraries dynamically linked and replaceable, the GCC runtime
under its exception) is allowed once reviewed and flagged; strong copyleft (GPL, AGPL, SSPL
...) or an unknown licence fails ``--check``.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import venv
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
FRONTEND = REPO / "frontend"
OUT = REPO / "THIRD_PARTY_LICENSES.md"
REQUIREMENTS = [BACKEND / "requirements-postgres.txt", BACKEND / "requirements-monitoring.txt"]
TRAIN_REQUIREMENTS = BACKEND / "requirements-train.txt"
DWG2DXF = REPO / "tools" / "dwg2dxf"
NUGET_LOCK = DWG2DXF / "packages.lock.json"
#: Build-time only NuGet packages (never inside the converter).
NUGET_BUILD_ONLY = {"Microsoft.NET.ILLink.Tasks": "the trimming step of `dotnet publish`"}
PIP_LICENSES = "pip-licenses==5.5.5"
#: The tool and its own dependencies (installed after the snapshot, never listed).
TOOL_PACKAGES = {"pip", "setuptools", "wheel", "pip-licenses", "prettytable", "wcwidth", "tomli"}

PERMISSIVE = {
    "MIT", "MIT-0", "MIT-CMU", "BSD-2-Clause", "BSD-3-Clause", "BSD-4-Clause", "0BSD", "Apache-2.0", "ISC",
    "PSF-2.0", "Python-2.0", "Unlicense", "CC0-1.0", "Zlib", "HPND", "PostgreSQL", "OFL-1.1", "BlueOak-1.0.0",
    "CC-BY-4.0", "Public-Domain", "BSL-1.0", "FTL", "IJG", "Libpng", "libtiff", "Bitstream-Vera", "curl",
    "OpenSSL", "X11", "NCSA", "bzip2-1.0.6", "OLDAP-2.8", "Apache-2.0 WITH LLVM-exception",
}
WEAK_COPYLEFT = {"MPL-2.0", "LGPL-2.1-or-later", "LGPL-2.1-only", "LGPL-3.0-or-later", "LGPL-3.0-only", "EPL-2.0",
                 "GPL-3.0-with-GCC-exception"}
STRONG_COPYLEFT = re.compile(r"\b(A?GPL|SSPL|EUPL|OSL|CPAL|RPL)\b", re.I)

#: Free-text licence names (PyPI classifiers, package.json strings) -> SPDX ids.
_ALIASES = [
    (r"^mit( license)?$|^mit-style|^expat", "MIT"),
    (r"^mit-cmu$|^cmu license", "MIT-CMU"),
    (r"^apache( software)?( license)?[ ,-]*(version )?2(\.0)?$|^apache-2\.0$|^apache software license$|^apache license, version 2\.0$|^apache 2\.0$", "Apache-2.0"),
    (r"^bsd( license)?$|^bsd-3-clause$|^new bsd|^3-clause bsd|^bsd 3-clause|^modified bsd|^revised bsd", "BSD-3-Clause"),
    (r"^bsd-2-clause$|^simplified bsd|^2-clause bsd|^bsd 2-clause", "BSD-2-Clause"),
    (r"^isc( license)?( \(iscl\))?$", "ISC"),
    (r"^python software foundation license$|^psf-2\.0$|^psf license$|^psf$", "PSF-2.0"),
    (r"^mozilla public license,? (version )?2\.0|^mpl-2\.0$|^mpl 2\.0$", "MPL-2.0"),
    (r"^the unlicense \(unlicense\)$|^unlicense$", "Unlicense"),
    (r"^0bsd$|^bsd zero clause", "0BSD"),
    (r"^historical permission notice and disclaimer \(hpnd\)$|^hpnd$", "HPND"),
    (r"^cc0", "CC0-1.0"),
    (r"^blueoak-1\.0\.0$", "BlueOak-1.0.0"),
    (r"^zlib", "Zlib"),
    (r"^cc-by-4\.0$", "CC-BY-4.0"),
]


#: Packages whose metadata has no usable licence expression (checked by hand).
OVERRIDES = {
    # pypdfium2 itself is "BSD-3-Clause OR Apache-2.0"; the PDFium binary and its bundled
    # libraries are listed under "Bundled native libraries" below.
    "pypdfium2": "BSD-3-Clause OR Apache-2.0",
}


def _unwrap(n: str) -> str:
    while n.startswith("(") and n.endswith(")") and n.count("(") == 1:
        n = n[1:-1].strip()
    return n


def spdx(name: str) -> str:
    n = _unwrap(" ".join(str(name or "").split()).strip())
    for pattern, target in _ALIASES:
        if re.search(pattern, n, re.I):
            return target
    return n or "UNKNOWN"


def classify(expr: str) -> str:
    """permissive / weak-copyleft / strong-copyleft / unknown for an SPDX-ish expression.

    ``A OR B`` takes the most favourable choice; ``A AND B`` the least favourable part.
    """
    rank = {"permissive": 0, "weak-copyleft": 1, "unknown": 2, "strong-copyleft": 3}

    def one(token: str) -> str:
        t = spdx(token.strip().strip("()"))  # parentheses only group sub-expressions here
        if t in PERMISSIVE:
            return "permissive"
        if t in WEAK_COPYLEFT or t.startswith("LGPL") or "Lesser General Public" in t or t.startswith("MPL"):
            return "weak-copyleft"
        if "GCC" in t and "exception" in t.lower():
            return "weak-copyleft"
        if STRONG_COPYLEFT.search(t) or "General Public License" in t:
            return "strong-copyleft"
        return "unknown"

    text = expr.replace(";", " OR ")
    best = None
    for alt in re.split(r"\s+OR\s+", text, flags=re.I):
        worst = max((one(p) for p in re.split(r"\s+AND\s+", alt, flags=re.I) if p.strip()), key=rank.get,
                    default="unknown")
        best = worst if best is None or rank[worst] < rank[best] else best
    return best or "unknown"


def normalize_expr(raw: str) -> str:
    parts = [p.strip() for p in re.split(r";|\s+OR\s+", raw or "", flags=re.I) if p.strip()]
    seen: list[str] = []
    for p in parts:
        s = spdx(p)
        if s not in seen:
            seen.append(s)
    if not seen:
        return "UNKNOWN"
    # A classifier list such as "MIT License; Apache Software License" means either applies.
    return " OR ".join(seen)


# ------------------------------------------------------------------------------ Python

def _meta_license(meta: dict) -> str:
    """Licence of a package from its core metadata (as in a ``pip --report``)."""
    expr = str(meta.get("license_expression") or "").strip()
    if expr:
        return normalize_expr(expr)
    text = " ".join(str(meta.get("license") or "").split())
    if text and len(text) <= 60 and classify(normalize_expr(text)) != "unknown":
        return normalize_expr(text)
    classifiers = [c.split("::")[-1].strip() for c in meta.get("classifier") or [] if c.startswith("License ::")]
    classifiers = [c for c in classifiers if c != "OSI Approved"]
    return normalize_expr(";".join(classifiers)) if classifiers else "UNKNOWN"


def training_packages(pip: list[str], runtime: set[str]) -> tuple[list[dict], str]:
    """Training-only packages (``requirements-train.txt`` minus the runtime set) and the
    platform they were resolved for. Resolution only: nothing is installed."""
    with tempfile.TemporaryDirectory(prefix="licenses-train-") as tmp:
        report = Path(tmp) / "report.json"
        # pip reports License-Expression (core metadata 2.4) from 25.1 on.
        subprocess.run([*pip, "install", "-q", "--upgrade", "pip>=25.1"], check=True)
        print(f"resolving {TRAIN_REQUIREMENTS.relative_to(REPO)} (dry run) ...", file=sys.stderr)
        subprocess.run([*pip, "install", "-q", "--dry-run", "--ignore-installed", "--report", str(report),
                        "-r", str(TRAIN_REQUIREMENTS)], check=True)
        data = json.loads(report.read_text(encoding="utf-8"))
    env = data.get("environment") or {}
    platform = f"{env.get('platform_system', '?')} {env.get('platform_machine', '?')}, Python {env.get('python_version', '?')}"
    rows = []
    for item in data.get("install") or []:
        meta = item.get("metadata") or {}
        name = meta.get("name", "?")
        if name.lower() in runtime or name.lower() in TOOL_PACKAGES:
            continue
        url = next((u.split(",", 1)[1].strip() for u in meta.get("project_url") or []
                    if u.lower().startswith(("homepage", "source", "repository"))), None)
        rows.append({"name": name, "version": meta.get("version", "?"), "license": OVERRIDES.get(name) or _meta_license(meta),
                     "url": url or meta.get("home_page") or f"https://pypi.org/project/{name}/"})
    return sorted(rows, key=lambda r: r["name"].lower()), platform


def python_packages(python: str | None, keep_venv: Path | None = None, *, train: bool = False
                    ) -> tuple[list[dict], list[dict], str]:
    with tempfile.TemporaryDirectory(prefix="licenses-venv-") as tmp:
        env_dir = keep_venv or Path(tmp) / "venv"
        if not (env_dir / "pyvenv.cfg").is_file():
            if python:
                subprocess.run([python, "-m", "venv", str(env_dir)], check=True)
            else:
                venv.EnvBuilder(with_pip=True).create(env_dir)
        py = str(env_dir / ("Scripts" if os.name == "nt" else "bin") / "python")
        pip = [py, "-m", "pip", "--disable-pip-version-check"]
        args = [a for r in REQUIREMENTS for a in ("-r", str(r))]
        print(f"installing runtime requirements into {env_dir} ...", file=sys.stderr)
        subprocess.run([*pip, "install", "-q", *args], check=True)
        listed = json.loads(subprocess.run([*pip, "list", "--format=json"], check=True, capture_output=True,
                                           text=True).stdout)
        runtime = sorted({p["name"] for p in listed} - TOOL_PACKAGES, key=str.lower)
        train_rows, platform = (training_packages(pip, {n.lower() for n in runtime}) if train else ([], ""))
        subprocess.run([*pip, "install", "-q", PIP_LICENSES], check=True)
        out = subprocess.run(
            [py, "-m", "piplicenses", "--format=json", "--with-urls", "--from=mixed", "--packages", *runtime],
            check=True, capture_output=True, text=True,
        ).stdout
    rows = []
    for p in json.loads(out):
        lic = OVERRIDES.get(p["Name"]) or normalize_expr(p.get("License", ""))
        rows.append({"name": p["Name"], "version": p["Version"], "license": lic,
                     "url": p.get("URL") if p.get("URL") not in (None, "UNKNOWN") else f"https://pypi.org/project/{p['Name']}/"})
    return sorted(rows, key=lambda r: r["name"].lower()), train_rows, platform


# --------------------------------------------------------------------------------- npm

def _pkg_license(pkg: dict) -> str:
    lic = pkg.get("license")
    if isinstance(lic, dict):
        lic = lic.get("type")
    if not lic and isinstance(pkg.get("licenses"), list):
        lic = " OR ".join(str(x.get("type") if isinstance(x, dict) else x) for x in pkg["licenses"])
    return str(lic or "UNKNOWN").strip("()")


def _pkg_url(pkg: dict) -> str:
    repo = pkg.get("repository")
    url = repo.get("url") if isinstance(repo, dict) else repo
    url = str(url or pkg.get("homepage") or "")
    url = re.sub(r"^git\+", "", url)
    url = re.sub(r"^git://", "https://", url)
    url = re.sub(r"\.git$", "", url)
    url = re.sub(r"^github:", "https://github.com/", url)
    if re.match(r"^[\w.-]+/[\w.-]+$", url):
        url = f"https://github.com/{url}"
    return url or f"https://www.npmjs.com/package/{pkg.get('name')}"


def npm_packages() -> list[dict]:
    if not (FRONTEND / "node_modules").is_dir():
        raise SystemExit("frontend/node_modules is missing: run `npm ci` in frontend/ first")
    res = subprocess.run(["npm", "ls", "--omit=dev", "--all", "--parseable"], cwd=FRONTEND, capture_output=True, text=True)
    if res.returncode not in (0, 1):  # 1 = extraneous/invalid warnings, the list is still printed
        raise SystemExit(res.stderr)
    rows: dict[tuple[str, str], dict] = {}
    for line in res.stdout.splitlines():
        path = Path(line.strip())
        if not line.strip() or path.resolve() == FRONTEND.resolve():
            continue
        pj = path / "package.json"
        if not pj.is_file():
            continue
        pkg = json.loads(pj.read_text(encoding="utf-8"))
        key = (pkg.get("name", path.name), pkg.get("version", "?"))
        rows[key] = {"name": key[0], "version": key[1], "license": normalize_expr(_pkg_license(pkg).replace(" OR ", ";")),
                     "url": _pkg_url(pkg)}
    return sorted(rows.values(), key=lambda r: r["name"].lower())


# ------------------------------------------------------------------------------- .NET

def _nuspec_license(pkg_id: str, version: str) -> tuple[str, str]:
    """(licence expression, project URL) from the package's .nuspec: local cache, else nuget.org."""
    import urllib.request
    import xml.etree.ElementTree as ET

    lid, lver = pkg_id.lower(), version.lower()
    cache = Path(os.environ.get("NUGET_PACKAGES", Path.home() / ".nuget" / "packages")) / lid / lver / f"{lid}.nuspec"
    if cache.is_file():
        raw = cache.read_bytes()
    else:
        url = f"https://api.nuget.org/v3-flatcontainer/{lid}/{lver}/{lid}.nuspec"
        with urllib.request.urlopen(url, timeout=60) as r:  # noqa: S310 - fixed https URL
            raw = r.read()
    root = ET.fromstring(raw)
    meta = next((el for el in root if el.tag.endswith("metadata")), root)
    fields = {el.tag.split("}")[-1]: el for el in meta}
    lic = fields.get("license")
    expr = (lic.text or "").strip() if lic is not None and lic.get("type") == "expression" else ""
    if not expr and fields.get("licenseUrl") is not None:
        expr = {"https://licenses.nuget.org/MIT": "MIT", "https://github.com/dotnet/corefx/blob/master/LICENSE.TXT": "MIT",
                "https://dotnet.microsoft.com/en-us/dotnet_library_license.htm": "MS-NET-LIBRARY"}.get(
            (fields["licenseUrl"].text or "").strip(), "UNKNOWN")
    url = (fields["projectUrl"].text or "").strip() if fields.get("projectUrl") is not None else ""
    return normalize_expr(expr or "UNKNOWN"), url or f"https://www.nuget.org/packages/{pkg_id}/{version}"


def nuget_packages() -> list[dict]:
    """Every package in the DWG converter's lock file (all target runtimes)."""
    if not NUGET_LOCK.is_file():
        return []
    lock = json.loads(NUGET_LOCK.read_text(encoding="utf-8"))
    seen: dict[tuple[str, str], dict] = {}
    for deps in (lock.get("dependencies") or {}).values():
        for name, info in deps.items():
            version = info.get("resolved", "?")
            if (name, version) in seen:
                continue
            lic, url = _nuspec_license(name, version)
            seen[(name, version)] = {"name": name, "version": version, "license": lic, "url": url,
                                     "build_only": name in NUGET_BUILD_ONLY}
    return sorted(seen.values(), key=lambda r: r["name"].lower())


# ------------------------------------------------------------------------ Docker image

#: Debian packages whose shared libraries the product loads, with their reviewed licence. A
#: library from any other package showing up in the product fails ``--check-image``.
LINKED_DEBIAN: dict[str, str] = {
    "libc6": "LGPL-2.1-or-later",
    "libgcc-s1": "GPL-3.0-with-GCC-exception",
    "libstdc++6": "GPL-3.0-with-GCC-exception",
    "libssl3t64": "Apache-2.0",
    "libffi8": "MIT",
    "libbz2-1.0": "bzip2-1.0.6",
    "liblzma5": "0BSD",
    "libuuid1": "BSD-3-Clause",
    "zlib1g": "Zlib",
    "libzstd1": "BSD-3-Clause",
    "libsqlite3-0": "Public-Domain",
    "libexpat1": "MIT",
    "libmpdec4": "BSD-2-Clause",
    "libncursesw6": "X11",
    "libtinfo6": "X11",
}
#: Standard-library modules backed by GPL libraries (GNU readline, GNU dbm): present in the
#: Python image, never imported by the product (the probe checks it after importing everything).
NEVER_IMPORTED = ("readline", "_gdbm", "dbm.gnu")

#: Runs inside the image (``python -``, as its user, from /app/backend): imports every ``app``
#: module, starts the app on a scratch database, runs the OCR and DWG self-checks, then reports
#: the shared libraries loaded, those the wheels and the DWG converter link against, the Debian
#: package of each, and every Debian package with the licences its copyright file declares.
_PROBE = r"""
import contextlib, glob, importlib, io, json, os, pkgutil, re, subprocess, sys, tempfile
tmp = tempfile.mkdtemp(prefix="probe-")
os.environ.update(LLM_DISABLED="1", ANTHROPIC_API_KEY="", DATA_DIR=tmp, DATABASE_URL=f"sqlite:///{tmp}/app.db")
import app
failed = []
for m in pkgutil.walk_packages(app.__path__, "app."):
    if m.name.rsplit(".", 1)[-1] == "__main__":
        continue
    try:
        importlib.import_module(m.name)
    except BaseException as exc:
        failed.append(f"{m.name}: {exc!r}"[:200])
for mod in ("sqlite3", "ssl", "hashlib", "ctypes", "decimal", "zlib", "bz2", "lzma", "xml.parsers.expat", "uuid",
            "zoneinfo", "csv", "json", "pickle", "multiprocessing", "concurrent.futures", "asyncio"):
    importlib.import_module(mod)
with contextlib.redirect_stdout(io.StringIO()):
    from fastapi.testclient import TestClient
    from app.main import create_app
    with TestClient(create_app()) as c:
        c.get("/api/health")
    import runpy
    runpy.run_module("app.pipeline.ocr_text", run_name="__main__")
    from app.pipeline import dwg_convert
    dwg_convert.self_check()
loaded = set()
for line in open("/proc/self/maps"):
    m = re.search(r"(/\S+\.so[.\d]*)$", line.strip())
    if m:
        loaded.add(os.path.realpath(m.group(1)))
def ldd(path):
    out = subprocess.run(["ldd", path], capture_output=True, text=True).stdout
    return {os.path.realpath(m.group(1)) for m in re.finditer(r"=> (/\S+)", out)}
wheel_deps = set()
for so in glob.glob("/usr/local/lib/python3.12/site-packages/**/*.so*", recursive=True):
    wheel_deps |= ldd(so)
conv = "/usr/local/bin/estimator-dwg2dxf"
conv_deps = ldd(conv) if os.path.exists(conv) else set()
def owner(path):
    r = subprocess.run(["dpkg", "-S", path], capture_output=True, text=True)
    if r.returncode != 0:  # merged /usr: dpkg knows /lib/... for /usr/lib/...
        alt = re.sub(r"^/usr/lib/", "/lib/", path)
        r = subprocess.run(["dpkg", "-S", alt], capture_output=True, text=True)
    return r.stdout.split(":", 1)[0].strip() if r.returncode == 0 else None
system = lambda p: not p.startswith(("/usr/local/", "/app/", tmp))
linked = {}
for where, paths in (("server", loaded), ("wheels", wheel_deps), ("dwg converter", conv_deps)):
    for p in sorted(paths):
        if system(p):
            linked.setdefault(owner(p) or "?", {}).setdefault(where, []).append(p)
packages = []
fmt = "${Package}\t${Version}\n"
for row in subprocess.run(["dpkg-query", "-W", "-f", fmt], capture_output=True, text=True).stdout.splitlines():
    name, version = row.split("\t")
    base = name.split(":")[0]
    lic = []
    copyright = f"/usr/share/doc/{base}/copyright"
    try:
        text = open(copyright, encoding="utf-8", errors="replace").read()
        if "copyright-format" in text.splitlines()[0] if text else False:
            for m in re.finditer(r"^License:\s*(\S.*)$", text, re.M):
                v = m.group(1).strip()
                if v not in lic:
                    lic.append(v)
    except OSError:
        pass
    packages.append({"name": base, "version": version, "licenses": lic})
print(json.dumps({"failed_imports": failed, "linked": linked, "packages": packages,
                  "never_imported": {m: m in sys.modules for m in %(never)r}}))
"""


def image_audit(image: str) -> dict:
    """Run the probe in ``image`` (needs Docker); see :data:`_PROBE`."""
    code = _PROBE % {"never": NEVER_IMPORTED}
    res = subprocess.run(["docker", "run", "--rm", "-i", "--network", "none", "--entrypoint", "python", image, "-"],
                         input=code, capture_output=True, text=True, timeout=900)
    if res.returncode != 0:
        raise SystemExit(f"image probe failed ({res.returncode}):\n{res.stderr[-3000:]}")
    return json.loads(res.stdout.strip().splitlines()[-1])


def image_problems(audit: dict) -> list[str]:
    bad = [f"importing {f} failed in the image" for f in audit["failed_imports"]]
    for pkg, where in sorted(audit["linked"].items()):
        lic = LINKED_DEBIAN.get(pkg)
        if lic is None:
            libs = ", ".join(sorted({Path(p).name for paths in where.values() for p in paths}))
            bad.append(f"Debian package {pkg} ({libs}) is loaded by the {' / '.join(where)} but its licence has "
                       "not been reviewed (LINKED_DEBIAN)")
        elif classify(lic) not in ("permissive", "weak-copyleft"):
            bad.append(f"Debian package {pkg}: {lic} is linked into the product")
    bad += [f"the product imported {m} (a GPL library)" for m, hit in audit["never_imported"].items() if hit]
    return bad


def render_image(audit: dict, image: str) -> str:
    linked = audit["linked"]
    rows = ["| Package | Version | Licences declared in its copyright file | Linked into the product |",
            "|---|---|---|---|"]
    for p in sorted(audit["packages"], key=lambda r: r["name"]):
        lic = "; ".join(p["licenses"][:8]) + (" ..." if len(p["licenses"]) > 8 else "") if p["licenses"] \
            else "see /usr/share/doc/" + p["name"] + "/copyright"
        use = ""
        if p["name"] in linked:
            use = f"yes ({' / '.join(linked[p['name']])}): {LINKED_DEBIAN.get(p['name'], 'NOT REVIEWED')}"
        rows.append(f"| {p['name']} | {p['version']} | {lic.replace('|', '/')} | {use} |")
    return f"""<!-- debian-packages:start -->
## Debian packages in the Docker image ({len(audit["packages"])})

`scripts/generate_licenses.py --image {image}`: every Debian package in the image (Debian 13, the
base of python:3.12-slim, plus the packages the Dockerfile adds), with the licences its copyright
file declares (Debian ships GPL programs too). The last column marks the packages whose shared
libraries the product actually loads: the server and its readers (every `app` module imported,
the OCR and DWG self-checks run), the libraries the Python wheels link against and the DWG
converter. Only those are linked into the product, each with the licence reviewed in
`LINKED_DEBIAN`; GNU readline and GNU dbm, which Python's standard library can use, are never
imported. Everything else is a separate program in the operating system image (shell, core
utilities, package manager, `pg_dump`, `rclone` ...), which the product runs at most as a
program; their licences do not extend to Estimator's code.

{chr(10).join(rows)}
<!-- debian-packages:end -->
"""


# ---------------------------------------------------------------------- curated table

CURATED: list[tuple[str, str, str, str]] = [
    # (component, shipped in, licence, url)
    ("PDFium", "pypdfium2 wheel (libpdfium)", "BSD-3-Clause AND Apache-2.0", "https://pdfium.googlesource.com/pdfium/"),
    ("qpdf", "pikepdf wheel (libqpdf)", "Apache-2.0", "https://github.com/qpdf/qpdf"),
    ("libjpeg-turbo", "pikepdf, Pillow, opencv wheels", "IJG AND BSD-3-Clause AND Zlib", "https://libjpeg-turbo.org/"),
    ("OpenCV", "opencv-python-headless wheel", "Apache-2.0", "https://opencv.org/license/"),
    ("FFmpeg (libavcodec, libavformat, libavutil, libswscale ...)", "opencv-python-headless wheel, shared libraries",
     "LGPL-2.1-or-later", "https://ffmpeg.org/legal.html"),
    ("libvpx, bzip2, OpenSSL, FreeType and others", "opencv-python-headless wheel (see its LICENSE-3RD-PARTY.txt)",
     "BSD-3-Clause AND bzip2-1.0.6 AND Apache-2.0 AND FTL", "https://github.com/opencv/opencv-python/blob/4.x/LICENSE-3RD-PARTY.txt"),
    ("GEOS", "shapely wheel (libgeos, libgeos_c), shared libraries", "LGPL-2.1-or-later", "https://libgeos.org/"),
    ("OpenBLAS", "numpy and scipy wheels", "BSD-3-Clause", "https://github.com/OpenMathLib/OpenBLAS"),
    ("libgfortran, libquadmath, libgcc_s", "numpy and scipy wheels", "GPL-3.0-with-GCC-exception",
     "https://www.gnu.org/licenses/gcc-exception-3.1.html"),
    ("libpq, OpenSSL, Kerberos (MIT krb5), OpenLDAP client", "psycopg-binary wheel",
     "PostgreSQL AND Apache-2.0 AND MIT AND OLDAP-2.8", "https://www.psycopg.org/psycopg3/docs/basic/install.html"),
    ("libpng, libtiff, libwebp, libavif, FreeType, HarfBuzz, Little CMS, OpenJPEG, zlib-ng, xz, Brotli",
     "Pillow wheel", "Libpng AND libtiff AND BSD-3-Clause AND BSD-2-Clause AND FTL AND MIT AND Zlib AND 0BSD",
     "https://github.com/python-pillow/Pillow/blob/main/LICENSE"),
    ("ONNX Runtime", "onnxruntime wheel", "MIT", "https://github.com/microsoft/onnxruntime/blob/main/ThirdPartyNotices.txt"),
    ("DejaVu fonts", "matplotlib wheel (used to render DXF sheets)", "Bitstream-Vera AND Public-Domain",
     "https://dejavu-fonts.github.io/License.html"),
    ("STIX fonts", "matplotlib wheel", "OFL-1.1", "https://github.com/stipub/stixfonts"),
    ("PP-OCRv6 detection / recognition models, PP-OCR mobile orientation classifier", "rapidocr wheel (models/*.onnx)",
     "Apache-2.0", "https://github.com/PaddlePaddle/PaddleOCR/blob/main/LICENSE"),
    ("zxcvbn common-password list (30,000 passwords)", "backend/app/auth/data/common_passwords.txt.gz (password rules)",
     "MIT", "https://github.com/dropbox/zxcvbn"),
    ("Inter typeface", "web app (self-hosted from @fontsource-variable/inter, bundled)", "OFL-1.1", "https://github.com/rsms/inter"),
    ("Tailwind CSS preflight and utilities", "web app CSS (generated at build time)", "MIT",
     "https://github.com/tailwindlabs/tailwindcss"),
    (".NET 10 runtime and libraries (self-contained, trimmed)", "estimator-dwg2dxf (DWG converter, tools/dwg2dxf); "
     "its notices in /usr/share/doc/estimator-dwg2dxf/", "MIT", "https://github.com/dotnet/runtime/blob/main/THIRD-PARTY-NOTICES.TXT"),
    ("CSUtilities / CSMath", "compiled into ACadSharp.dll (DWG converter)", "MIT", "https://github.com/DomCR/CSUtilities"),
    ("Python 3.12 runtime", "Docker image (python:3.12-slim)", "PSF-2.0", "https://docs.python.org/3/license.html"),
    ("GNU C library (glibc: libc, libm, libpthread ...)", "Docker image (Debian libc6), shared library of every process",
     "LGPL-2.1-or-later", "https://www.gnu.org/software/libc/"),
    ("GCC runtime libraries (libstdc++, libgcc_s)", "Docker image (Debian libstdc++6, libgcc-s1): the wheels' C++ code "
     "and the DWG converter", "GPL-3.0-with-GCC-exception", "https://www.gnu.org/licenses/gcc-exception-3.1.html"),
    ("OpenSSL 3", "Docker image (Debian libssl3t64): Python's ssl and hashlib", "Apache-2.0", "https://openssl-library.org/source/license/"),
    ("zlib, bzip2, xz (liblzma), zstd, libffi, libuuid, SQLite", "Docker image (Debian packages): Python's standard "
     "library modules", "Zlib AND bzip2-1.0.6 AND 0BSD AND BSD-3-Clause AND MIT AND Public-Domain",
     "https://www.debian.org/legal/licenses/"),
    ("Mozilla CA certificate bundle", "Docker image (Debian ca-certificates; data, used unmodified)", "MPL-2.0",
     "https://wiki.mozilla.org/CA"),
    ("Debian 13 base system: shell, core utilities, package manager, Perl ...", "Docker image (python:3.12-slim), "
     "separate programs; the product does not link them (`--check-image` checks it)", "Separate programs",
     "https://www.debian.org/legal/licenses/"),
    ("PostgreSQL client tools (pg_dump, psql)", "Docker image (Debian package, used by backups)", "PostgreSQL",
     "https://www.postgresql.org/about/licence/"),
    ("rclone", "Docker image (Debian package, optional off-site backup copy)", "MIT", "https://rclone.org/licence/"),
    ("age", "Docker image (Debian package, encrypts backups when BACKUP_AGE_RECIPIENTS is set)", "BSD-3-Clause AND MIT",
     "https://github.com/FiloSottile/age/blob/main/LICENSE"),
    ("tzdata (IANA time zone database)", "Docker image (Debian package, DISPLAY_TIMEZONE)", "Public-Domain",
     "https://www.iana.org/time-zones"),
    ("Caddy", "separate container (reverse proxy, docker-compose.prod.yml)", "Apache-2.0", "https://github.com/caddyserver/caddy"),
    ("PostgreSQL server", "optional separate container (docker-compose.prod.yml, profile postgres)", "PostgreSQL",
     "https://www.postgresql.org/about/licence/"),
]

#: Weak-copyleft components, each reviewed: what its licence asks of us and why the product meets
#: it. ``--check`` fails on a weak-copyleft component that is not here (a new one needs a look).
WEAK_COPYLEFT_REVIEWED: dict[str, str] = {
    "certifi": "MPL-2.0: Mozilla's CA bundle as a Python package, used unmodified",
    "pikepdf": "MPL-2.0: Python package used unmodified (its source is on PyPI and GitHub)",
    "tqdm": "MPL-2.0 AND MIT: progress bars of a dependency, used unmodified",
    "psycopg": "LGPL-3.0: optional PostgreSQL driver, an unmodified Python package imported at run time",
    "psycopg-binary": "LGPL-3.0: the same driver's compiled part, a separate replaceable library",
    "FFmpeg (libavcodec, libavformat, libavutil, libswscale ...)": "LGPL-2.1+: separate shared libraries inside the "
                                                                    "OpenCV wheel, unmodified, replaceable",
    "GEOS": "LGPL-2.1+: separate shared libraries inside the shapely wheel, unmodified, replaceable",
    "libgfortran, libquadmath, libgcc_s": "GPL-3.0 with the GCC Runtime Library Exception: compiler runtime "
                                          "libraries; the exception allows use in any program",
    "GNU C library (glibc: libc, libm, libpthread ...)": "LGPL-2.1+: the system C library, a separate shared "
                                                        "library, unmodified, replaceable",
    "GCC runtime libraries (libstdc++, libgcc_s)": "GPL-3.0 with the GCC Runtime Library Exception: compiler "
                                                  "runtime libraries; the exception allows use in any program",
    "Mozilla CA certificate bundle": "MPL-2.0: certificate data, used unmodified",
}

_NOTES = {
    "weak-copyleft": "allowed: used unmodified / dynamically linked and replaceable",
    "strong-copyleft": "NOT ALLOWED",
    "unknown": "REVIEW: licence not recognised",
}


def _curated_class(lic: str) -> str:
    if lic == "Separate programs":
        return "permissive"  # the OS image's programs, aggregated (not linked into the app): --check-image
    return classify(lic)


WEAK_COPYLEFT_PLAIN = """## What the weak-copyleft licences ask of us (plain English)

A few components are under "weak copyleft" licences: the Mozilla Public License 2.0 (MPL),
the GNU Lesser General Public License (LGPL 2.1 / 3) and, for the compiler's runtime libraries,
the GPL with the GCC Runtime Library Exception. Unlike the GPL, none of them reaches Estimator's
own code. What they require, and how Estimator meets it:

* **Use them unmodified.** The MPL and LGPL obligations (publish your changes) apply only to
  changes made to those components' own files. Estimator changes none of them: they are installed
  as published (pip, Debian, wheels).
* **Keep their notices.** Each component's licence text ships with it (`*.dist-info/`, the
  wheels' bundled licence files, `/usr/share/doc/*/copyright` in the image) and this file lists
  them. Do not strip those files when repackaging.
* **Keep LGPL libraries replaceable (relinking).** The LGPL lets a user swap in their own build
  of the library. That is possible here because every LGPL library is a separate shared library
  loaded at run time (glibc, FFmpeg inside the OpenCV wheel, GEOS inside the shapely wheel,
  psycopg), never compiled into Estimator's code: replacing the `.so` file or the Python package
  is enough. Source code is available from each project (links below) and from Debian.
* **GCC runtime (libstdc++, libgcc_s, libgfortran).** The GCC Runtime Library Exception allows
  these to be used by any program, closed-source included, with no further conditions.

So the product can be distributed or hosted under the client's own terms; as with any licence
question, the contract and the client's counsel have the last word.

Separate programs in the Docker image (Debian's shell and utilities, Perl, `pg_dump`, `rclone`)
are under their own licences, some GPL. They are independent programs that ship with the
operating system image, not part of Estimator's code (GPL "aggregation"). The client builds the
image from the Dockerfile, which downloads them from Debian; anyone who passes a built image to
someone else passes those programs on under their own licences (Debian publishes their source).
The optional DWG converters an administrator may install instead of the built-in one (ODA File
Converter, its own licence; LibreDWG, GPL) are separate programs too and are not shipped.
"""


def _review_note(name: str, c: str) -> str:
    if c == "permissive":
        return "ok"
    if c == "weak-copyleft" and name in WEAK_COPYLEFT_REVIEWED:
        return "allowed: " + WEAK_COPYLEFT_REVIEWED[name].split(":", 1)[-1].strip()
    return _NOTES[c] if c != "weak-copyleft" else "REVIEW: weak copyleft not reviewed yet"


def _existing_debian_section() -> str:
    try:
        text = OUT.read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(r"<!-- debian-packages:start -->.*?<!-- debian-packages:end -->\n", text, re.S)
    return m.group(0) if m else ""


def render(py: list[dict], npm: list[dict], nuget: list[dict], train: list[dict] | None = None, platform: str = "",
           debian: str = "") -> str:
    def table(rows: list[dict], *, shipped: bool = True) -> str:
        lines = ["| Package | Version | Licence | Policy | URL |", "|---|---|---|---|---|"]
        for r in rows:
            c = classify(r["license"])
            if r.get("build_only"):
                note = f"build tool, not shipped ({NUGET_BUILD_ONLY[r['name']]})"
            elif not shipped:
                note = "ok" if c == "permissive" else "training only, not shipped: review"
            else:
                note = _review_note(r["name"], c)
            lines.append(f"| {r['name']} | {r['version']} | {r['license']} | {note} | {r['url']} |")
        return "\n".join(lines)

    train_section = ""
    if train:
        train_section = f"""
## Training-only Python packages (symbol detector, not shipped, {len(train)})

`backend/requirements-train.txt`: PyTorch (BSD-3-Clause; its wheel also bundles components under
the other licences in its expression), ONNX (Apache-2.0) and onnxscript (MIT), with their
dependencies, minus what the runtime already lists. They train the scanned-sheet symbol detector
and export it to ONNX (docs/DETECTOR.md) on a training machine; the server never imports them and
the Docker image does not install them. Production inference runs the exported model on
onnxruntime (MIT, listed above). Resolved for {platform}; the default PyPI PyTorch wheel for Linux
x86-64 also pulls NVIDIA's CUDA runtime packages (NVIDIA licence, training machines only).

{table(train, shipped=False)}
"""

    curated = ["| Component | Shipped in | Licence | Policy | URL |", "|---|---|---|---|---|"]
    for comp, where, lic, url in CURATED:
        c = _curated_class(lic)
        note = ("allowed: separate programs, not linked (see the Debian section)" if lic == "Separate programs"
                else _review_note(comp, c))
        curated.append(f"| {comp} | {where} | {lic} | {note} | {url} |")

    shipped_nuget = [r for r in nuget if not r.get("build_only")]
    flagged = [(r["name"], r["license"], classify(r["license"])) for r in py + npm + shipped_nuget
               if classify(r["license"]) != "permissive"]
    flagged += [(c[0], c[2], _curated_class(c[2])) for c in CURATED if _curated_class(c[2]) != "permissive"]
    blocking = [f for f in flagged if f[2] in ("strong-copyleft", "unknown")
                or (f[2] == "weak-copyleft" and f[0] not in WEAK_COPYLEFT_REVIEWED)]
    summary = "\n".join(f"* **{n}**: {lic}. {_review_note(n, c)[0].upper()}{_review_note(n, c)[1:]}"
                        for n, lic, c in flagged) or "* none"
    verdict = ("**No strong-copyleft (GPL/AGPL) or unrecognised licences in the product; every weak-copyleft "
               "component is reviewed below.**" if not blocking
               else "**Licences that block closed-source distribution or need review:** " + ", ".join(n for n, _, _ in blocking))
    debian = debian or _existing_debian_section()
    return f"""# Third-party licences

Every third-party component the Estimator product ships or runs, with its licence. Generated
by `scripts/generate_licenses.py` on {date.today().isoformat()} (re-run it after changing
`backend/requirements*.txt`, `frontend/package.json`, `tools/dwg2dxf` or the Dockerfile's
packages; CI runs its policy check).

Estimator's own source code is proprietary and is not covered here. Copies of each
licence text ship inside each package (Python: `*.dist-info/`, npm: `node_modules/*/LICENSE`,
the DWG converter: `/usr/share/doc/estimator-dwg2dxf/` in the image, the Docker image:
`/usr/share/doc/*/copyright` and the bundled licence files of each wheel).

## Licence policy

The product may be distributed closed-source. Every licence must allow that: permissive
licences (MIT, BSD, Apache-2.0, ISC, PSF, PostgreSQL, Zlib, OFL for fonts ...) and weak-copyleft
licences used as their terms allow (MPL-2.0 used unmodified, LGPL as separate, replaceable
shared libraries, the GCC runtime under its exception; each one reviewed, see the next
section). Strong copyleft (GPL, AGPL, SSPL) is not allowed in the product (for example PyMuPDF,
AGPL, was replaced by PDFium; Ultralytics YOLO, AGPL, is not used). A dependency is not swapped
for an MIT one merely to have MIT: any licence that allows this use is fine.
Development-only tools (pytest, Vite, ESLint, pip-licenses, the .NET SDK ...) are not
distributed and are not listed.

{verdict}

Flagged for awareness (allowed under the policy above unless marked otherwise):

{summary}

{WEAK_COPYLEFT_PLAIN}
## Python packages (backend runtime, {len(py)})

Installed from `backend/requirements-postgres.txt` and `backend/requirements-monitoring.txt`
(the Docker image's set; `psycopg` and `sentry-sdk` are optional at run time).

{table(py)}

## JavaScript packages (web app, {len(npm)})

The production dependency tree of `frontend/package.json`, bundled into the built web app.

{table(npm)}

## .NET packages (DWG converter, {len(nuget)})

`tools/dwg2dxf/packages.lock.json`: the packages `estimator-dwg2dxf` is built from (exact
versions and hashes). ACadSharp includes CSUtilities (same author, MIT) in its own assembly; the
.NET runtime the converter carries is in the table below.

{table(nuget)}
{train_section}
## Bundled native libraries, models, fonts and system components

{chr(10).join(curated)}

{debian}"""


def check(py: list[dict], npm: list[dict], nuget: list[dict] | None = None) -> list[str]:
    nuget = [r for r in (nuget or []) if not r.get("build_only")]
    bad = [f"{r['name']} {r['version']}: {r['license']} ({classify(r['license'])})"
           for r in py + npm + nuget if classify(r["license"]) in ("strong-copyleft", "unknown")]
    bad += [f"{r['name']} {r['version']}: {r['license']} is weak copyleft and not reviewed (WEAK_COPYLEFT_REVIEWED)"
            for r in py + npm + nuget if classify(r["license"]) == "weak-copyleft" and r["name"] not in WEAK_COPYLEFT_REVIEWED]
    bad += [f"{c[0]}: {c[2]}" for c in CURATED if _curated_class(c[2]) in ("strong-copyleft", "unknown")]
    bad += [f"{c[0]}: {c[2]} is weak copyleft and not reviewed (WEAK_COPYLEFT_REVIEWED)" for c in CURATED
            if _curated_class(c[2]) == "weak-copyleft" and c[0] not in WEAK_COPYLEFT_REVIEWED]
    return bad


def missing_from_file(py: list[dict], npm: list[dict], nuget: list[dict]) -> list[str]:
    """Dependencies THIRD_PARTY_LICENSES.md does not list yet (names only: versions of unpinned
    transitive dependencies move on their own)."""
    try:
        text = OUT.read_text(encoding="utf-8")
    except OSError:
        return [f"{OUT.name} is missing"]
    listed = set(re.findall(r"^\| ([^|]+?) \| ", text, re.M))
    return [f"{r['name']} is not listed in {OUT.name}: run scripts/generate_licenses.py"
            for r in py + npm + nuget if r["name"] not in listed]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="policy check only; do not write the file")
    ap.add_argument("--image", help="also audit this built Docker image's Debian packages (needs Docker)")
    ap.add_argument("--check-image", metavar="IMAGE", help="only audit IMAGE's Debian packages (policy check)")
    ap.add_argument("--python", help="interpreter for the throw-away venv (default: this one; use 3.12)")
    ap.add_argument("--json", type=Path, help="also write the raw package lists as JSON here")
    ap.add_argument("--venv", type=Path, help="reuse (or create) this virtualenv instead of a throw-away one")
    ap.add_argument("--no-train", action="store_true", help="leave out the training-only section")
    args = ap.parse_args(argv)
    if args.check_image:
        audit = image_audit(args.check_image)
        bad = image_problems(audit)
        print(f"{len(audit['packages'])} Debian packages, {len(audit['linked'])} linked into the product: "
              + ", ".join(sorted(audit["linked"])), file=sys.stderr)
        if bad:
            print("Image licence problems:\n  " + "\n  ".join(bad), file=sys.stderr)
            return 1
        print("image licence policy: ok", file=sys.stderr)
        return 0
    py, train, platform = python_packages(args.python, args.venv, train=not (args.check or args.no_train))
    npm = npm_packages()
    nuget = nuget_packages()
    audit = image_audit(args.image) if args.image else None
    if args.json:
        args.json.write_text(json.dumps({"python": py, "npm": npm, "nuget": nuget, "training": train,
                                         "image": audit}, indent=2), encoding="utf-8")
    bad = check(py, npm, nuget) + (image_problems(audit) if audit else [])
    print(f"{len(py)} Python packages, {len(npm)} npm packages, {len(nuget)} .NET packages, "
          f"{len(train)} training-only packages, {len(CURATED)} curated components"
          + (f", {len(audit['packages'])} Debian packages" if audit else ""), file=sys.stderr)
    if args.check:
        bad += missing_from_file(py, npm, nuget)
    else:
        OUT.write_text(render(py, npm, nuget, train, platform, render_image(audit, args.image) if audit else ""),
                       encoding="utf-8")
        print(f"wrote {OUT.relative_to(REPO)}", file=sys.stderr)
    if bad:
        print("Licences that are not allowed, not reviewed or not listed:\n  " + "\n  ".join(bad), file=sys.stderr)
        return 1
    print("licence policy: ok", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
