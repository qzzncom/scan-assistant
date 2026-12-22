"""Stage a desktop folder from a native executable and a relocatable Python."""

import argparse
import shutil
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
WORKERS = (
    "locale_text",
    "desktop_worker",
    "organize_core",
    "organize_export",
    "organizer",
    "book_stream",
    "book_geometry",
    "book_match",
    "smart_page",
    "whiten_core",
)
MODELS = ("manifest.json", "dewarp.onnx", "gate.onnx", "orient.onnx")


def ignore(directory, names):
    excluded = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", "._*")(
        directory, names
    )
    if Path(directory).name == "site-packages":
        excluded.add("bin")
    return excluded


def package(args):
    win = args.platform == "windows"
    exe = "scanner-desktop.exe" if win else "scanner-desktop"
    py = "python.exe" if win else "bin/python3"
    site = "Lib/site-packages" if win else "lib/python3.12/site-packages"
    if args.out.exists():
        raise FileExistsError(args.out)
    if not (args.python / py).is_file():
        raise FileNotFoundError(args.python / py)
    with args.binary.open("rb") as src:
        if src.read(2 if win else 4) != (b"MZ" if win else b"\x7fELF"):
            raise ValueError("unexpected binary format")
    for name in (
        "cv2",
        "onnxruntime",
        "numpy",
        "flattener",
        "reportlab",
        "rapidocr_onnxruntime",
        "docx",
        "xlsxwriter",
        "lxml",
    ):
        if not (args.python / site / name).is_dir():
            raise FileNotFoundError(name)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        dest = Path(tmp) / "app"
        worker = dest / "Whitening"
        (worker / "Models").mkdir(parents=True)
        shutil.copytree(ROOT / "Locales", worker / "Locales")
        for name in WORKERS:
            shutil.copy2(ROOT / "Whitening" / f"{name}.py", worker)
        for name in MODELS:
            shutil.copy2(ROOT / "Whitening" / "Models" / name, worker / "Models")
        shutil.copytree(
            ROOT / "Whitening/MathModels", worker / "MathModels", ignore=ignore
        )
        shutil.copy2(HERE / "check.py", worker)
        shutil.copy2(HERE / "使用说明.txt", dest)
        shutil.copy2(ROOT / "MCP.md", dest)
        shutil.copy2(ROOT / "智能整理.md", dest)
        shutil.copy2(ROOT / "ThirdParty/NSH-LICENSE.txt", dest)
        shutil.copy2(args.binary, dest / exe)
        mcp = "scanner-mcp.exe" if win else "scanner-mcp"
        shutil.copy2(args.binary.with_name(mcp), dest / mcp)
        if not win:
            (dest / mcp).chmod(0o755)
        shutil.copytree(args.python, dest / "python", symlinks=True, ignore=ignore)
        if win:
            (dest / "check.cmd").write_text(
                '@echo off\n"%~dp0python\\python.exe" -B -E -s "%~dp0Whitening\\check.py"\n'
                'set "result=%errorlevel%"\npause\nexit /b %result%\n',
                encoding="ascii",
                newline="\r\n",
            )
        else:
            (dest / exe).chmod(0o755)
            (dest / "check.sh").write_text(
                '#!/bin/sh\nset -eu\ncd "$(dirname "$0")"\nexec ./python/bin/python3 -B -E -s Whitening/check.py\n',
                encoding="ascii",
            )
            (dest / "check.sh").chmod(0o755)
        dest.rename(args.out)
    print(args.out.resolve())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=["windows", "linux"], required=True)
    for flag in ("--binary", "--python", "--out"):
        parser.add_argument(flag, type=Path, required=True)
    package(parser.parse_args())
