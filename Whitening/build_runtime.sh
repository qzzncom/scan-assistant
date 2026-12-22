#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
PYTHON="${WHITEN_BUILD_PYTHON:-$PWD/.venv/bin/python}"
if [[ ! -x "$PYTHON" ]]; then
    PYTHON="../.build/py312/bin/python"
    if [[ ! -x "$PYTHON" ]]; then
        python3.12 -m venv ../.build/py312
    fi
fi
if ! "$PYTHON" -c "import PyInstaller, cv2, numpy, flattener, onnxruntime, PIL" >/dev/null 2>&1; then
    "$PYTHON" -m pip install -r requirements.txt -r requirements-build.txt
fi
if ! "$PYTHON" -c 'import rapidocr_onnxruntime, docx, xlsxwriter, reportlab' >/dev/null 2>&1; then
    "$PYTHON" -m pip install -r requirements-organize.txt
    "$PYTHON" -m pip install --no-deps rapidocr-onnxruntime==1.4.4
fi
"$PYTHON" fetch_math.py
"$PYTHON" -m PyInstaller --noconfirm --clean --onedir --name whiten-helper \
    --add-data "$PWD/../Locales:Locales" --add-data "$PWD/MathModels:MathModels" --collect-data rapidocr_onnxruntime --collect-data docx --collect-data reportlab \
    --add-data "$PWD/Models:Models" --collect-data onnxruntime --copy-metadata flattener-scan --copy-metadata onnxruntime \
    --distpath ../.build/whitening-dist --workpath ../.build/whitening-work \
    --specpath ../.build --paths "$PWD" "$PWD/app_bridge.py"
