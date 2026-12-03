#!/usr/bin/env bash
# Build hf-xet and orjson for the ARM64 Android Python in a stage-runtime.py work directory.
# The host is x86_64 Linux. Rust and its crates stay under the specified directory.
set -euo pipefail

stage=$(realpath "${1:?usage: build-rust-wheels.sh STAGED_RUNTIME_DIRECTORY}")
build="$stage/build-rust"
prefix="$stage/rootfs/data/data/com.termux/files/usr"
host="$stage/build-generic/host"
export LD_LIBRARY_PATH="$host/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export CARGO_HOME="$build/cargo" RUSTUP_HOME="$build/rustup" CARGO_TARGET_DIR="$build/target"
export RUSTUP_TOOLCHAIN=1.96.0 ANDROID_API_LEVEL=24
mkdir -p "$build"/{bin,dist,hosttools,wheels}
cd "$build/dist"

fetch() {
    local url=$1 sha=$2 name=${1##*/}
    if [[ ! -f $name ]] || ! printf '%s  %s\n' "$sha" "$name" | sha256sum --check --status; then
        curl --fail --silent --show-error --location --retry 3 "$url" --output "$name.part"
        printf '%s  %s\n' "$sha" "$name.part" | sha256sum --check --status
        mv "$name.part" "$name"
    fi
}

pypi=https://files.pythonhosted.org/packages
fetch "$pypi/4b/2d/57fd21d84d93efb4bd0b962383790e19dd1bc053501b4264c97903b4e83e/hf_xet-1.5.1.tar.gz" \
    51ef4500dab3764b41135ee1381a4b62ce56fc54d4c92b719b59e597d6df5bf6
fetch "$pypi/7e/0c/964746fcafbd16f8ff53219ad9f6b412b34f345c75f384ad434ceaadb538/orjson-3.11.9.tar.gz" \
    4fef17e1f8722c11587a6ef18e35902450221da0028e65dbaaa543619e68e48f
cmake_wheel=cmake-3.31.10-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl
fetch "$pypi/f4/2e/cefc60143950ca1a8dda26d4c8484e6fc406db16e7ca098ebae549de35f9/$cmake_wheel" \
    2f766bb46367e5e0559fa33184653754bce044583a06014dcaebf8e6dff8a1f1
maturin_wheel=maturin-1.12.4-py3-none-manylinux_2_12_x86_64.manylinux2010_x86_64.musllinux_1_1_x86_64.whl
fetch "$pypi/e3/9a/a6e358a18815ab090ef55187da0066df01a955c7c44a61fb83b127055f23/$maturin_wheel" \
    88e09e6c386b08974fab0c7e4c07d7c7c50a0ba63095d31e930d80568488e1be
fetch https://static.rust-lang.org/rustup/archive/1.29.3/x86_64-unknown-linux-gnu/rustup-init \
    b1c8cb14e30889e7e2999e6b69e62d9e9b9ffc0f4df8180564d306d9680e6c55
chmod +x rustup-init
if [[ ! -x "$CARGO_HOME/bin/rustup" ]]; then
    ./rustup-init -y --no-modify-path --profile minimal --default-toolchain "$RUSTUP_TOOLCHAIN" --target aarch64-linux-android
else
    "$CARGO_HOME/bin/rustup" toolchain install "$RUSTUP_TOOLCHAIN" --no-self-update --profile minimal --target aarch64-linux-android
fi
python3 -m zipfile -e "$cmake_wheel" "$build/hosttools/cmake"
python3 -m zipfile -e "$maturin_wheel" "$build/hosttools/maturin"
cmake_bin="$build/hosttools/cmake/cmake/data/bin"
maturin="$build/hosttools/maturin/maturin-1.12.4.data/scripts/maturin"
chmod +x "$cmake_bin"/* "$maturin"

# Android sysroot and Clang 21 are supplied by stage-runtime.py.
export XET_CLANG_HOST="$host" XET_PREFIX="$prefix" XET_SYSTEM_LIB="$stage/rootfs/system/lib64"
export CC_aarch64_linux_android="$build/bin/aarch64-linux-android24-clang"
export CXX_aarch64_linux_android="$CC_aarch64_linux_android++"
cat >"$CC_aarch64_linux_android" <<'WRAPPER'
#!/usr/bin/env bash
set -eu
clang=clang-21
includes=()
if [[ $0 == *++ ]]; then
    clang=clang++-21
    includes+=("-I$XET_PREFIX/include/c++/v1")
fi
exec "$XET_CLANG_HOST/usr/bin/$clang" --target=aarch64-linux-android24 --sysroot="$XET_PREFIX" \
    -Qunused-arguments -isystem "$XET_CLANG_HOST/usr/lib/llvm-21/lib/clang/21/include" \
    -resource-dir="$XET_PREFIX/lib/clang/21" -B"$XET_PREFIX/lib" \
    -I"$XET_PREFIX/include" -I"$XET_PREFIX/include/aarch64-linux-android" "${includes[@]}" \
    -fuse-ld="$XET_CLANG_HOST/usr/bin/ld.lld-21" -L"$XET_PREFIX/lib" -L"$XET_SYSTEM_LIB" \
    -Wl,-z,max-page-size=16384 "$@"
WRAPPER
chmod +x "$CC_aarch64_linux_android"
ln -sf "$(basename "$CC_aarch64_linux_android")" "$CXX_aarch64_linux_android"
export AR_aarch64_linux_android=/usr/bin/ar RANLIB_aarch64_linux_android=/usr/bin/ranlib
export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$CC_aarch64_linux_android"
export PYO3_CROSS=1 PYO3_CROSS_PYTHON_VERSION=3.14 PYO3_CROSS_LIB_DIR="$prefix/lib"
export OPENSSL_LIB_DIR="$prefix/lib" OPENSSL_INCLUDE_DIR="$prefix/include" OPENSSL_NO_VENDOR=1
export CARGO_BUILD_JOBS=${CARGO_BUILD_JOBS:-5}
export CARGO_PROFILE_RELEASE_OPT_LEVEL=1 CARGO_PROFILE_RELEASE_LTO=false CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
export PATH="$cmake_bin:$CARGO_HOME/bin:$PATH"
build_wheel() {
    local source=$1 tag=$2
    tar xf "$build/dist/$source.tar.gz" -C "$build"
    cd "$build/$source"
    "$maturin" build --release --locked --target aarch64-linux-android --compatibility off --out "$build/wheels"
    python3 -m zipfile -e "$build/wheels/$source-$tag-android_24_arm64_v8a.whl" "$prefix/lib/python3.14/site-packages"
}

build_wheel hf_xet-1.5.1 cp37-abi3
build_wheel orjson-3.11.9 cp314-cp314
