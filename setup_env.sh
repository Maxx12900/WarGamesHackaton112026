#!/usr/bin/env bash
# Bootstrap the local Python venv used to run the MoldovaEU wargame examples
# on this workbench (Ubuntu, Python 3.14).
#
#   1. create .venv/           (needs python3.X-venv: sudo apt install python3.14-venv)
#   2. install the pinned set  (matches what the engine was verified with)
#   3. patch vbuild 0.8.2 in place (nicegui's build helper still calls
#      pkgutil.find_loader, which Python 3.14 removed)
#
# Why the pins / why the patch:
#  - This host only has Python 3.14, which the upstream poetry.lock predates
#    (its pydantic 2.11.x has no cp314 wheel and can't build from source).
#  - The langchain 0.3 metapackage's legacy modules (langchain.chains, pulled
#    in by langchain.retrievers) do not import under Python 3.14 with any
#    installable pydantic (>=2.12): pydantic re-evaluates class annotations in
#    the class-body namespace, and langchain.chains.Chain defines a v1-compat
#    dict() method that shadows the builtin dict. The wargame engine never
#    loads those modules; src/llm_snowglobe/tools/rag.py defers its langchain
#    imports to call time, so RAG just stays unavailable on this interpreter.
set -euo pipefail
cd "$(dirname "$0")"

python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install \
    "langchain==0.3.27" \
    "langchain-openai==0.3.33" \
    "langchain-community==0.3.30" \
    "langchain-huggingface==0.3.1" \
    "langgraph==0.6.8" \
    "openai==1.109.1" \
    "transformers==4.56.2" \
    "pydantic==2.12.5" \
    "fastapi==0.118.0" \
    "markdown2==2.5.4" \
    "nicegui==2.24.2" \
    "uvicorn==0.37.0" \
    "watchfiles==1.1.0" \
    "vbuild==0.8.2" \
    "python-dotenv==1.2.4" \
    pyyaml platformdirs ruamel.yaml

# Python 3.14 removed pkgutil.find_loader; swap the three call sites in
# vbuild for importlib.util.find_spec (identical behaviour).
.venv/bin/python - <<'EOF'
import glob, os, pathlib
venv = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".venv")
for p in glob.glob(os.path.join(venv, "lib", "python*", "site-packages", "vbuild", "__init__.py")):
    s = pathlib.Path(p).read_text()
    s = s.replace("subprocess, pkgutil", "subprocess, pkgutil, importlib.util")
    for mod in ("lesscpy", "scss", "closure"):
        s = s.replace(f'pkgutil.find_loader("{mod}")', f'importlib.util.find_spec("{mod}")')
    pathlib.Path(p).write_text(s)
    print("patched", p)
EOF

echo "VENV_READY"