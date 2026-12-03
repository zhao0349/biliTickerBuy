"""Installed as sitecustomize in the bundled interpreter, before application imports."""

import os
from pathlib import Path
import socket
import sys


def check_namespace():
    interfaces = {name for _, name in socket.if_nameindex()}
    status = dict(
        line.split(":", 1)
        for line in Path("/proc/self/status").read_text().splitlines()
    )
    caps = ("CapEff", "CapPrm", "CapInh", "CapBnd", "CapAmb")
    if interfaces != {"lo"} or os.geteuid() == 0:
        raise RuntimeError(
            "a private loopback namespace and an unprivileged user are required"
        )
    if any(int(status[key], 16) for key in caps) or int(status["NoNewPrivs"]) != 1:
        raise RuntimeError("capabilities must be dropped and no_new_privs must be set")
    if sys.platform != "android" or os.uname().machine != "aarch64":
        raise RuntimeError("the guest interpreter must be ARM64 Termux Python")


try:
    check_namespace()
except Exception as error:
    # Python normally prints sitecustomize errors and continues to user code.
    try:
        os.write(2, f"Offline UI: {error}. Use run.sh.\n".encode())
    finally:
        os._exit(78)
