#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
unset PYTHONPATH UV_NO_SYNC SKIP_TESTCONTAINERS
docker info >/dev/null
# Build only this checkout and dependencies from locked owner Git commits.
wheel_args=$(python3 - <<'PYTHON'
import re
import tomllib
from pathlib import Path

owner_git = re.compile(r"https://github\.com/hyperme-sh/[a-z0-9-]+\.git\?[^#]+#[0-9a-f]{40}")
lock = tomllib.loads(Path("uv.lock").read_text())
for package in lock["package"]:
    source = package["source"]
    if source in ({"editable": "."}, {"virtual": "."}) or owner_git.fullmatch(source.get("git", "")):
        continue
    print(f"--no-build-package={package['name']}")
PYTHON
)
mapfile -t wheel_only < <(printf '%s' "$wheel_args")
uv sync --frozen --group integration "${wheel_only[@]}"
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
uv run --no-sync pytest -c integration/pytest.ini integration/tests --junitxml="$scratch/source.xml"
uv build --out-dir "$scratch/dist"
uv export --frozen --group integration --no-emit-project --format requirements-txt --output-file "$scratch/requirements.txt" >/dev/null
uv venv --python 3.13 "$scratch/venv"
uv pip sync --python "$scratch/venv/bin/python" "${wheel_only[@]}" "$scratch/requirements.txt"
uv pip install --python "$scratch/venv/bin/python" --no-deps "$scratch"/dist/*.whl
cp -R integration "$scratch/integration"
(cd "$scratch" && "$scratch/venv/bin/python" -I -m pytest -c integration/pytest.ini integration/tests --junitxml="$scratch/wheel.xml")
uv run --no-sync python - "$scratch" <<'PY'
import pathlib, sys, tarfile
root = pathlib.Path(sys.argv[1])
with tarfile.open(next((root / 'dist').glob('*.tar.gz'))) as archive:
    archive.extractall(root / 'sdist', filter='data')
PY
uv build --wheel "$scratch"/sdist/* --out-dir "$scratch/rebuilt"
uv pip install --python "$scratch/venv/bin/python" --no-deps --reinstall "$scratch"/rebuilt/*.whl
(cd "$scratch" && "$scratch/venv/bin/python" -I -m pytest -c integration/pytest.ini integration/tests --junitxml="$scratch/sdist.xml")
python3 scripts/verify-test-results.py "$scratch/source.xml" "$scratch/wheel.xml" "$scratch/sdist.xml"
if [[ -n "${TEST_EVIDENCE_DIR:-}" ]]; then
  mkdir -p "$TEST_EVIDENCE_DIR"
  cp "$scratch"/*.xml "$TEST_EVIDENCE_DIR/"
fi
