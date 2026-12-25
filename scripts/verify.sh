#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

export PYTHONPATH="${PROJECT_ROOT}/src${PYTHONPATH:+:$PYTHONPATH}"

python3 -m py_compile $(find src tests -name '*.py')
bash -n run.sh scripts/verify.sh
python3 -W error::ResourceWarning -m unittest discover -s tests -v
