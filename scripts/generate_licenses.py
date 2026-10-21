#!/usr/bin/env python3
"""Generate THIRD_PARTY_LICENSES.md: every runtime dependency with its licence and URL.

    python3 scripts/generate_licenses.py            # rewrite THIRD_PARTY_LICENSES.md
    python3 scripts/generate_licenses.py --check    # policy check only (CI): exit 1 on a
                                                    # strong-copyleft or unknown licence

Python: the runtime requirements the Docker image installs
(``backend/requirements-postgres.txt`` + ``backend/requirements-monitoring.txt``, which
include ``requirements.txt``) are installed into a throw-away virtualenv together with
``pip-licenses`` (a dev tool: it never reaches the product), and every installed
distribution except the tool itself and pip is listed.

npm: the production dependency tree of the web app (``npm ls --omit=dev --all``; run
``npm ci`` in ``frontend/`` first), each package's licence and URL read from its own
``package.json``. These are what the built web app bundles.

Native libraries bundled inside Python wheels, the OCR models, fonts and the Docker base
image / system packages are listed from a curated table (``CURATED`` below): review it when
a dependency changes.

Policy (the product may ship closed-source): permissive licences pass; weak copyleft
(MPL-2.0 used unmodified, LGPL libraries dynamically linked and replaceable) is allowed and
flagged; strong copyleft (GPL, AGPL, SSPL ...) or an unknown licence fails ``--check``.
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
PIP_LICENSES = "pip-licenses==5.5.5"
#: The tool and its own dependencies (installed after the snapshot, never listed).
TOOL_PACKAGES = {"pip", "setuptools", "wheel", "pip-licenses", "prettytable", "wcwidth", "tomli"}

PERMISSIVE = {
    "MIT", "MIT-0", "MIT-CMU", "BSD-2-Clause", "BSD-3-Clause", "BSD-4-Clause", "0BSD", "Apache-2.0", "ISC",
    "PSF-2.0", "Python-2.0", "Unlicense", "CC0-1.0", "Zlib", "HPND", "PostgreSQL", "OFL-1.1", "BlueOak-1.0.0",
    "CC-BY-4.0", "Public-Domain", "BSL-1.0", "FTL", "IJG", "Libpng", "libtiff", "Bitstream-Vera", "curl",
    "OpenSSL", "X11", "NCSA", "bzip2-1.0.6", "OLDAP-2.8",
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

def python_packages(python: str | None, keep_venv: Path | None = None) -> list[dict]:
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
    return sorted(rows, key=lambda r: r["name"].lower())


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
    ("Inter typeface", "web app (loaded from Google Fonts by the browser)", "OFL-1.1", "https://github.com/rsms/inter"),
    ("Tailwind CSS preflight and utilities", "web app CSS (generated at build time)", "MIT",
     "https://github.com/tailwindlabs/tailwindcss"),
    ("Python 3.12 runtime", "Docker image (python:3.12-slim)", "PSF-2.0", "https://docs.python.org/3/license.html"),
    ("Debian 13 base system", "Docker image (python:3.12-slim)", "Various (see /usr/share/doc/*/copyright in the image)",
     "https://www.debian.org/legal/licenses/"),
    ("PostgreSQL client tools (pg_dump, psql)", "Docker image (Debian package, used by backups)", "PostgreSQL",
     "https://www.postgresql.org/about/licence/"),
    ("rclone", "Docker image (Debian package, optional off-site backup copy)", "MIT", "https://rclone.org/licence/"),
    ("Caddy", "separate container (reverse proxy, docker-compose.prod.yml)", "Apache-2.0", "https://github.com/caddyserver/caddy"),
    ("PostgreSQL server", "optional separate container (docker-compose.prod.yml, profile postgres)", "PostgreSQL",
     "https://www.postgresql.org/about/licence/"),
]

_NOTES = {
    "weak-copyleft": "allowed: used unmodified / dynamically linked and replaceable",
    "strong-copyleft": "NOT ALLOWED",
    "unknown": "REVIEW: licence not recognised",
}


def _curated_class(lic: str) -> str:
    if lic.startswith("Various"):
        return "permissive"  # the OS image: separate programs, aggregated (not linked into the app)
    return classify(lic)


def render(py: list[dict], npm: list[dict]) -> str:
    def table(rows: list[dict]) -> str:
        lines = ["| Package | Version | Licence | Policy | URL |", "|---|---|---|---|---|"]
        for r in rows:
            c = classify(r["license"])
            lines.append(f"| {r['name']} | {r['version']} | {r['license']} | {'ok' if c == 'permissive' else _NOTES[c]} | {r['url']} |")
        return "\n".join(lines)

    curated = ["| Component | Shipped in | Licence | Policy | URL |", "|---|---|---|---|---|"]
    for comp, where, lic, url in CURATED:
        c = _curated_class(lic)
        curated.append(f"| {comp} | {where} | {lic} | {'ok' if c == 'permissive' else _NOTES[c]} | {url} |")

    flagged = [(r["name"], r["license"], classify(r["license"])) for r in py + npm if classify(r["license"]) != "permissive"]
    flagged += [(c[0], c[2], _curated_class(c[2])) for c in CURATED if _curated_class(c[2]) != "permissive"]
    blocking = [f for f in flagged if f[2] in ("strong-copyleft", "unknown")]
    summary = "\n".join(f"* **{n}**: {lic} ({_NOTES[c]})" for n, lic, c in flagged) or "* none"
    verdict = ("**No strong-copyleft (GPL/AGPL) or unrecognised licences.**" if not blocking
               else "**Licences that block closed-source distribution or need review:** " + ", ".join(n for n, _, _ in blocking))
    return f"""# Third-party licences

