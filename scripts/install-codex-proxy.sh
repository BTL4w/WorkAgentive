#!/usr/bin/env bash
# Pinned development build for Linux x86-64 (glibc). Never import CLI credentials here.
set -euo pipefail
umask 077
revision=e95c070bb79b884c445e513ded6d43043e6a1dd2
prefix="$HOME/.local/share/workagentive/codex-proxy"
target="$prefix/${revision:0:7}"

verify() {
    test -f dist/routes/chat.js && node -e '
        if (typeof require("./native/index.js").httpPostStream !== "function") process.exit(1)
        new (require("better-sqlite3"))(":memory:").close()
    '
}

if [[ -d "$target" ]]; then
    cd "$target"
    verify || { echo "Incomplete build. Move $target aside before reinstalling." >&2; exit 1; }
    echo "Codex Proxy already installed in $target"
    exit
fi

[[ "$(uname -sm)" == "Linux x86_64" ]] && getconf GNU_LIBC_VERSION >/dev/null ||
    { echo "This installer requires Linux x86-64 with glibc." >&2; exit 1; }
for tool in node npm git cargo cc; do
    command -v "$tool" >/dev/null || { echo "Missing build dependency: $tool" >&2; exit 1; }
done
mkdir -p "$prefix"
stage=$(mktemp -d "$prefix/build.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
cd "$stage"
git init -q
git fetch --depth=1 https://github.com/icebear0828/codex-proxy.git "$revision"
git checkout --quiet --detach "$revision"
npm ci --workspaces=false --ignore-scripts --no-audit --no-fund
npm rebuild better-sqlite3
node_modules/.bin/tsc
(cd native && cargo build --release --locked)
cp native/target/release/libcodex_tls.so native/codex-tls.linux-x64-gnu.node
verify
rm -rf native/target .git
mv -T "$stage" "$target"
echo "Installed Codex Proxy in $target"
