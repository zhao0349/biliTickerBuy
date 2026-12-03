#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C

recipe=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$1" && pwd)
build="$root/build-generic"
prefix="$root/rootfs/data/data/com.termux/files/usr"
site="$prefix/lib/python3.14/site-packages"
host="$build/host"
clang="$host/usr/bin/clang-21"
linker="$host/usr/bin/ld.lld-21"
builtins="$prefix/lib/clang/21/lib/linux/libclang_rt.builtins-aarch64-android.a"
suffix=cpython-314-aarch64-linux-android.so

cd "$build"
cp -R pyyaml/lib/{yaml,PyYAML.egg-info} markupsafe/src/{markupsafe,MarkupSafe.egg-info} "$site/"
cp -R cffi/src/{cffi,cffi.egg-info} audioop-lts/{audioop,audioop_lts.egg-info} "$site/"
cp -R zstandard/{zstandard,zstandard.egg-info} "$site/"

export PATH="$host/usr/bin:$host/usr/lib/llvm-21/bin:$PATH"
export LD_LIBRARY_PATH="$host/usr/lib/x86_64-linux-gnu"
flags=(
    --target=aarch64-linux-android24 "--sysroot=$prefix" "-fuse-ld=$linker"
    -I"$prefix/include" -I"$prefix/include/aarch64-linux-android" -I"$prefix/include/python3.14"
    -shared -fPIC -O2 -nostdlib -Wl,-z,max-page-size=16384
    -L"$prefix/lib" -L"$root/rootfs/system/lib64"
)
"$clang" "${flags[@]}" -DPy_LIMITED_API=0x030D0000 audioop-lts/audioop/_audioop.c \
    -o "$site/audioop/_audioop.abi3.so" -lpython3.14 -lc -lm
"$clang" "${flags[@]}" -DFFI_BUILDING=1 -DUSE__THREAD -DHAVE_SYNC_SYNCHRONIZE cffi/src/c/_cffi_backend.c \
    -o "$site/_cffi_backend.$suffix" -lffi -lpython3.14 -lc -ldl -lm "$builtins"
# The single-file build uses the matching zstd headers shipped with this sdist.
"$clang" -I"$build/zstandard/c-ext" -I"$build/zstandard/zstd" "${flags[@]}" \
    -DZSTD_SINGLE_FILE -DZSTDLIB_VISIBLE= -DZDICTLIB_VISIBLE= -DZSTDERRORLIB_VISIBLE= -fvisibility=hidden \
    zstandard/c-ext/backend_c.c -o "$site/zstandard/backend_c.$suffix" \
    -Wl,--no-as-needed -lpython3.14 -lc -lm -ldl "$builtins"

# Pillow's upstream setuptools build probes image libraries with pkg-config.
export PYTHONPATH="$build/python-build" MAX_CONCURRENCY=4
export PKG_CONFIG_LIBDIR="$prefix/lib/pkgconfig" PKG_CONFIG_SYSROOT_DIR="$root/rootfs"
export ANDROID_CC="$clang" ANDROID_BUILTINS="$builtins"
export CC="python3 '$recipe/target-clang.py' --target=aarch64-linux-android24 --sysroot='$prefix'"
export CXX="$CC --driver-mode=g++ -I'$prefix/include/c++/v1'"
export CFLAGS="-O2 -fPIC -I$prefix/include -I$prefix/include/aarch64-linux-android -I$prefix/include/python3.14"
export LDFLAGS="-fuse-ld=$linker -nostdlib -Wl,-z,max-page-size=16384 -L$prefix/lib -L$root/rootfs/system/lib64"
export LDSHARED="$CC -shared $LDFLAGS" LIBRARY_PATH="$prefix/lib"
export _PYTHON_HOST_PLATFORM=linux-aarch64
cd "$build/pillow"
python3 setup.py build_clib build_ext --disable-platform-guessing --enable-jpeg --enable-zlib \
    --parallel "$MAX_CONCURRENCY" --build-lib "$build/pillow-ext" >"$build/pillow-build.log" 2>&1 || {
    tail -n 25 "$build/pillow-build.log" >&2
    exit 1
}

cp -R src/{PIL,pillow.egg-info} "$site/"
for extension in "$build"/pillow-ext/PIL/*.so; do
    # setuptools names extensions after the build host. Check the ELF before publishing its Android suffix.
    headers=$(readelf -h "$extension")
    [[ $headers == *"Machine:"*"AArch64"* ]]
    name=$(basename "$extension" .cpython-314-x86_64-linux-gnu.so)
    cp "$extension" "$site/PIL/$name.$suffix"
done
