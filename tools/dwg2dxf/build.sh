#!/usr/bin/env bash
# Build estimator-dwg2dxf for this machine (or the runtime given) into tools/dwg2dxf/out/<rid>/.
#
#   tools/dwg2dxf/build.sh                 this machine (osx-arm64, osx-x64, linux-x64, linux-arm64)
#   tools/dwg2dxf/build.sh linux-x64       another runtime
#
# Uses a local .NET 10 SDK when `dotnet` is installed, otherwise the SDK Docker image (the same
# one the Dockerfile builds with). On macOS the binary is signed ad hoc so it can run. Point the
# backend at it with DWG_CONVERTER=<repo>/tools/dwg2dxf/out/<rid>/estimator-dwg2dxf (backend/.env),
# or put it on PATH. The Docker image builds and installs it by itself.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SDK_IMAGE="mcr.microsoft.com/dotnet/sdk:10.0.403"
rid="${1:-}"
if [ -z "$rid" ]; then
  case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) rid=osx-arm64 ;; Darwin-x86_64) rid=osx-x64 ;;
    Linux-aarch64|Linux-arm64) rid=linux-arm64 ;; Linux-x86_64) rid=linux-x64 ;;
    *) echo "unsupported machine $(uname -s)-$(uname -m): pass a runtime id" >&2; exit 2 ;;
  esac
fi
publish="dotnet publish -c Release -r $rid -p:RestoreLockedMode=true -o out/$rid"
if command -v dotnet >/dev/null 2>&1; then
  (cd "$HERE" && rm -rf bin obj && $publish)
else
  docker run --rm -v "$HERE":/src -w /src -v estimator-nuget:/root/.nuget/packages "$SDK_IMAGE" \
    sh -c "rm -rf bin obj && $publish && chown -R $(id -u):$(id -g) out"
  rm -rf "$HERE/bin" "$HERE/obj"
fi
exe="$HERE/out/$rid/estimator-dwg2dxf"
if [ "$(uname -s)" = Darwin ] && [[ $rid == osx-* ]]; then codesign -s - -f "$exe" >/dev/null 2>&1 || true; fi
"$exe" --version 2>/dev/null || true
echo "$exe"
