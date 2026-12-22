"""Refresh only the marked README block using GitHub's latest stable release."""
import json
import os
import re
import subprocess
from pathlib import Path

START = "<!-- downloads:start -->"
END = "<!-- downloads:end -->"
PLATFORMS = (
    ("Mac · Apple Silicon", "macOS 14+", "DMG", "macOS-arm64.dmg"),
    ("Windows · x64", "Windows 10 / 11 · 试用版", "EXE", "Windows-x64-Setup.exe"),
    ("Linux · amd64", "Ubuntu 24.04 / Debian 13 等 · 试用版", "DEB", "Linux-amd64.deb"),
)


def render(release, repository):
    tag = release["tag_name"]
    if release["draft"] or release["prerelease"] or not re.fullmatch(r"v?\d+(?:\.\d+)+", tag):
        raise ValueError(f"Expected a stable version tag, got {tag!r}")
    base = f"https://github.com/{repository}/releases"
    assets = [a for a in release["assets"] if a["state"] == "uploaded" and a["size"] > 0]
    rows = [START, f"## 直接下载 · Download [{tag}]({base}/tag/{tag})", "",
            "| 平台 · Platform | 系统要求 | 安装包 · Installer |", "| --- | --- | --- |"]
    for platform, requirements, ext, suffix in PLATFORMS:
        matches = [a for a in assets if a["name"].endswith("-" + suffix)]
        if len(matches) != 1:
            raise ValueError(f"Expected one {suffix} for {tag}, found {len(matches)}")
        asset = matches[0]
        name, url = asset["name"], asset["browser_download_url"]
        if not re.fullmatch(r"[a-zA-Z0-9._-]+", name) or url != f"{base}/download/{tag}/{name}":
            raise ValueError(f"Unexpected download URL for {suffix}")
        rows.append(f"| **{platform}** | {requirements} | [下载 {ext}]({url}) |")
    return "\n".join([*rows, END])


def update(readme, release, repository):
    if readme.count(START) != 1 or readme.count(END) != 1 or readme.index(END) < readme.index(START):
        raise ValueError("Missing or ambiguous README download markers")
    return readme.split(START)[0] + render(release, repository) + readme.split(END)[1]


if __name__ == "__main__":
    repo = os.environ.get("GITHUB_REPOSITORY", "qzzncom/scan-assistant")
    release = json.loads(subprocess.check_output(["gh", "api", f"repos/{repo}/releases/latest"]))
    path = Path(__file__).resolve().parents[2] / "README.md"
    current = path.read_text(encoding="utf-8")
    updated = update(current, release, repo)
    if current != updated:
        path.write_text(updated, encoding="utf-8")
        print("Updated README for", release["tag_name"])
    else:
        print("Already up to date:", release["tag_name"])
