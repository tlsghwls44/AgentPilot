"""Build or verify a local Windows x64 bundle. No signing, upload or installation."""

import argparse
import hashlib
import json
import os
import platform
import re
import stat
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
EXE = "AgentPilot.exe"
GUIDE = "QUICKSTART.ko.md"
SUMS = "SHA256SUMS.txt"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
if not re.fullmatch(r"[0-9][a-zA-Z0-9.]*", VERSION):
    raise ValueError("Unsafe version")
ARCHIVE = f"AgentPilot-{VERSION}-windows-x64.zip"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def safe(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    else:
        require(
            not stat.S_ISLNK(info.st_mode)
            and not (
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ),
            "Linked output path",
        )
        require(
            path.is_dir() or (path.is_file() and info.st_nlink == 1), "Unexpected file type"
        )
    return path


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def sums(files):
    return "".join(f"{checksum(data)}  {name}\n" for name, data in files.items()).encode(
        "ascii"
    )


def contents(directory):
    exe = safe(safe(directory) / EXE).read_bytes()
    offset = int.from_bytes(exe[60:64], "little")
    require(
        exe.startswith(b"MZ")
        and offset >= 64
        and exe[offset : offset + 6] == b"PE\0\0\x64\x86",
        "Expected Windows x64 executable",
    )
    guide = (ROOT / "docs" / GUIDE).read_bytes()
    require(guide.decode("utf-8").strip(), "Empty quickstart")
    payload = {EXE: exe, GUIDE: guide}
    return {**payload, SUMS: sums(payload)}


def package(directory):
    # Never enumerate dist or the checkout to collect release files.
    payload = contents(directory)
    archive = safe(directory / ARCHIVE)
    with ZipFile(archive, "x") as bundle:
        for name, data in payload.items():
            entry = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 0
            entry.external_attr = 0x20
            bundle.writestr(entry, data, compress_type=ZIP_DEFLATED)
    safe(directory / SUMS).write_bytes(sums({EXE: payload[EXE], ARCHIVE: archive.read_bytes()}))


def verify(directory):
    payload = contents(directory)
    archive = safe(directory / ARCHIVE)
    files = {EXE: payload[EXE], ARCHIVE: archive.read_bytes()}
    require(
        safe(directory / SUMS).read_bytes() == sums(files), "Distribution checksum mismatch"
    )
    with ZipFile(archive) as bundle:
        require(bundle.namelist() == list(payload), "Unexpected ZIP entries")
        for info in bundle.infolist():
            data = payload[info.filename]
            require(
                info.file_size == len(data)
                and info.create_system == 0
                and info.external_attr == 0x20
                and not info.flag_bits & 1
                and bundle.read(info) == data,
                "ZIP content mismatch",
            )
    return {
        "version": VERSION,
        "platform": "windows-x64",
        "entries": list(payload),
        "artifacts": [
            {"name": name, "bytes": len(data), "sha256": checksum(data)}
            for name, data in files.items()
        ],
    }


def build():
    require(sys.platform == "win32" and platform.machine() == "AMD64", "Requires Windows x64")
    safe(DIST).mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DIST, prefix="portable-") as tmp:
        stage = Path(tmp)
        env = {
            key: os.environ[key]
            for key in (
                "SYSTEMROOT",
                "WINDIR",
                "SYSTEMDRIVE",
                "PATH",
                "TEMP",
                "TMP",
                "COMSPEC",
                "PATHEXT",
                "PROCESSOR_ARCHITECTURE",
            )
            if key in os.environ
        }
        env["PYINSTALLER_CONFIG_DIR"] = str(stage / "cache")
        env.update(
            USERPROFILE=str(stage), HOME=str(stage), LOCALAPPDATA=str(stage), APPDATA=str(stage)
        )
        subprocess.run(
            [
                sys.executable,
                "-IB",
                "-m",
                "PyInstaller",
                "--clean",
                "--log-level",
                "WARN",
                "--onefile",
                "--name",
                "AgentPilot",
                "--specpath",
                str(stage / "spec"),
                "--workpath",
                str(stage / "work"),
                "--distpath",
                str(stage),
                str(ROOT / "src/agentpilot/__main__.py"),
            ],
            cwd=ROOT,
            env=env,
            check=True,
        )
        package(stage)
        verify(stage)
        targets = [safe(DIST / name) for name in (EXE, ARCHIVE, SUMS)]
        for path in targets:
            os.replace(stage / path.name, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build", "verify"])
    args = parser.parse_args()
    try:
        if args.action == "build":
            build()
        print(json.dumps(verify(DIST), indent=2))
    except (BadZipFile, OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Portable {args.action} failed: {exc}\n")


if __name__ == "__main__":
    main()
