#!/usr/bin/env bash
set -euo pipefail

die() { printf '%s\n' "$*" >&2; exit 1; }

# Map namespace root back to an ordinary UID before exec. The guest cannot see
# the host Python, this helper or the browser's /proc.
run_unprivileged() {
    exec python3 -I -S - "$@" <<'PY'
import ctypes
import os
import sys

guest, work, browser, mode, uid, gid = sys.argv[1:]
libc = ctypes.CDLL(None, use_errno=True)

def checked(result):
    if result == -1:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))

last_cap = int(open("/proc/sys/kernel/cap_last_cap").read())
checked(libc.unshare(0x10000000))  # CLONE_NEWUSER
for name, value in (("setgroups", "deny"), ("uid_map", f"{uid} 0 1"), ("gid_map", f"{gid} 0 1")):
    with open("/proc/self/" + name, "w") as mapping:
        mapping.write(value)
assert os.getuid() == int(uid) != 0 and os.getgid() == int(gid)

if guest:
    os.chroot(guest)
    os.chdir("/app")
    prefix = "/data/data/com.termux/files/usr"
    python = prefix + "/bin/python3"
    cmd = (["/offline-qemu", python] if os.path.isfile("/offline-qemu") else [python]) + ["/app/offline_ui.py"]
    env = dict(PATH=prefix + "/bin", PREFIX=prefix, HOME="/app", TMPDIR="/tmp",
               ANDROID_ROOT="/system", ANDROID_DATA="/data", LD_LIBRARY_PATH=prefix + "/lib:/system/lib64",
               PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1", GRADIO_ANALYTICS_ENABLED="False",
               OPENBLAS_NUM_THREADS="1", BROWSER="/bin/false", LANG="C.UTF-8")
else:
    os.chdir(work)
    env = dict(PATH="/usr/local/bin:/usr/bin:/bin", HOME=work, TMPDIR=work, LANG="C.UTF-8")
    cmd = [browser, "--no-first-run", "--disable-background-networking", "--no-proxy-server",
           "--host-resolver-rules=MAP * 127.0.0.1, EXCLUDE localhost",
           "--disable-dev-shm-usage", "--user-data-dir=" + work + "/profile"]
    address = "http://127.0.0.1:7860/"
    if mode == "--check":
        cmd = ["/usr/bin/timeout", "--kill-after=2", "70", sys.executable, "-I", "-S",
               work + "/check_browser.py", address, *cmd]
    else:
        for key in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XAUTHORITY"):
            if key in os.environ:
                env[key] = os.environ[key]
        xauth = os.path.expanduser("~/.Xauthority")
        if "DISPLAY" in env and "XAUTHORITY" not in env and os.path.isfile(xauth):
            env["XAUTHORITY"] = xauth
        cmd += ["--app=" + address]

for cap in range(last_cap + 1):
    checked(libc.prctl(24, cap, 0, 0, 0))  # PR_CAPBSET_DROP
checked(libc.prctl(38, 1, 0, 0, 0))  # PR_SET_NO_NEW_PRIVS
os.closerange(3, os.sysconf("SC_OPEN_MAX"))
os.execve(cmd[0], cmd, env)
PY
}

guest_process() {
    # A separate PID namespace keeps the guest's procfs free of host processes.
    mount -t proc -o nosuid,nodev,noexec proc "$1/proc"
    run_unprivileged "$@"
}

