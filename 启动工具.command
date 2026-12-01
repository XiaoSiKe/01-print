#!/bin/zsh
set -eu
cd -- "$(dirname -- "$0")"
if ! .venv/bin/python -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
  # Finder uses a shorter PATH than an interactive terminal.
  export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
  if [[ -d .venv && -f .venv/pyvenv.cfg ]]; then
    # A copied virtual environment can still point to the previous machine.
    mv .venv "$(mktemp -d)/previous-pdf-environment"
  fi
  if command -v uv >/dev/null; then
    uv venv --python 3.12 .venv
  else
    if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
      echo '首次安装需要 Python 3.10 或以上版本。安装 Python 后请再次双击本文件。'
      exit 1
    fi
    python3 -m venv --copies .venv
  fi
fi
if ! .venv/bin/python -c 'from importlib.metadata import version; import sys; sys.exit(any(version(n) != v for n,v in (line.strip().split("==") for line in open("requirements.txt") if line.strip())))' >/dev/null 2>&1; then
  echo '首次配置本机 PDF 处理组件…'
  if command -v uv >/dev/null; then
    uv pip install --python .venv/bin/python -r requirements.txt
  else
    .venv/bin/python -m pip install -r requirements.txt
  fi
fi
exec .venv/bin/python app.py "$@"
