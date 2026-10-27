# Third-party licences

Every third-party component the Estimator product ships or runs, with its licence. Generated
by `scripts/generate_licenses.py` on 2026-10-27 (re-run it after changing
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

**No strong-copyleft (GPL/AGPL) or unrecognised licences in the product; every weak-copyleft component is reviewed below.**

Flagged for awareness (allowed under the policy above unless marked otherwise):

* **certifi**: MPL-2.0. Allowed: Mozilla's CA bundle as a Python package, used unmodified
* **pikepdf**: MPL-2.0. Allowed: Python package used unmodified (its source is on PyPI and GitHub)
* **psycopg**: LGPL-3.0-only. Allowed: optional PostgreSQL driver, an unmodified Python package imported at run time
* **psycopg-binary**: LGPL-3.0-only. Allowed: the same driver's compiled part, a separate replaceable library
* **tqdm**: MPL-2.0 AND MIT. Allowed: progress bars of a dependency, used unmodified
* **FFmpeg (libavcodec, libavformat, libavutil, libswscale ...)**: LGPL-2.1-or-later. Allowed: separate shared libraries inside the OpenCV wheel, unmodified, replaceable
* **GEOS**: LGPL-2.1-or-later. Allowed: separate shared libraries inside the shapely wheel, unmodified, replaceable
* **libgfortran, libquadmath, libgcc_s**: GPL-3.0-with-GCC-exception. Allowed: compiler runtime libraries; the exception allows use in any program
* **GNU C library (glibc: libc, libm, libpthread ...)**: LGPL-2.1-or-later. Allowed: the system C library, a separate shared library, unmodified, replaceable
* **GCC runtime libraries (libstdc++, libgcc_s)**: GPL-3.0-with-GCC-exception. Allowed: compiler runtime libraries; the exception allows use in any program
* **Mozilla CA certificate bundle**: MPL-2.0. Allowed: certificate data, used unmodified

## What the weak-copyleft licences ask of us (plain English)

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

## Python packages (backend runtime, 74)

Installed from `backend/requirements-postgres.txt` and `backend/requirements-monitoring.txt`
(the Docker image's set; `psycopg` and `sentry-sdk` are optional at run time).

| Package | Version | Licence | Policy | URL |
|---|---|---|---|---|
| alembic | 1.20.0 | MIT | ok | https://alembic.sqlalchemy.org |
| annotated-doc | 0.0.5 | MIT | ok | https://github.com/fastapi/annotated-doc |
| annotated-types | 0.8.0 | MIT | ok | https://github.com/annotated-types/annotated-types |
| anthropic | 1.17.0 | MIT | ok | https://github.com/anthropics/anthropic-sdk-python |
| anyio | 4.15.1 | MIT | ok | https://anyio.readthedocs.io/en/stable/versionhistory.html |
| argon2-cffi | 25.1.0 | MIT | ok | https://github.com/hynek/argon2-cffi/blob/main/CHANGELOG.md |
| argon2-cffi-bindings | 26.1.0 | MIT | ok | https://github.com/hynek/argon2-cffi-bindings/blob/main/CHANGELOG.md |
| certifi | 2026.10.23 | MPL-2.0 | allowed: Mozilla's CA bundle as a Python package, used unmodified | https://github.com/certifi/python-certifi |
| cffi | 2.1.1 | MIT-0 | ok | https://cffi.readthedocs.io/en/latest/whatsnew.html |
| charset-normalizer | 3.5.2 | MIT | ok | https://github.com/jawah/charset_normalizer/blob/master/CHANGELOG.md |
| click | 8.5.0 | BSD-3-Clause | ok | https://github.com/pallets/click/ |
| colorlog | 6.12.0 | MIT | ok | https://github.com/borntyping/python-colorlog |
| contourpy | 1.4.0 | BSD-3-Clause | ok | https://github.com/contourpy/contourpy |
| cycler | 0.12.1 | BSD-3-Clause | ok | https://matplotlib.org/cycler/ |
| docstring_parser | 0.18.0 | MIT | ok | https://github.com/rr-/docstring_parser |
| et_xmlfile | 2.0.0 | MIT | ok | https://foss.heptapod.net/openpyxl/et_xmlfile |
| ezdxf | 1.4.5 | MIT | ok | https://github.com/mozman/ezdxf |
| fastapi | 0.156.4 | MIT | ok | https://github.com/fastapi/fastapi |
| flatbuffers | 25.12.19 | Apache-2.0 | ok | https://google.github.io/flatbuffers/ |
| fonttools | 4.67.0 | MIT | ok | http://github.com/fonttools/fonttools |
| h11 | 0.16.0 | MIT | ok | https://github.com/python-hyper/h11 |
| httpcore2 | 2.16.0 | BSD-3-Clause | ok | https://github.com/pydantic/httpx2 |
| httptools | 0.9.0 | MIT | ok | https://github.com/MagicStack/httptools |
| httpx2 | 2.16.0 | BSD-3-Clause | ok | https://github.com/pydantic/httpx2 |
| idna | 3.20 | BSD-3-Clause | ok | https://github.com/kjd/idna |
| jiter | 0.18.0 | MIT | ok | https://github.com/pydantic/jiter/ |
| kiwisolver | 1.5.1 | BSD-3-Clause | ok | https://github.com/nucleic/kiwi |
| lxml | 6.1.3 | BSD-3-Clause | ok | https://lxml.de/ |
| Mako | 1.4.3 | MIT | ok | https://www.makotemplates.org/ |
| MarkupSafe | 3.0.4 | BSD-3-Clause | ok | https://github.com/pallets/markupsafe/ |
| matplotlib | 3.11.2 | PSF-2.0 | ok | https://matplotlib.org |
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | ok | https://numpy.org |
| omegaconf | 2.4.0 | BSD-3-Clause | ok | https://github.com/hydra-ecosystem/omegaconf |
| onnxruntime | 1.31.0 | MIT | ok | https://onnxruntime.ai |
| opencv-python-headless | 5.0.0.93 | Apache-2.0 | ok | https://github.com/opencv/opencv-python |
| openpyxl | 3.1.5 | MIT | ok | https://openpyxl.readthedocs.io |
| opentelemetry-api | 1.45.1 | Apache-2.0 | ok | https://github.com/open-telemetry/opentelemetry-python/tree/main/opentelemetry-api |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | ok | https://github.com/pypa/packaging |
| pikepdf | 10.17.0 | MPL-2.0 | allowed: Python package used unmodified (its source is on PyPI and GitHub) | https://github.com/pikepdf/pikepdf |
| pillow | 13.0.0 | MIT-CMU | ok | https://python-pillow.org |
| protobuf | 7.36.2 | BSD-3-Clause | ok | https://developers.google.com/protocol-buffers/ |
| psycopg | 3.3.6 | LGPL-3.0-only | allowed: optional PostgreSQL driver, an unmodified Python package imported at run time | https://psycopg.org/ |
| psycopg-binary | 3.3.6 | LGPL-3.0-only | allowed: the same driver's compiled part, a separate replaceable library | https://psycopg.org/ |
| pyclipper | 1.4.0 | MIT | ok | https://github.com/fonttools/pyclipper |
| pycparser | 3.12 | BSD-3-Clause | ok | https://github.com/eliben/pycparser |
| pydantic | 2.14.1 | MIT | ok | https://github.com/pydantic/pydantic |
| pydantic-settings | 2.16.1 | MIT | ok | https://github.com/pydantic/pydantic-settings |
| pydantic_core | 2.50.1 | MIT | ok | https://github.com/pydantic |
| pyparsing | 3.3.3 | MIT | ok | https://github.com/pyparsing/pyparsing/ |
| pypdfium2 | 5.14.0 | BSD-3-Clause OR Apache-2.0 | ok | https://github.com/pypdfium2-team/pypdfium2 |
| python-dateutil | 3.0.0 | Apache-2.0 OR BSD-3-Clause | ok | https://github.com/dateutil/dateutil |
| python-dotenv | 1.2.4 | BSD-3-Clause | ok | https://github.com/theskumar/python-dotenv |
| python-multipart | 0.0.32 | Apache-2.0 | ok | https://github.com/Kludex/python-multipart |
| PyYAML | 6.0.3 | MIT | ok | https://pyyaml.org/ |
| rapidocr | 3.10.0 | Apache-2.0 | ok | https://github.com/RapidAI/RapidOCR/releases |
| reportlab | 5.0.1 | BSD-3-Clause | ok | https://www.reportlab.com/ |
| requests | 2.34.2 | Apache-2.0 | ok | https://github.com/psf/requests |
| scipy | 1.18.1 | BSD-3-Clause | ok | https://scipy.org/ |
| sentry-sdk | 2.72.0 | MIT | ok | https://github.com/getsentry/sentry-python |
| shapely | 2.2.0 | BSD-3-Clause | ok | https://github.com/shapely/shapely |
| six | 1.17.0 | MIT | ok | https://github.com/benjaminp/six |
| sniffio | 1.3.1 | Apache-2.0 OR MIT | ok | https://github.com/python-trio/sniffio |
| SQLAlchemy | 2.1.5 | MIT | ok | https://www.sqlalchemy.org |
| starlette | 1.10.0 | BSD-3-Clause | ok | https://github.com/Kludex/starlette |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | allowed: progress bars of a dependency, used unmodified | https://tqdm.github.io |
| truststore | 0.10.5 | MIT | ok | https://github.com/sethmlarson/truststore |
| typing-inspection | 0.4.4 | MIT | ok | https://github.com/pydantic/typing-inspection |
| typing_extensions | 4.16.0 | PSF-2.0 | ok | https://github.com/python/typing_extensions |
| tzdata | 2026.5 | Apache-2.0 | ok | https://github.com/python/tzdata |
| urllib3 | 2.8.0 | MIT | ok | https://github.com/urllib3/urllib3/blob/main/CHANGES.rst |
| uvicorn | 0.54.0 | BSD-3-Clause | ok | https://uvicorn.dev/ |
| uvloop | 0.23.0 | Apache-2.0 OR MIT | ok | https://pypi.org/project/uvloop/ |
| watchfiles | 1.3.0 | MIT | ok | https://github.com/samuelcolvin/watchfiles |
| websockets | 17.3 | BSD-3-Clause | ok | https://github.com/python-websockets/websockets |

## JavaScript packages (web app, 67)

The production dependency tree of `frontend/package.json`, bundled into the built web app.

| Package | Version | Licence | Policy | URL |
|---|---|---|---|---|
| @floating-ui/core | 1.8.0 | MIT | ok | https://github.com/floating-ui/floating-ui |
| @floating-ui/dom | 1.8.0 | MIT | ok | https://github.com/floating-ui/floating-ui |
| @floating-ui/react-dom | 2.1.9 | MIT | ok | https://github.com/floating-ui/floating-ui |
| @floating-ui/utils | 0.2.12 | MIT | ok | https://github.com/floating-ui/floating-ui |
| @fontsource-variable/inter | 5.3.0 | OFL-1.1 | ok | https://github.com/fontsource/font-files |
| @radix-ui/number | 1.1.3 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/primitive | 1.2.0 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-arrow | 1.1.17 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-collection | 1.2.0 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-compose-refs | 1.1.5 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-context | 1.3.0 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-dialog | 1.3.1 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-direction | 1.2.0 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-dismissable-layer | 1.2.1 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-dropdown-menu | 2.2.1 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-focus-guards | 1.2.0 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-focus-scope | 1.3.1 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-id | 1.1.4 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-menu | 2.2.1 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-popover | 1.3.1 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-popper | 1.4.0 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-portal | 1.2.0 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-presence | 1.1.11 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-primitive | 2.2.0 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-roving-focus | 1.2.1 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-select | 2.4.1 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-slot | 1.5.0 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-switch | 1.4.1 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-tabs | 1.2.1 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-tooltip | 1.4.1 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-use-callback-ref | 1.1.5 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-use-controllable-state | 1.3.0 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-use-effect-event | 0.0.5 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-use-is-hydrated | 0.1.3 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-use-layout-effect | 1.1.4 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-use-rect | 1.1.4 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-use-size | 1.1.5 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/react-visually-hidden | 1.2.13 | MIT | ok | https://github.com/radix-ui/primitives |
| @radix-ui/rect | 1.1.3 | MIT | ok | https://github.com/radix-ui/primitives |
| @tanstack/query-core | 5.104.5 | MIT | ok | https://github.com/TanStack/query |
| @tanstack/react-query | 5.104.5 | MIT | ok | https://github.com/TanStack/query |
| @types/prop-types | 15.7.15 | MIT | ok | https://github.com/DefinitelyTyped/DefinitelyTyped |
| @types/react | 18.3.31 | MIT | ok | https://github.com/DefinitelyTyped/DefinitelyTyped |
| @types/react-dom | 18.3.7 | MIT | ok | https://github.com/DefinitelyTyped/DefinitelyTyped |
| aria-hidden | 1.2.6 | MIT | ok | https://github.com/theKashey/aria-hidden |
| clsx | 2.1.1 | MIT | ok | https://github.com/lukeed/clsx |
| cmdk | 1.1.1 | MIT | ok | https://github.com/pacocoursey/cmdk |
| cookie | 1.1.1 | MIT | ok | https://github.com/jshttp/cookie |
| csstype | 3.2.3 | MIT | ok | https://github.com/frenic/csstype |
| detect-node-es | 1.1.0 | MIT | ok | https://github.com/thekashey/detect-node |
| get-nonce | 1.0.1 | MIT | ok | git@github.com:theKashey/get-nonce |
| js-tokens | 4.0.0 | MIT | ok | https://github.com/lydell/js-tokens |
| loose-envify | 1.4.0 | MIT | ok | https://github.com/zertosh/loose-envify |
| lucide-react | 1.60.0 | ISC | ok | https://github.com/lucide-icons/lucide |
| react | 18.3.1 | MIT | ok | https://github.com/facebook/react |
| react-dom | 18.3.1 | MIT | ok | https://github.com/facebook/react |
| react-remove-scroll | 2.7.2 | MIT | ok | https://github.com/theKashey/react-remove-scroll |
| react-remove-scroll-bar | 2.3.8 | MIT | ok | https://github.com/theKashey/react-remove-scroll-bar |
| react-router | 7.18.4 | MIT | ok | https://github.com/remix-run/react-router |
| react-router-dom | 7.18.4 | MIT | ok | https://github.com/remix-run/react-router |
| react-style-singleton | 2.2.3 | MIT | ok | https://github.com/theKashey/react-style-singleton |
| scheduler | 0.23.2 | MIT | ok | https://github.com/facebook/react |
| set-cookie-parser | 2.7.3 | MIT | ok | https://github.com/nfriedly/set-cookie-parser |
| tailwind-merge | 2.6.1 | MIT | ok | https://github.com/dcastil/tailwind-merge |
| tslib | 2.8.1 | 0BSD | ok | https://github.com/Microsoft/tslib |
| use-callback-ref | 1.3.3 | MIT | ok | https://github.com/theKashey/use-callback-ref/ |
| use-sidecar | 1.1.3 | MIT | ok | https://github.com/theKashey/use-sidecar |

## .NET packages (DWG converter, 2)

`tools/dwg2dxf/packages.lock.json`: the packages `estimator-dwg2dxf` is built from (exact
versions and hashes). ACadSharp includes CSUtilities (same author, MIT) in its own assembly; the
.NET runtime the converter carries is in the table below.

| Package | Version | Licence | Policy | URL |
|---|---|---|---|---|
| ACadSharp | 3.8.0 | MIT | ok | https://github.com/DomCR/ACadSharp |
| Microsoft.NET.ILLink.Tasks | 10.0.14 | MIT | build tool, not shipped (the trimming step of `dotnet publish`) | https://dot.net/ |

## Training-only Python packages (symbol detector, not shipped, 11)

`backend/requirements-train.txt`: PyTorch (BSD-3-Clause; its wheel also bundles components under
the other licences in its expression), ONNX (Apache-2.0) and onnxscript (MIT), with their
dependencies, minus what the runtime already lists. They train the scanned-sheet symbol detector
and export it to ONNX (docs/DETECTOR.md) on a training machine; the server never imports them and
the Docker image does not install them. Production inference runs the exported model on
onnxruntime (MIT, listed above). Resolved for Darwin arm64, Python 3.12; the default PyPI PyTorch wheel for Linux
x86-64 also pulls NVIDIA's CUDA runtime packages (NVIDIA licence, training machines only).

| Package | Version | Licence | Policy | URL |
|---|---|---|---|---|
| filelock | 4.2.4 | MIT | ok | https://github.com/tox-dev/py-filelock |
| fsspec | 2026.9.0 | BSD-3-Clause | ok | https://github.com/fsspec/filesystem_spec |
| Jinja2 | 3.1.6 | BSD-3-Clause | ok | https://github.com/pallets/jinja/ |
| ml_dtypes | 0.6.0 | Apache-2.0 | ok | https://github.com/jax-ml/ml_dtypes |
| mpmath | 1.3.0 | BSD-3-Clause | ok | https://github.com/fredrik-johansson/mpmath |
| networkx | 3.7 | BSD-3-Clause | ok | https://networkx.org/ |
| onnx | 1.23.2 | Apache-2.0 | ok | https://onnx.ai/ |
| onnx-ir | 1.1.0 | Apache-2.0 | ok | https://onnx.ai/ir-py |
| onnxscript | 0.7.2 | MIT | ok | https://microsoft.github.io/onnxscript/ |
| sympy | 1.14.0 | BSD-3-Clause | ok | https://github.com/sympy/sympy |
| torch | 2.14.1 | Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD-3-Clause AND BSL-1.0 AND MIT | ok | https://pytorch.org |

## Bundled native libraries, models, fonts and system components

| Component | Shipped in | Licence | Policy | URL |
|---|---|---|---|---|
| PDFium | pypdfium2 wheel (libpdfium) | BSD-3-Clause AND Apache-2.0 | ok | https://pdfium.googlesource.com/pdfium/ |
| qpdf | pikepdf wheel (libqpdf) | Apache-2.0 | ok | https://github.com/qpdf/qpdf |
| libjpeg-turbo | pikepdf, Pillow, opencv wheels | IJG AND BSD-3-Clause AND Zlib | ok | https://libjpeg-turbo.org/ |
| OpenCV | opencv-python-headless wheel | Apache-2.0 | ok | https://opencv.org/license/ |
| FFmpeg (libavcodec, libavformat, libavutil, libswscale ...) | opencv-python-headless wheel, shared libraries | LGPL-2.1-or-later | allowed: separate shared libraries inside the OpenCV wheel, unmodified, replaceable | https://ffmpeg.org/legal.html |
| libvpx, bzip2, OpenSSL, FreeType and others | opencv-python-headless wheel (see its LICENSE-3RD-PARTY.txt) | BSD-3-Clause AND bzip2-1.0.6 AND Apache-2.0 AND FTL | ok | https://github.com/opencv/opencv-python/blob/4.x/LICENSE-3RD-PARTY.txt |
| GEOS | shapely wheel (libgeos, libgeos_c), shared libraries | LGPL-2.1-or-later | allowed: separate shared libraries inside the shapely wheel, unmodified, replaceable | https://libgeos.org/ |
| OpenBLAS | numpy and scipy wheels | BSD-3-Clause | ok | https://github.com/OpenMathLib/OpenBLAS |
| libgfortran, libquadmath, libgcc_s | numpy and scipy wheels | GPL-3.0-with-GCC-exception | allowed: compiler runtime libraries; the exception allows use in any program | https://www.gnu.org/licenses/gcc-exception-3.1.html |
| libpq, OpenSSL, Kerberos (MIT krb5), OpenLDAP client | psycopg-binary wheel | PostgreSQL AND Apache-2.0 AND MIT AND OLDAP-2.8 | ok | https://www.psycopg.org/psycopg3/docs/basic/install.html |
| libpng, libtiff, libwebp, libavif, FreeType, HarfBuzz, Little CMS, OpenJPEG, zlib-ng, xz, Brotli | Pillow wheel | Libpng AND libtiff AND BSD-3-Clause AND BSD-2-Clause AND FTL AND MIT AND Zlib AND 0BSD | ok | https://github.com/python-pillow/Pillow/blob/main/LICENSE |
| ONNX Runtime | onnxruntime wheel | MIT | ok | https://github.com/microsoft/onnxruntime/blob/main/ThirdPartyNotices.txt |
| DejaVu fonts | matplotlib wheel (used to render DXF sheets) | Bitstream-Vera AND Public-Domain | ok | https://dejavu-fonts.github.io/License.html |
| STIX fonts | matplotlib wheel | OFL-1.1 | ok | https://github.com/stipub/stixfonts |
| PP-OCRv6 detection / recognition models, PP-OCR mobile orientation classifier | rapidocr wheel (models/*.onnx) | Apache-2.0 | ok | https://github.com/PaddlePaddle/PaddleOCR/blob/main/LICENSE |
| zxcvbn common-password list (30,000 passwords) | backend/app/auth/data/common_passwords.txt.gz (password rules) | MIT | ok | https://github.com/dropbox/zxcvbn |
| Inter typeface | web app (self-hosted from @fontsource-variable/inter, bundled) | OFL-1.1 | ok | https://github.com/rsms/inter |
| Tailwind CSS preflight and utilities | web app CSS (generated at build time) | MIT | ok | https://github.com/tailwindlabs/tailwindcss |
| .NET 10 runtime and libraries (self-contained, trimmed) | estimator-dwg2dxf (DWG converter, tools/dwg2dxf); its notices in /usr/share/doc/estimator-dwg2dxf/ | MIT | ok | https://github.com/dotnet/runtime/blob/main/THIRD-PARTY-NOTICES.TXT |
| CSUtilities / CSMath | compiled into ACadSharp.dll (DWG converter) | MIT | ok | https://github.com/DomCR/CSUtilities |
| Python 3.12 runtime | Docker image (python:3.12-slim) | PSF-2.0 | ok | https://docs.python.org/3/license.html |
| GNU C library (glibc: libc, libm, libpthread ...) | Docker image (Debian libc6), shared library of every process | LGPL-2.1-or-later | allowed: the system C library, a separate shared library, unmodified, replaceable | https://www.gnu.org/software/libc/ |
| GCC runtime libraries (libstdc++, libgcc_s) | Docker image (Debian libstdc++6, libgcc-s1): the wheels' C++ code and the DWG converter | GPL-3.0-with-GCC-exception | allowed: compiler runtime libraries; the exception allows use in any program | https://www.gnu.org/licenses/gcc-exception-3.1.html |
| OpenSSL 3 | Docker image (Debian libssl3t64): Python's ssl and hashlib | Apache-2.0 | ok | https://openssl-library.org/source/license/ |
| zlib, bzip2, xz (liblzma), zstd, libffi, libuuid, SQLite | Docker image (Debian packages): Python's standard library modules | Zlib AND bzip2-1.0.6 AND 0BSD AND BSD-3-Clause AND MIT AND Public-Domain | ok | https://www.debian.org/legal/licenses/ |
| Mozilla CA certificate bundle | Docker image (Debian ca-certificates; data, used unmodified) | MPL-2.0 | allowed: certificate data, used unmodified | https://wiki.mozilla.org/CA |
| Debian 13 base system: shell, core utilities, package manager, Perl ... | Docker image (python:3.12-slim), separate programs; the product does not link them (`--check-image` checks it) | Separate programs | allowed: separate programs, not linked (see the Debian section) | https://www.debian.org/legal/licenses/ |
| PostgreSQL client tools (pg_dump, psql) | Docker image (Debian package, used by backups) | PostgreSQL | ok | https://www.postgresql.org/about/licence/ |
| rclone | Docker image (Debian package, optional off-site backup copy) | MIT | ok | https://rclone.org/licence/ |
| age | Docker image (Debian package, encrypts backups when BACKUP_AGE_RECIPIENTS is set) | BSD-3-Clause AND MIT | ok | https://github.com/FiloSottile/age/blob/main/LICENSE |
| tzdata (IANA time zone database) | Docker image (Debian package, DISPLAY_TIMEZONE) | Public-Domain | ok | https://www.iana.org/time-zones |
| Caddy | separate container (reverse proxy, docker-compose.prod.yml) | Apache-2.0 | ok | https://github.com/caddyserver/caddy |
| PostgreSQL server | optional separate container (docker-compose.prod.yml, profile postgres) | PostgreSQL | ok | https://www.postgresql.org/about/licence/ |

<!-- debian-packages:start -->
## Debian packages in the Docker image (107)

`scripts/generate_licenses.py --image estimator:ci-local`: every Debian package in the image (Debian 13, the
base of python:3.12-slim, plus the packages the Dockerfile adds), with the licences its copyright
file declares (Debian ships GPL programs too). The last column marks the packages whose shared
libraries the product actually loads: the server and its readers (every `app` module imported,
the OCR and DWG self-checks run), the libraries the Python wheels link against and the DWG
converter. Only those are linked into the product, each with the licence reviewed in
`LINKED_DEBIAN`; GNU readline and GNU dbm, which Python's standard library can use, are never
imported. Everything else is a separate program in the operating system image (shell, core
utilities, package manager, `pg_dump`, `rclone` ...), which the product runs at most as a
program; their licences do not extend to Estimator's code.

| Package | Version | Licences declared in its copyright file | Linked into the product |
|---|---|---|---|
| adduser | 3.152 | GPL-2+ |  |
| age | 1.2.1-1+b5 | BSD-3-clause; Expat; ISC; GPL-3.0+ |  |
| apt | 3.0.3 | GPL-2+; GPL-2+ and curl; BSD-3-clause; Expat; GPL-2; curl |  |
| base-files | 13.8+deb13u7 | GPL-2+; verbatim |  |
| base-passwd | 3.6.7 | GPL-2; public-domain |  |
| bash | 5.2.37-2+b10 | GPL-3+; GPL-3+ with Bison exception; GPL-2+; GFDL-NIV-1.3; Latex2e; BSD-4-clause-UC and MIT-like; BSD-4-clause-UC; MIT-like ... |  |
| bsdutils | 1:2.41.5-0+deb13u1 | GPL-2+; GPL-2; GPL-3+; LGPL-2.1+; public-domain; BSD-4-clause; Expat; ISC ... |  |
| ca-certificates | 20250419+deb13u1 | GPL-2+; MPL-2.0 |  |
| coreutils | 9.7-3 | GPL-3+; GPL-3+ and BSD-4-clause-UC; BSD-4-clause-UC; GPL-3+ and ISC; ISC; FSFULLR; GFDL-NIV-1.3 |  |
| dash | 0.5.12-12 | BSD-3-Clause; public-domain; GPL-2+; BSD-3-clause |  |
| debconf | 1.5.91 | BSD-2-clause |  |
| debian-archive-keyring | 2025.1 | see /usr/share/doc/debian-archive-keyring/copyright |  |
| debianutils | 5.23.2 | GPL-2+; public-domain; SMAIL-GPL |  |
| diffutils | 1:3.10-4 | GPL-3+; FSFULLR; GPL-3+ and FSFULLR; LGPL-2.1+; GPL-3+ with autoconf exception; GPL-3+ with texinfo exception; LGPL-2.0+; GPL-2+ ... |  |
| dpkg | 1.22.22 | GPL-2+; public-domain-s-s-d |  |
| findutils | 4.10.0-3 | GFDL-NIV-1.3+ or GFDL-NIV-1.3+; GPL-3+; FSFAP; GFDL-NIV-1.3+; GPL-2+ with Autoconf-data exception; GPL-3+ with Autoconf-data exception; FSFULLR; GPL-2+ ... |  |
| gcc-14-base | 14.2.0-19 | see /usr/share/doc/gcc-14-base/copyright |  |
| grep | 3.11-4+b1 | GPL-3+ |  |
| gzip | 1.13-1+deb13u1 | GPL-3+; GFDL-1.3+-no-invariant; FSF-manpages |  |
| hostname | 3.25 | GPL-2 |  |
| init-system-helpers | 1.69~deb13u1 | BSD-3-clause; GPL-2+ |  |
| libacl1 | 2.3.2-2+b1 | GPL-2+; LGPL-2+ |  |
| libapt-pkg7.0 | 3.0.3 | GPL-2+; GPL-2+ and curl; BSD-3-clause; Expat; GPL-2; curl |  |
| libattr1 | 1:2.5.2-3 | GPL-2+; LGPL-2+ |  |
| libaudit-common | 1:4.0.2-2+deb13u1 | GPL-2; LGPL-2.1 |  |
| libaudit1 | 1:4.0.2-2+deb13u1 | GPL-2; LGPL-2.1 |  |
| libblkid1 | 2.41.5-0+deb13u1 | GPL-2+; GPL-2; GPL-3+; LGPL-2.1+; public-domain; BSD-4-clause; Expat; ISC ... |  |
| libbsd0 | 0.12.2-2 | BSD-3-clause; BSD-3-clause-Regents; BSD-3-clause-Regents and BSD-2-clause-NetBSD; BSD-3-clause-author; BSD-3-clause-John-Birrell; BSD-5-clause-Peter-Wemm; BSD-2-clause-NetBSD; BSD-2-clause ... |  |
| libbz2-1.0 | 1.0.8-6 | BSD-variant; GPL-2 | yes (server): bzip2-1.0.6 |
| libc-bin | 2.41-12+deb13u4 | LGPL-2.1+; LGPL-2+; LGPL-2.1+-with-link-exception; LGPL-3+; GPL-2+; GPL-2+-with-link-exception; LGPL-2.1+ and GPL-2; GPL-3+ ... |  |
| libc6 | 2.41-12+deb13u4 | LGPL-2.1+; LGPL-2+; LGPL-2.1+-with-link-exception; LGPL-3+; GPL-2+; GPL-2+-with-link-exception; LGPL-2.1+ and GPL-2; GPL-3+ ... | yes (server / wheels / dwg converter): LGPL-2.1-or-later |
| libcap-ng0 | 0.8.5-4+b1 | LGPL-2.1+; GPL-2+; GPL-3 |  |
| libcap2 | 1:2.75-10+deb13u1+b3 | BSD-3-clause or GPL-2; BSD-3-clause or GPL-2+; BSD-3-clause; GPL-2; GPL-2+ |  |
| libcom-err2 | 1.47.2-3+b12 | GPL-2; GPL-2+; 0BSD; Expat; BSD-3-Clause-Variant; BSD-3-Clause; BSD-4-Clause-CMU; LGPL-2 ... |  |
| libcrypt1 | 1:4.4.38-1 | see /usr/share/doc/libcrypt1/copyright |  |
| libdb5.3t64 | 5.3.28+dfsg2-9 | Sleepycat and BSD-3-clause; Sleepycat; BSD-3-clause; Ms-PL; GPL or Artistic; X11; MIT-old; TCL-like ... |  |
| libdebconfclient0 | 0.280 | BSD-2-Clause; GPL-2+; BSD-2-clause |  |
| libffi8 | 3.4.8-2 | Expat; X11; GPL-2+; GPL-3+; MPL-1.1 or GPL-2+ or LGPL-2.1+; public-domain; GPL | yes (server): MIT |
| libgcc-s1 | 14.2.0-19 | see /usr/share/doc/libgcc-s1/copyright | yes (server / wheels / dwg converter): GPL-3.0-with-GCC-exception |
| libgdbm-compat4t64 | 1.24-2 | GPL-3+; GPL-2+; GFDL-NIV-1.3+ |  |
| libgdbm6t64 | 1.24-2 | GPL-3+; GPL-2+; GFDL-NIV-1.3+ |  |
| libgmp10 | 2:6.3.0+dfsg-3 | GPL-2+ or LGPL-3+; GPL-3+; GPL-3+ with Bison exception; GPL-2+; LGPL-3+ |  |
| libgssapi-krb5-2 | 1.21.3-5+deb13u1 | see /usr/share/doc/libgssapi-krb5-2/copyright |  |
| libhogweed6t64 | 3.10.1-1 | LGPL-3+ or GPL-2+; LGPL-2+; Expat; GPL-2+; GPL-3+ with Autoconf exception; public-domain; GPL-2; GAP ... |  |
| libk5crypto3 | 1.21.3-5+deb13u1 | see /usr/share/doc/libk5crypto3/copyright |  |
| libkeyutils1 | 1.6.3-6 | GPL-2+; LGPL-2+ |  |
| libkrb5-3 | 1.21.3-5+deb13u1 | see /usr/share/doc/libkrb5-3/copyright |  |
| libkrb5support0 | 1.21.3-5+deb13u1 | see /usr/share/doc/libkrb5support0/copyright |  |
| liblastlog2-2 | 2.41.5-0+deb13u1 | GPL-2+; GPL-2; GPL-3+; LGPL-2.1+; public-domain; BSD-4-clause; Expat; ISC ... |  |
| libldap2 | 2.6.10+dfsg-1 | OpenLDAP-2.8; FSF-unlimited and GPL-2+ with Autoconf exception; GPL-3+ with Autoconf exception; FSF-unlimited; GPL-2+ with Libtool exception and GPL-3+ with Libtool exception and GPL-3+; GPL-2+ with Autoconf exception; GPL-2+; OpenLDAP-2.8 and UMich and F5 ... |  |
| liblz4-1 | 1.10.0-4 | GPL-2+; BSD-2-clause; BSD-2-clause or GPL-2+ |  |
| liblzma5 | 5.8.1-1+deb13u2 | Different licenses apply to different files in this package. Here; 0BSD; GPL-2+; LGPL-2.1+; FSFULLR; GPL-3.0-or-later-WITH-Autoconf-exception-macro; none; PD ... | yes (server): 0BSD |
| libmd0 | 1.1.0-2+b1 | BSD-3-clause; BSD-3-clause-Aaron-D-Gifford; BSD-2-clause; BSD-2-clause-NetBSD; ISC; Beerware; public-domain-md4; public-domain-md5 ... |  |
| libmount1 | 2.41.5-0+deb13u1 | GPL-2+; GPL-2; GPL-3+; LGPL-2.1+; public-domain; BSD-4-clause; Expat; ISC ... |  |
| libncursesw6 | 6.5+20250216-2 | MIT/X11; X11; BSD-3-clause |  |
| libnettle8t64 | 3.10.1-1 | LGPL-3+ or GPL-2+; LGPL-2+; Expat; GPL-2+; GPL-3+ with Autoconf exception; public-domain; GPL-2; GAP ... |  |
| libpam-modules | 1.7.0-5 | BSD-3-clause or GPL; GPL-2; GPL-2+; GPL-3; GPL-3+ with Bison exception; BSD-tcp_wrappers; LGPL-2+; public-domain ... |  |
| libpam-modules-bin | 1.7.0-5 | BSD-3-clause or GPL; GPL-2; GPL-2+; GPL-3; GPL-3+ with Bison exception; BSD-tcp_wrappers; LGPL-2+; public-domain ... |  |
| libpam-runtime | 1.7.0-5 | BSD-3-clause or GPL; GPL-2; GPL-2+; GPL-3; GPL-3+ with Bison exception; BSD-tcp_wrappers; LGPL-2+; public-domain ... |  |
| libpam0g | 1.7.0-5 | BSD-3-clause or GPL; GPL-2; GPL-2+; GPL-3; GPL-3+ with Bison exception; BSD-tcp_wrappers; LGPL-2+; public-domain ... |  |
| libpcre2-8-0 | 10.46-1~deb13u3 | BSD-3-clause-Cambridge with BINARY LIBRARY-LIKE PACKAGES exception; BSD-3-clause; X11; BSD-2-clause; public-domain |  |
| libperl5.40 | 5.40.1-6+deb13u1 | GPL-1+ or Artistic; Expat; REGCOMP, and GPL-1+ or Artistic; GPL-3+-WITH-BISON-EXCEPTION; Unicode; GPL-1+ or Artistic, and Unicode; BZIP; ZLIB ... |  |
| libpq5 | 17.11-0+deb13u1 | PostgreSQL; PostgreSQL and Custom-regex and Tcl; Custom-pg_dump; BSD-3-Clause; Custom-Unicode; double-metaphone; nagaysau-ishii; BSD-3-clause ... |  |
| libreadline8t64 | 8.2-6 | GPL-3+; GPL-2+; GFDL-NIV-1.3+; ISC-no-attribution; GPL-3 |  |
| libsasl2-2 | 2.1.28+dfsg1-9 | BSD-3-Clause-Attribution; BSD-3-clause; BSD-2-clause; GPL-3+; GPL-3; BSD-4-clause-UC; RSA-MD; BSD-3-Clause-Attribution and IBM-as-is ... |  |
| libsasl2-modules-db | 2.1.28+dfsg1-9 | BSD-3-Clause-Attribution; BSD-3-clause; BSD-2-clause; GPL-3+; GPL-3; BSD-4-clause-UC; RSA-MD; BSD-3-Clause-Attribution and IBM-as-is ... |  |
| libseccomp2 | 2.6.0-2 | LGPL-2.1 |  |
| libselinux1 | 3.8.1-1 | public-domain; GPL-2 |  |
| libsemanage-common | 3.8.1-1 | LGPL-2.1+; GPL-2 |  |
| libsemanage2 | 3.8.1-1 | LGPL-2.1+; GPL-2 |  |
| libsepol2 | 3.8.1-1 | LGPL-2.1+; Zlib; GPL-2; GPL-2+ |  |
| libsmartcols1 | 2.41.5-0+deb13u1 | GPL-2+; GPL-2; GPL-3+; LGPL-2.1+; public-domain; BSD-4-clause; Expat; ISC ... |  |
| libsqlite3-0 | 3.46.1-7+deb13u2 | public-domain; GPL-2+ | yes (server): Public-Domain |
| libssl3t64 | 3.5.7-1~deb13u3 | Apache-2.0; Artistic or GPL-1+; Artistic; GPL-1+ | yes (server): Apache-2.0 |
| libstdc++6 | 14.2.0-19 | see /usr/share/doc/libstdc++6/copyright | yes (server / wheels / dwg converter): GPL-3.0-with-GCC-exception |
| libsystemd0 | 257.13-1~deb13u1 | LGPL-2.1+; CC0-1.0; GPL-2 with Linux-syscall-note exception; Expat; public-domain; GPL-2+ |  |
| libtinfo6 | 6.5+20250216-2 | MIT/X11; X11; BSD-3-clause |  |
| libudev1 | 257.13-1~deb13u1 | LGPL-2.1+; CC0-1.0; GPL-2 with Linux-syscall-note exception; Expat; public-domain; GPL-2+ |  |
| libuuid1 | 2.41.5-0+deb13u1 | GPL-2+; GPL-2; GPL-3+; LGPL-2.1+; public-domain; BSD-4-clause; Expat; ISC ... | yes (server): BSD-3-Clause |
| libxxhash0 | 0.8.3-2 | BSD-2-clause; GPL-2+; BSD-2-clause or GPL-2+ |  |
| libzstd1 | 1.5.7+dfsg-1 | BSD-3-clause or GPL-2; zlib; Expat; GPL-2; BSD-3-clause | yes (server): BSD-3-Clause |
| login | 1:4.16.0-2+really2.41.5-0+deb13u1 | GPL-2+; GPL-2; GPL-3+; LGPL-2.1+; public-domain; BSD-4-clause; Expat; ISC ... |  |
| login.defs | 1:4.17.4-2 | BSD-3-clause; GPL-1; GPL-2+ |  |
| mawk | 1.3.4.20250131-1 | GPL-2.0-only; X11; CC-BY-3.0 |  |
| mount | 2.41.5-0+deb13u1 | GPL-2+; GPL-2; GPL-3+; LGPL-2.1+; public-domain; BSD-4-clause; Expat; ISC ... |  |
| ncurses-base | 6.5+20250216-2 | MIT/X11; X11; BSD-3-clause |  |
| ncurses-bin | 6.5+20250216-2 | MIT/X11; X11; BSD-3-clause |  |
| netbase | 6.5 | GPL-2 |  |
| openssl | 3.5.7-1~deb13u3 | Apache-2.0; Artistic or GPL-1+; Artistic; GPL-1+ |  |
| openssl-provider-legacy | 3.5.7-1~deb13u3 | Apache-2.0; Artistic or GPL-1+; Artistic; GPL-1+ |  |
| passwd | 1:4.17.4-2 | BSD-3-clause; GPL-1; GPL-2+ |  |
| perl | 5.40.1-6+deb13u1 | GPL-1+ or Artistic; Expat; REGCOMP, and GPL-1+ or Artistic; GPL-3+-WITH-BISON-EXCEPTION; Unicode; GPL-1+ or Artistic, and Unicode; BZIP; ZLIB ... |  |
| perl-base | 5.40.1-6+deb13u1 | GPL-1+ or Artistic; Expat; REGCOMP, and GPL-1+ or Artistic; GPL-3+-WITH-BISON-EXCEPTION; Unicode; GPL-1+ or Artistic, and Unicode; BZIP; ZLIB ... |  |
| perl-modules-5.40 | 5.40.1-6+deb13u1 | GPL-1+ or Artistic; Expat; REGCOMP, and GPL-1+ or Artistic; GPL-3+-WITH-BISON-EXCEPTION; Unicode; GPL-1+ or Artistic, and Unicode; BZIP; ZLIB ... |  |
| postgresql-client | 17+278 | GPL-2+ |  |
| postgresql-client-17 | 17.11-0+deb13u1 | PostgreSQL; PostgreSQL and Custom-regex and Tcl; Custom-pg_dump; BSD-3-Clause; Custom-Unicode; double-metaphone; nagaysau-ishii; BSD-3-clause ... |  |
| postgresql-client-common | 278 | GPL-2+ |  |
| rclone | 1.60.1+dfsg-4 | Expat; Apache-2.0; BSD-3-clause |  |
| readline-common | 8.2-6 | GPL-3+; GPL-2+; GFDL-NIV-1.3+; ISC-no-attribution; GPL-3 |  |
| sed | 4.9-2+deb13u1 | GPL-3+; X11; GFDL-NIV-1.3+; GPL-3+ and ISC; ISC; BSD-4-clause-UC; BSL-1; pcre |  |
| sensible-utils | 0.0.25 | GPL-2+; All-permissive; configure; installsh |  |
| sqv | 1.3.0-3+b2 | LGPL-2.0-or-later |  |
| sysvinit-utils | 3.14-4 | GPL-2.0+; LGPL-2.1+; GPL-3.0; GPL-2.0 |  |
| tar | 1.35+dfsg-3.1 | GPL-3+; GPL-3+ with Bison exception; LGPL-2.1+; LGPL-3+; GPL-2+ |  |
| tzdata | 2026e-0+deb13u1 | public-domain |  |
| util-linux | 2.41.5-0+deb13u1 | GPL-2+; GPL-2; GPL-3+; LGPL-2.1+; public-domain; BSD-4-clause; Expat; ISC ... |  |
| zlib1g | 1:1.3.dfsg+really1.3.1-1+b1 | Zlib | yes (server / wheels): Zlib |
<!-- debian-packages:end -->
