#!/bin/sh
set -eu

fail() {
    printf 'bloodcg installer: %s\n' "$*" >&2
    exit 1
}

case "$(uname -s):$(uname -m)" in
    Darwin:arm64) platform=macos-arm64 ;;
    Linux:aarch64|Linux:arm64) platform=linux-arm64 ;;
    Linux:x86_64) platform=linux-x86_64 ;;
    *) fail 'Unsupported platform. See the source build instructions in the README.' ;;
esac

if command -v sha256sum >/dev/null 2>&1; then
    verify() { sha256sum -c "$1"; }
elif command -v shasum >/dev/null 2>&1; then
    verify() { shasum -a 256 -c "$1"; }
else
    fail 'Install sha256sum or shasum to verify the download.'
fi

bin_dir=${BLOODCG_INSTALL_DIR:-"$HOME/.local/bin"}
mkdir -p "$bin_dir"
requested_dir=$bin_dir
bin_dir=$(cd "$bin_dir" && pwd -P)
[ ! -d "$bin_dir/bloodcg" ] || fail "$bin_dir/bloodcg is a directory."

stage=$(mktemp -d "$bin_dir/.bloodcg.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
trap 'exit 1' HUP INT TERM

asset=bloodcg-$platform
url=https://github.com/skyvis-my/bloodcg/releases/latest/download
curl -fsSL --retry 2 "$url/$asset" -o "$stage/$asset" ||
    fail "Could not download $asset. Check https://github.com/skyvis-my/bloodcg/releases or build from source."
curl -fsSL --retry 2 "$url/$asset.sha256" -o "$stage/$asset.sha256" ||
    fail "Could not download the checksum for $asset."
(cd "$stage" && verify "$asset.sha256") || fail 'Checksum verification failed.'

chmod 755 "$stage/$asset"
mv -f "$stage/$asset" "$bin_dir/bloodcg"
printf 'Installed %s/bloodcg\n' "$bin_dir"
case ":${PATH:-}:" in
    *":$bin_dir:"*|*":$requested_dir:"*) printf 'Run bloodcg index . from your project directory.\n' ;;
    *)
        printf 'Run "%s/bloodcg" index . from your project directory.\n' "$bin_dir"
        printf 'Add this directory to your shell PATH to run bloodcg by name.\n'
        ;;
esac
