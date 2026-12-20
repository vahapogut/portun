#!/usr/bin/env bash
# Test the exact files that will be uploaded, outside the checkout.
set -euo pipefail
wheel=( "$PWD"/dist/portun-*.whl )
source_archive=( "$PWD"/dist/portun-*.tar.gz )
[[ ${#wheel[@]} == 1 && ${#source_archive[@]} == 1 ]]
work="$(mktemp -d)"
cd "$work"
python -m venv env
export PATH="$work/env/bin:$PATH"
python -m pip install --no-deps "${wheel[0]}"
portun version
portun init starter
(
  cd starter
  portun fmt --check
  portun check
  portun test --no-real-effects
  portun run main.portun
)
tar -xzf "${source_archive[0]}"
cd portun-*/
python -m pip install "pytest>=8" "hypothesis>=6.100" "pygls>=2.0"
python -m pytest --collect-only -q
python -m pytest -q tests/test_smoke.py tests/test_cli_init.py tests/lsp tests/docs tests/editors tests/test_workflows.py
