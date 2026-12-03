"""Pack a clean ARM64 Termux runtime and the application's tracked sources for offline use."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen
import zipfile


TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[1]
SITE = "data/data/com.termux/files/usr/lib/python3.14/site-packages"
PREFIX = "data/data/com.termux/files/usr"
APP_FILES = (
    "main.py",
    "app_update.py",
    "app_version.py",
    "__init__.py",
    "pyproject.toml",
    "app_cmd",
    "assets",
    "cptoken",
    "interface",
    "tab",
    "task",
    "util",
    "LICENSE",
)


def runtime_filter(entry):
    parts = Path(entry.name).parts
    if entry.name == f"{SITE}/sitecustomize.py":
        return None
    if entry.name.startswith(
        (f"{PREFIX}/include/", f"{PREFIX}/lib/clang/", f"{PREFIX}/var/cache/")
    ):
        return None
    if "__pycache__" in parts or entry.name.endswith((".pyc", ".pyo")):
        return None
    if not (entry.isdir() or entry.isfile() or entry.issym() or entry.islnk()):
        return None
    entry.mode &= 0o777
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = ""
    return entry


def add_sources(archive):
    filenames = (
        subprocess.check_output(
            ["git", "-C", str(REPO), "ls-files", "-z", "--", *APP_FILES]
        )
        .decode()
        .split("\0")
    )
    for name in filter(None, filenames):
        # Use repository bytes even on checkouts with Windows line endings.
        content = subprocess.check_output(
            ["git", "-C", str(REPO), "show", f"HEAD:{name}"]
        )
        entry = tarfile.TarInfo("app/" + name)
        entry.mode = 0o644
        entry.size = len(content)
        archive.addfile(entry, io.BytesIO(content))


def unpack_wheels(directory, cache):
    entries = json.loads((TOOLS / "wheels.lock").read_text(encoding="utf-8"))

    def fetch(item):
        filename = item["filename"]
        cached = cache / filename if cache else None
        if cached and cached.is_file():
            data = cached.read_bytes()
        else:
            with urlopen(item["url"], timeout=120) as response:
                data = response.read()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError(f"Invalid wheel checksum for {filename}")
        return data

    with ThreadPoolExecutor(max_workers=6) as pool:
        for data in pool.map(fetch, entries):
            with zipfile.ZipFile(io.BytesIO(data)) as wheel:
                wheel.extractall(directory)


def build(rootfs, packages, destination):
    if not (rootfs / SITE).is_dir():
        raise SystemExit("Missing the ARM64 Termux Python 3.14 runtime")
    if (rootfs / "app").exists():
        raise SystemExit("Use a clean runtime without an existing /app")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temporary:
        work = Path(temporary)
        bundle = work / "rootfs.tar.gz"
        with tarfile.open(bundle, "w:gz", compresslevel=3) as archive:
            for name in (PREFIX, "system", "etc"):
                archive.add(rootfs / name, arcname=name, filter=runtime_filter)
            for directory in ("proc", "dev", "tmp", "app"):
                entry = tarfile.TarInfo(directory)
                entry.type = tarfile.DIRTYPE
                entry.mode = 0o755
                archive.addfile(entry)
            for path in sorted(packages.iterdir()):
                archive.add(path, arcname=f"{SITE}/{path.name}", filter=runtime_filter)
            add_sources(archive)
            archive.add(TOOLS / "guest_guard.py", arcname=f"{SITE}/sitecustomize.py")
            archive.add(TOOLS / "offline_ui.py", arcname="app/offline_ui.py")
        zipped = work / "bundle.zip"
        with zipfile.ZipFile(zipped, "w") as result:
            result.write(bundle, "termux-offline/rootfs.tar.gz")
            entry = zipfile.ZipInfo("termux-offline/run.sh")
            entry.create_system = 3
            entry.external_attr = 0o100755 << 16
            result.writestr(entry, (TOOLS / "run.sh").read_text(encoding="utf-8"))
            result.write(TOOLS / "check_browser.py", "termux-offline/check_browser.py")
            result.write(TOOLS / "README.md", "termux-offline/README.md")
        os.replace(zipped, destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rootfs", type=Path, help="Reuse the prepared, clean Termux runtime"
    )
    parser.add_argument(
        "--wheel-cache", type=Path, help="Read matching wheel files from this directory"
    )
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as temporary:
        work = Path(temporary)
        rootfs = args.rootfs
        if rootfs is None:
            subprocess.run(
                [sys.executable, TOOLS / "runtime/stage-runtime.py", work / "runtime"],
                check=True,
            )
            rootfs = work / "runtime/rootfs"
        packages = work / "packages"
        packages.mkdir()
        unpack_wheels(packages, args.wheel_cache)
        build(rootfs, packages, args.output.resolve())
