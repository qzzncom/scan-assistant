# Source from the project root. A project-local rustup takes precedence,
# without modifying the login shell or the user's default toolchain.
if [[ -x "$PWD/.build/cargo/bin/cargo" && -d "$PWD/.build/rustup" ]]; then
    export CARGO_HOME="$PWD/.build/cargo" RUSTUP_HOME="$PWD/.build/rustup"
    export PATH="$CARGO_HOME/bin:$PATH"
elif ! command -v cargo >/dev/null && [[ -x "$HOME/.cargo/bin/cargo" ]]; then
    export PATH="$HOME/.cargo/bin:$PATH"
fi
if ! command -v cargo >/dev/null; then
    echo "需要 Apple 芯片版 Rust 1.97 或更新版本，请通过 rustup 安装。" >&2
    return 1
fi
export MACOSX_DEPLOYMENT_TARGET=14.0
export CARGO_TARGET_DIR="$PWD/target"
