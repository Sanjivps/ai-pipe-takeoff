# estimator-dwg2dxf

Estimator's DWG to DXF converter: a small .NET 10 console program on
[ACadSharp](https://github.com/DomCR/ACadSharp) (MIT). The server runs it on every DWG upload
(`backend/app/pipeline/dwg_convert.py`) inside the readers' sandbox (time limit, memory limit,
no secrets in its environment), then reads the DXF like any other DXF upload.

* Reads DWG R14, 2000, 2004, 2007, 2010, 2013 and 2018 (AC1014 to AC1032; AC1032 is the newest
  DWG format, saved by AutoCAD 2018 and every release since). R13 and older are refused with a message.
* Writes an ASCII DXF of the same version. ACAD_TABLE entities become an INSERT of the table's
  own block (what a DXF reader draws for a table); a spline through two fit points gets the
  control points AutoCAD would write.
* `--to-dwg <AC1015|AC1018|AC1024|AC1027|AC1032> in.dxf out.dwg` writes a DWG (the DWG twins
  of the synthetic test plans; not used by the server).

| File | |
|---|---|
| `Program.cs` | the converter |
| `Dwg2Dxf.csproj` | .NET 10, self-contained single file, invariant globalization, trimmed framework |
| `packages.lock.json` | the exact NuGet packages and their hashes (restored in locked mode) |
| `nuget.config` | nuget.org only |
| `NOTICE.txt` | third-party notices (ACadSharp, CSUtilities, .NET); installed in the image |
| `build.sh` | builds `out/<runtime>/estimator-dwg2dxf` with a local .NET SDK or the SDK Docker image |

## Build

The Docker image builds it by itself (`Dockerfile`, stage `dwg2dxf`). For development:

```bash
tools/dwg2dxf/build.sh            # this machine; macOS binaries are signed ad hoc
tools/dwg2dxf/build.sh linux-x64  # another runtime
```

The backend finds `tools/dwg2dxf/out/<this machine>/estimator-dwg2dxf` in a source checkout, so
DWG uploads and the DWG tests (`backend/tests/test_dwg_convert.py`) work after a build.
`make ci` builds it when it is missing or older than its sources.

## Check

```bash
cd backend
.venv/bin/python -m app.pipeline.dwg_convert --self-check     # one round trip (the image build runs it)
.venv/bin/python scripts/eval_dwg.py --e2e --fetch-acad        # every check, see the script's docstring
```

## Updating ACadSharp

Change the version in `Dwg2Dxf.csproj`, refresh the lock file (`dotnet restore --force-evaluate` in
this folder, or `docker run --rm -v "$PWD":/src -w /src mcr.microsoft.com/dotnet/sdk:10.0.403
dotnet restore --force-evaluate`), check the new version's licence
and dependencies (`scripts/generate_licenses.py` lists what the lock file holds), then run the
checks above. Pick a release that has been out for a few weeks.
