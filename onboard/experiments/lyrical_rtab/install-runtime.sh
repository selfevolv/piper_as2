#!/usr/bin/env bash
# Run as the service user in an unused release, before switching current.
set -euo pipefail
umask 077
cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
test ! -e runtime
unset LD_LIBRARY_PATH LD_PRELOAD PYTHONPATH PYTHONHOME
/usr/bin/python3 -I -m venv --without-pip runtime
site=$(runtime/bin/python -I -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
[[ $site == "$PWD/runtime/"* ]]
/usr/bin/python3 -I -B -m pip --isolated install --disable-pip-version-check \
    --no-index --find-links ../../wheels --only-binary=:all: --require-hashes \
    --no-compile --target "$site" -r requirements-arm64.txt
bash run-dufo.sh --check
