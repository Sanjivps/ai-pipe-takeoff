# Third-party licences

Every third-party component the Estimator product ships or runs, with its licence. Generated
by `scripts/generate_licenses.py` on 2026-10-25 (re-run it after changing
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

**No strong-copyleft (GPL/AGPL) or unrecognised licences.**

Flagged for awareness (all allowed under the policy above unless marked otherwise):

* **certifi**: MPL-2.0 (allowed: used unmodified / dynamically linked and replaceable)
* **pikepdf**: MPL-2.0 (allowed: used unmodified / dynamically linked and replaceable)
* **psycopg**: LGPL-3.0-only (allowed: used unmodified / dynamically linked and replaceable)
* **psycopg-binary**: LGPL-3.0-only (allowed: used unmodified / dynamically linked and replaceable)
* **tqdm**: MPL-2.0 AND MIT (allowed: used unmodified / dynamically linked and replaceable)
* **FFmpeg (libavcodec, libavformat, libavutil, libswscale ...)**: LGPL-2.1-or-later (allowed: used unmodified / dynamically linked and replaceable)
* **GEOS**: LGPL-2.1-or-later (allowed: used unmodified / dynamically linked and replaceable)
* **libgfortran, libquadmath, libgcc_s**: GPL-3.0-with-GCC-exception (allowed: used unmodified / dynamically linked and replaceable)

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
| certifi | 2026.10.23 | MPL-2.0 | allowed: used unmodified / dynamically linked and replaceable | https://github.com/certifi/python-certifi |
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
| pikepdf | 10.17.0 | MPL-2.0 | allowed: used unmodified / dynamically linked and replaceable | https://github.com/pikepdf/pikepdf |
| pillow | 13.0.0 | MIT-CMU | ok | https://python-pillow.org |
| protobuf | 7.36.2 | BSD-3-Clause | ok | https://developers.google.com/protocol-buffers/ |
| psycopg | 3.3.6 | LGPL-3.0-only | allowed: used unmodified / dynamically linked and replaceable | https://psycopg.org/ |
| psycopg-binary | 3.3.6 | LGPL-3.0-only | allowed: used unmodified / dynamically linked and replaceable | https://psycopg.org/ |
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
| tqdm | 4.70.1 | MPL-2.0 AND MIT | allowed: used unmodified / dynamically linked and replaceable | https://tqdm.github.io |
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
| FFmpeg (libavcodec, libavformat, libavutil, libswscale ...) | opencv-python-headless wheel, shared libraries | LGPL-2.1-or-later | allowed: used unmodified / dynamically linked and replaceable | https://ffmpeg.org/legal.html |
| libvpx, bzip2, OpenSSL, FreeType and others | opencv-python-headless wheel (see its LICENSE-3RD-PARTY.txt) | BSD-3-Clause AND bzip2-1.0.6 AND Apache-2.0 AND FTL | ok | https://github.com/opencv/opencv-python/blob/4.x/LICENSE-3RD-PARTY.txt |
| GEOS | shapely wheel (libgeos, libgeos_c), shared libraries | LGPL-2.1-or-later | allowed: used unmodified / dynamically linked and replaceable | https://libgeos.org/ |
| OpenBLAS | numpy and scipy wheels | BSD-3-Clause | ok | https://github.com/OpenMathLib/OpenBLAS |
| libgfortran, libquadmath, libgcc_s | numpy and scipy wheels | GPL-3.0-with-GCC-exception | allowed: used unmodified / dynamically linked and replaceable | https://www.gnu.org/licenses/gcc-exception-3.1.html |
| libpq, OpenSSL, Kerberos (MIT krb5), OpenLDAP client | psycopg-binary wheel | PostgreSQL AND Apache-2.0 AND MIT AND OLDAP-2.8 | ok | https://www.psycopg.org/psycopg3/docs/basic/install.html |
| libpng, libtiff, libwebp, libavif, FreeType, HarfBuzz, Little CMS, OpenJPEG, zlib-ng, xz, Brotli | Pillow wheel | Libpng AND libtiff AND BSD-3-Clause AND BSD-2-Clause AND FTL AND MIT AND Zlib AND 0BSD | ok | https://github.com/python-pillow/Pillow/blob/main/LICENSE |
| ONNX Runtime | onnxruntime wheel | MIT | ok | https://github.com/microsoft/onnxruntime/blob/main/ThirdPartyNotices.txt |
| DejaVu fonts | matplotlib wheel (used to render DXF sheets) | Bitstream-Vera AND Public-Domain | ok | https://dejavu-fonts.github.io/License.html |
| STIX fonts | matplotlib wheel | OFL-1.1 | ok | https://github.com/stipub/stixfonts |
| PP-OCRv6 detection / recognition models, PP-OCR mobile orientation classifier | rapidocr wheel (models/*.onnx) | Apache-2.0 | ok | https://github.com/PaddlePaddle/PaddleOCR/blob/main/LICENSE |
| zxcvbn common-password list (30,000 passwords) | backend/app/auth/data/common_passwords.txt.gz (password rules) | MIT | ok | https://github.com/dropbox/zxcvbn |
| Inter typeface | web app (self-hosted from @fontsource-variable/inter, bundled) | OFL-1.1 | ok | https://github.com/rsms/inter |
| Tailwind CSS preflight and utilities | web app CSS (generated at build time) | MIT | ok | https://github.com/tailwindlabs/tailwindcss |
| Python 3.12 runtime | Docker image (python:3.12-slim) | PSF-2.0 | ok | https://docs.python.org/3/license.html |
| Debian 13 base system | Docker image (python:3.12-slim) | Various (see /usr/share/doc/*/copyright in the image) | ok | https://www.debian.org/legal/licenses/ |
| PostgreSQL client tools (pg_dump, psql) | Docker image (Debian package, used by backups) | PostgreSQL | ok | https://www.postgresql.org/about/licence/ |
| rclone | Docker image (Debian package, optional off-site backup copy) | MIT | ok | https://rclone.org/licence/ |
| age | Docker image (Debian package, encrypts backups when BACKUP_AGE_RECIPIENTS is set) | BSD-3-Clause AND MIT | ok | https://github.com/FiloSottile/age/blob/main/LICENSE |
| tzdata (IANA time zone database) | Docker image (Debian package, DISPLAY_TIMEZONE) | Public-Domain | ok | https://www.iana.org/time-zones |
| Caddy | separate container (reverse proxy, docker-compose.prod.yml) | Apache-2.0 | ok | https://github.com/caddyserver/caddy |
| PostgreSQL server | optional separate container (docker-compose.prod.yml, profile postgres) | PostgreSQL | ok | https://www.postgresql.org/about/licence/ |
