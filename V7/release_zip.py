"""Create the Windows ZIP from the build output only."""

import importlib.metadata as md
import sys
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

base = Path(__file__).resolve().parent
root = base / "dist/ParcelV7"
archive = base / "dist/ParcelV7.6.1-Windows-x64.zip"
required = [
    "ParcelV7.exe",
    "_internal/playwright/driver/node.exe",
    "_internal/playwright/driver/package/cli.js",
    "_internal/arrow.svg",
    "_internal/PySide6/plugins/platforms/qwindows.dll",
]
assert all((root / f).is_file() for f in required)
with ZipFile(archive, "w", ZIP_DEFLATED, compresslevel=6) as z:
    for f in root.rglob("*"):
        if not f.is_file():
            continue
        path = f.relative_to(root)
        if path.parts[:2] == ("_internal", "patchright"):
            continue
        if (
            "data" in path.parts[:1]
            or f.suffix in (".sqlite", ".xlsx", ".log")
            or f.name in ("settings.json", "Cookies", "Local State", "Preferences")
        ):
            raise RuntimeError(path)
        z.write(f, "ParcelV7/" + path.as_posix())
    z.writestr(
        "ParcelV7/使用说明.txt",
        (base / "quickstart.txt").read_text("utf-8-sig").encode("utf-8-sig"),
    )
    z.writestr(
        "ParcelV7/功能说明.md",
        (base / "README.md")
        .read_text("utf-8-sig")
        .replace("双击桌面的「亚马逊采集 V7」。", "双击 ParcelV7.exe。")
        .replace(
            "项目使用上一级 .venv 中的 Python 和本机 Chrome",
            "打包版使用内置 Python 和本机 Chrome",
        )
        .replace("data/asin.sqlite", "%LOCALAPPDATA%/ParcelV7/data/asin.sqlite"),
    )
    z.write(
        Path(sys.base_prefix) / "LICENSE.txt", "ParcelV7/_internal/licenses/Python.txt"
    )
    versions = []
    for name in "PySide6-Essentials shiboken6 pywin32 playwright openpyxl et-xmlfile tzdata scrapling lxml greenlet cssselect msgspec frostwork tld w3lib pyee typing-extensions PyInstaller psutil PyYAML".split():
        d = md.distribution(name)
        versions.append(name + " " + d.version)
        for idx, f in enumerate(d.files or ()):
            if f.name.upper().startswith(
                ("LICENSE", "COPYING", "NOTICE")
            ) and f.suffix.lower() in ("", ".txt", ".md", ".rst"):
                file = Path(d.locate_file(f))
                if file.is_file():
                    z.write(
                        file,
                        "ParcelV7/_internal/licenses/"
                        + name
                        + "/"
                        + str(idx)
                        + "-"
                        + f.name,
                    )
    z.writestr("ParcelV7/_internal/licenses/versions.txt", "\n".join(versions))
print(archive, round(archive.stat().st_size / 1048576, 1), "MiB")
