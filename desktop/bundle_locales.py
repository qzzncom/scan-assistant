"""Create macOS bundle metadata from the same strings as the app."""

import json
import plistlib
import sys
from pathlib import Path

resources = Path(sys.argv[1])
root = Path(__file__).resolve().parents[1] / "Locales"
for tag in ("zh-Hans", "zh-Hant", "en", "ja", "ko", "fr", "de", "es"):
    data = (
        {}
        if tag == "zh-Hans"
        else json.loads((root / (tag + ".json")).read_text(encoding="utf8"))
    )
    name = data.get("高拍扫描助手", "高拍扫描助手")
    reason = "需要使用高拍仪或摄像头拍摄文件。"
    info = {
        "CFBundleName": name,
        "CFBundleDisplayName": name,
        "NSCameraUsageDescription": data.get(reason, reason),
    }
    directory = resources / (tag + ".lproj")
    directory.mkdir(exist_ok=True)
    (directory / "InfoPlist.strings").write_bytes(
        plistlib.dumps(info, fmt=plistlib.FMT_BINARY)
    )
