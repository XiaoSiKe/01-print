#!/bin/zsh
set -eu
cd -- "$(dirname -- "$0")"
if ! .venv/bin/python -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
  # Finder uses a shorter PATH than an interactive terminal.
  export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
  if ! command -v uv >/dev/null &&
     ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
    echo '首次安装需要 Python 3.10 或以上版本，建议使用 Python 3.12。安装 Python 后请再次双击本文件。'
    exit 1
  fi
  if [[ -d .venv && -f .venv/pyvenv.cfg ]]; then
    # A copied virtual environment can still point to the previous machine.
    mv .venv "$(mktemp -d)/previous-pdf-environment"
  fi
  if command -v uv >/dev/null; then
    uv venv --python 3.12 .venv
  else
    python3 -m venv --copies .venv
  fi
fi
if ! .venv/bin/python - >/dev/null 2>&1 <<'PY'
from importlib.metadata import version
from pathlib import Path
from packaging.requirements import Requirement

for line in Path("requirements.txt").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#"):
        continue
    req = Requirement(line)
    if req.marker is None or req.marker.evaluate():
        if not req.specifier.contains(version(req.name)):
            raise SystemExit(1)
PY
then
  echo '首次配置本机 PDF 处理组件…'
  if command -v uv >/dev/null; then
    uv pip install --python .venv/bin/python -r requirements.txt
  else
    .venv/bin/python -m pip install -r requirements.txt
  fi
fi
exec .venv/bin/python app.py "$@"
