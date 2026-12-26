#!/usr/bin/env bash
# Rebuild every downloaded campus and compare with last time.
# Usage: ./scripts/regress.sh [--accept]
set -euo pipefail
cd "$(dirname "$0")/.."
[[ -d .venv ]] && source .venv/bin/activate
python -m quadwright.check.regress "$@"