isolated_session() {
    work=$1 browser=$2 mode=$3 uid=$4 gid=$5
    guest="$work/guest"
    ip link set lo up
    [[ $(ip -o link show | awk -F': ' '{print $2}') == lo ]] || die "隔离环境中存在额外网络接口。"
    [[ -z $(ip route show default) && -z $(ip -6 route show default) ]] || die "隔离环境存在默认路由。"
    mount -t tmpfs -o nosuid,noexec,mode=755 tmpfs "$guest/dev"
    for device in null random urandom; do
        touch "$guest/dev/$device"
        mount --bind "/dev/$device" "$guest/dev/$device"
    done
    unshare --mount --pid --fork --kill-child=KILL --propagation private \
        bash -euo pipefail -c "$(declare -f run_unprivileged guest_process); guest_process \"\$@\"" \
        guest "$guest" "$work" "$browser" "$mode" "$uid" "$gid" >"$work/app.log" 2>&1 &
    app=$!
    trap 'exit 130' INT TERM HUP
    deadline=$((SECONDS + 600))
    while :; do
        kill -0 "$app" 2>/dev/null || { cat "$work/app.log" >&2; die "离线页面启动失败。"; }
        if [[ -f $guest/app/.ui-ready ]]; then break; fi
        if ((SECONDS >= deadline)); then tail -30 "$work/app.log" >&2; die "等待离线页面超时。"; fi
        sleep 1
    done
    if [[ $mode == --check ]]; then
        run_unprivileged "" "$work" "$browser" "$mode" "$uid" "$gid" &
        if wait "$!"; then exit 0; fi
        tail -c 3600 "$work/app.log" | tail -12 >&2
        exit 1
    fi
    run_unprivileged "" "$work" "$browser" "$mode" "$uid" "$gid" &
    browser_pid=$!
    if wait -n "$app" "$browser_pid"; then return 0; fi
    tail -c 3600 "$work/app.log" | tail -12 >&2
    return 1
}

[[ $# == 0 || ( $# == 1 && $1 == --check ) ]] || die "用法：bash run.sh [--check]"
(( EUID != 0 )) || die "请以普通 Linux 用户运行，无需 sudo。"
uid=$(id -u)
gid=$(id -g)
script=$(realpath -- "$0")
archive="$(dirname -- "$script")/rootfs.tar.gz"
[[ -f $archive ]] || die "缺少与 run.sh 同目录的 rootfs.tar.gz。"
browser=$(command -v google-chrome || command -v chromium || command -v chromium-browser) || die "需要 Linux 版 Google Chrome 或 Chromium。"
case $(uname -m) in
    x86_64) qemu=$(command -v qemu-aarch64-static || command -v qemu-aarch64) || die "需要静态 qemu-aarch64。"
            headers=$(LC_ALL=C readelf -l "$qemu") || die "无法读取 QEMU 的 ELF 格式。"
            [[ $headers != *INTERP* ]] || die "请使用静态链接的 qemu-aarch64。" ;;
    aarch64|arm64) qemu= ;;
    *) die "需要 x86_64 或 ARM64 Linux。" ;;
esac
work=$(mktemp -d)
session_pid=
cleanup() {
    if [[ -n $session_pid ]]; then
        kill "$session_pid" 2>/dev/null || :
        wait "$session_pid" 2>/dev/null || :
    fi
    rm -rf -- "$work"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
if [[ ${1:-} == --check ]]; then
    cp -- "$(dirname -- "$script")/check_browser.py" "$work/check_browser.py"
fi
mkdir "$work/guest"
# data_filter rejects paths outside the temporary tree. Android's absolute
# symlinks point into the guest and can be represented relative to that tree.
python3 -I - "$archive" "$work/guest" <<'PY'
import os
from pathlib import Path
import posixpath
import sys
import tarfile

def guest_file(member, destination):
    if member.issym() and member.linkname.startswith("/"):
        member = member.replace(linkname=posixpath.relpath(posixpath.normpath(member.linkname).lstrip("/") or ".",
                                                          posixpath.dirname(member.name) or "."))
    return tarfile.data_filter(member, destination)

with tarfile.open(sys.argv[1], "r:gz") as archive:
    archive.extractall(sys.argv[2], filter=guest_file)
root = Path(sys.argv[2])
for name in ("dev", "proc", "tmp", "app"):
    folder = root / name
    if folder.is_symlink():
        sys.exit(f"无效的根文件系统目录：{name}")
    folder.mkdir(exist_ok=True)
if not (root / "app/offline_ui.py").is_file():
    sys.exit("根文件系统缺少 /app/offline_ui.py")
qemu = root / "offline-qemu"
if os.path.lexists(qemu):
    sys.exit("根文件系统包含保留文件 /offline-qemu")
PY
if [[ -n $qemu ]]; then install -m 755 -- "$qemu" "$work/guest/offline-qemu"; fi
unshare --user --map-root-user --net --ipc --mount --pid --fork --kill-child=KILL \
    --mount-proc --propagation private bash -euo pipefail \
    -c "$(declare -f die run_unprivileged guest_process isolated_session); isolated_session \"\$@\"" \
    session "$work" "$browser" "${1:-}" "$uid" "$gid" &
session_pid=$!
wait "$session_pid"
session_pid=
