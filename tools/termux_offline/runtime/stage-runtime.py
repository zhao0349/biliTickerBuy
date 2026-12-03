"""Stage the pinned ARM64 Termux libraries used by the offline UI builder."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import csv
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import zipfile


RECIPE = Path(__file__).resolve().parent
PREFIX = Path("data/data/com.termux/files/usr")


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(entry, *, caches, downloads, registry):
    name = entry["file"]
    for cache in caches:
        path = cache / name
        if path.is_file():
            break
    else:
        path = downloads / name
        curl = [
            "curl",
            "--fail",
            "--silent",
            "--show-error",
            "--location",
            "--retry",
            "2",
        ]
        config = ""
        if entry["url"].startswith("https://registry-1.docker.io/"):
            auth_url = f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{registry}:pull"
            token = json.loads(subprocess.check_output([*curl, auth_url]))["token"]
            config = f'header = "Authorization: Bearer {token}"\n'
        subprocess.run(
            [*curl, "--config", "-", "-o", path, entry["url"]],
            input=config,
            text=True,
            check=True,
        )
    if sha256(path) != entry["sha256"]:
        raise ValueError(f"SHA-256 mismatch for {path}")
    return path


def normalize_android_wheel_tags(site):
    """Correct the legacy CPU-only wheel tag in three Termux DEB payloads."""
    old = b"Tag: cp314-cp314-android_aarch64"
    new = b"Tag: cp314-cp314-android_24_arm64_v8a"
    for name in ("numpy", "pandas", "brotli"):
        (metadata,) = site.glob(f"{name}-*.dist-info")
        wheel = metadata / "WHEEL"
        content = wheel.read_bytes()
        if old not in content.splitlines():
            continue
        record = metadata / "RECORD"
        with record.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.reader(stream))
        native = [site / row[0] for row in rows if row[0].endswith(".so")]
        if not native:
            raise ValueError(f"No native modules recorded for {metadata.name}")
        for module in native:
            with module.open("rb") as stream:
                header = stream.read(20)
            # ELF64 little-endian, ET_DYN, EM_AARCH64. The Android NDK note
            # starts with its minimum API level encoded as a uint32 (24).
            notes = subprocess.check_output(
                ["readelf", "--notes", module],
                text=True,
                env={**os.environ, "LC_ALL": "C"},
            )
            if not (
                module.name.endswith(".cpython-314-aarch64-linux-android.so")
                and header[:6] == b"\x7fELF\x02\x01"
                and header[16:20] == b"\x03\x00\xb7\x00"
                and re.search(
                    r"Android\s+0x\w+\s+NT_VERSION[^\n]*\n\s*description data: 18 00 00 00",
                    notes,
                )
            ):
                raise ValueError(
                    f"Cannot assign an Android API 24 ARM64 tag to {module}"
                )
        content = content.replace(old, new)
        digest = (
            base64.urlsafe_b64encode(hashlib.sha256(content).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        (wheel_row,) = (row for row in rows if row[0] == f"{metadata.name}/WHEEL")
        wheel_row[1:] = [f"sha256={digest}", str(len(content))]
        wheel.write_bytes(content)
        with record.open("w", newline="", encoding="utf-8") as stream:
            csv.writer(stream).writerows(rows)


def stage(destination, caches):
    root = destination.resolve()
    if root.exists() and any(root.iterdir()):
        raise ValueError("The build directory must be empty")

    sysroot = root / "rootfs"
    build = root / "build-generic"
    downloads = root / "downloads"
    for directory in (
        sysroot,
        build / "host",
        build / "python-build",
        root / "host",
        downloads,
    ):
        directory.mkdir(parents=True, exist_ok=True)
    lock = json.loads((RECIPE / "sources.lock").read_text(encoding="utf-8"))
    entries = lock["layers"] + lock["ubuntu"] + lock["termux"] + lock["pypi"]
    fetch = partial(
        download,
        caches=caches,
        downloads=downloads,
        registry=lock["registry_repository"],
    )
    with ThreadPoolExecutor(max_workers=5) as pool:
        paths = {
            item["file"]: path
            for item, path in zip(entries, pool.map(fetch, entries), strict=True)
        }

    for layer in lock["layers"]:
        subprocess.run(
            ["tar", "--no-same-owner", "-xf", paths[layer["file"]], "-C", sysroot],
            check=True,
        )
    for package in lock["ubuntu"]:
        target = root / "host" if package["name"] == "qemu-user" else build / "host"
        subprocess.run(["dpkg-deb", "-x", paths[package["file"]], target], check=True)
    if sha256(root / lock["qemu"]["path"]) != lock["qemu"]["sha256"]:
        raise ValueError("The static QEMU binary did not match its lock entry")
    for package in lock["termux"]:
        subprocess.run(["dpkg-deb", "-x", paths[package["file"]], sysroot], check=True)

    site = sysroot / PREFIX / "lib/python3.14/site-packages"
    normalize_android_wheel_tags(site)
    for package in lock["pypi"]:
        path = paths[package["file"]]
        if path.suffix == ".whl":
            target = build / "python-build" if package.get("scope") == "build" else site
            with zipfile.ZipFile(path) as wheel:
                wheel.extractall(target)
        else:
            # Each locked sdist has a single top-level directory with its version.
            target = build / "sources" / package["name"]
            with tarfile.open(path) as source:
                source.extractall(target, filter="data")
            (source_root,) = target.iterdir()
            notices = (
                sysroot
                / PREFIX
                / "share/licenses"
                / f"{package['name']}-{package['version']}"
            )
            for item in source_root.rglob("*"):
                relative = item.relative_to(source_root)
                if item.is_file() and any(
                    part.lower().startswith(("license", "copying", "notice"))
                    for part in relative.parts
                ):
                    dest = notices / relative
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, dest)
            source_root.rename(build / package["name"])
    subprocess.run(["bash", RECIPE / "build-native.sh", root], check=True)
    subprocess.run(["bash", RECIPE / "build-rust-wheels.sh", root], check=True)
    shutil.copyfile(RECIPE.parent / "guest_guard.py", site / "sitecustomize.py")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--cache", type=Path, action="append", default=[])
    args = parser.parse_args()
    stage(args.destination, args.cache)