Every third-party component the Estimator product ships or runs, with its licence. Generated
by `scripts/generate_licenses.py` on {date.today().isoformat()} (re-run it after changing
`backend/requirements*.txt` or `frontend/package.json`; CI runs its policy check).

Estimator's own source code is proprietary and is not covered here. Copies of each
licence text ship inside each package (Python: `*.dist-info/`, npm: `node_modules/*/LICENSE`,
the Docker image: `/usr/share/doc/*/copyright` and the wheels' bundled licence files).

## Licence policy

The product may be distributed closed-source, so only permissively licensed code is linked
into it (MIT, BSD, Apache-2.0, ISC, PSF, PostgreSQL, OFL for fonts ...). Weak-copyleft
components are acceptable when used unmodified (MPL-2.0) or as separate, replaceable shared
libraries (LGPL); their notices are kept and their source is available upstream. Strong
copyleft (GPL, AGPL, SSPL) is not allowed in the product (for example PyMuPDF, AGPL, was
replaced by PDFium; Ultralytics YOLO, AGPL, is not used). Development-only tools (pytest,
Vite, ESLint, pip-licenses ...) are not distributed and are not listed.

{verdict}

Flagged for awareness (all allowed under the policy above unless marked otherwise):

{summary}

## Python packages (backend runtime, {len(py)})

Installed from `backend/requirements-postgres.txt` and `backend/requirements-monitoring.txt`
(the Docker image's set; `psycopg` and `sentry-sdk` are optional at run time).

{table(py)}

## JavaScript packages (web app, {len(npm)})

The production dependency tree of `frontend/package.json`, bundled into the built web app.

{table(npm)}

## Bundled native libraries, models, fonts and system components

{chr(10).join(curated)}
"""


def check(py: list[dict], npm: list[dict]) -> list[str]:
    bad = [f"{r['name']} {r['version']}: {r['license']} ({classify(r['license'])})"
           for r in py + npm if classify(r["license"]) in ("strong-copyleft", "unknown")]
    bad += [f"{c[0]}: {c[2]}" for c in CURATED if _curated_class(c[2]) in ("strong-copyleft", "unknown")]
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="policy check only; do not write the file")
    ap.add_argument("--python", help="interpreter for the throw-away venv (default: this one; use 3.12)")
    ap.add_argument("--json", type=Path, help="also write the raw package lists as JSON here")
    ap.add_argument("--venv", type=Path, help="reuse (or create) this virtualenv instead of a throw-away one")
    args = ap.parse_args(argv)
    py = python_packages(args.python, args.venv)
    npm = npm_packages()
    if args.json:
        args.json.write_text(json.dumps({"python": py, "npm": npm}, indent=2), encoding="utf-8")
    bad = check(py, npm)
    print(f"{len(py)} Python packages, {len(npm)} npm packages, {len(CURATED)} curated components", file=sys.stderr)
    if not args.check:
        OUT.write_text(render(py, npm), encoding="utf-8")
        print(f"wrote {OUT.relative_to(REPO)}", file=sys.stderr)
    if bad:
        print("Licences that are not allowed or not recognised:\n  " + "\n  ".join(bad), file=sys.stderr)
        return 1
    print("licence policy: ok", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
