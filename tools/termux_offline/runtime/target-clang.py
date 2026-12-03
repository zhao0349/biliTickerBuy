#!/usr/bin/env python3
"""Keep setuptools' host include paths out of Pillow's Android build."""

import os
import sys


def main():
    host_paths = ("-I/usr/", "-L/usr/lib", "-L/usr/local/lib", "-Wl,-rpath,/usr/")
    args = [arg for arg in sys.argv[1:] if not arg.startswith(host_paths)]
    if "-shared" in args and "-c" not in args:
        # Bionic requires native Python modules to link libpython explicitly.
        args.extend(
            [
                "-Wl,--no-as-needed",
                "-lpython3.14",
                "-lc",
                "-lm",
                "-ldl",
                os.environ["ANDROID_BUILTINS"],
            ]
        )
    clang = os.environ["ANDROID_CC"]
    os.execv(clang, [clang, *args])


if __name__ == "__main__":
    main()
