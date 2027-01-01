#!/usr/bin/env bash
# Builds the bloodcg results page: one shared page.wasm, then the static site.
#   ./build.sh [out_dir] [dataset] [base_path]
# Defaults: target/site-dist, ../docs/data/results.json, /bloodcg
# Never set BLOOD_STD_STORE=0 here: blood-web has no local std/ and needs the sealed store.
set -euo pipefail

BLOOD="${BLOOD:-$HOME/.blood/toolchains/v0.0.29/blood}"
BLOOD_WEB_REV="3f1b2592314d5529a44578bd515bc5dcc8f164f1"
BLOOD_WEB_URL="https://github.com/anomalyco/blood-web"

OUT_DIR="${1:-target/site-dist}"
DATASET="${2:-../docs/data/results.json}"
BASE_PATH="${3:-/bloodcg}"

cd "$(dirname "$0")"
command -v git >/dev/null || { echo "build.sh: git is required" >&2; exit 1; }
[ -x "$BLOOD" ] || { echo "build.sh: no blood at $BLOOD (set BLOOD=...)" >&2; exit 1; }

# 1. Pin the web framework into the ignored .blood-web/ checkout.
if [ ! -d .blood-web/.git ]; then
  rm -rf .blood-web
  git clone --quiet "$BLOOD_WEB_URL" .blood-web
fi
if [ "$(git -C .blood-web rev-parse HEAD)" != "$BLOOD_WEB_REV" ]; then
  git -C .blood-web fetch --quiet origin "$BLOOD_WEB_REV"
  git -C .blood-web checkout --quiet "$BLOOD_WEB_REV"
fi
echo "blood-web @ $(git -C .blood-web rev-parse --short HEAD)"

# 2. Runtime JS: minify with bun when present, otherwise ship the readable source.
if [ ! -f .blood-web/js/blood-dom.min.js ]; then
  if command -v bun >/dev/null; then
    (cd .blood-web && bun build js/blood-dom.js --minify --outfile js/blood-dom.min.js >/dev/null)
  else
    cp .blood-web/js/blood-dom.js .blood-web/js/blood-dom.min.js
  fi
fi

mkdir -p target
# Content-hashed assets are never overwritten in place, so clear them or stale copies accumulate.
rm -rf "$OUT_DIR/assets"
# 3. All islands share one zero-import wasm32 module.
"$BLOOD" build cg_app.root -o target/page.wasm \
  --emit cdylib --target wasm32-unknown-unknown --opt z
# 4. Native builder: SSRs every island with the island's own draw.
"$BLOOD" build cg_site.main -o target/site-build
"./target/site-build" "$OUT_DIR" "$DATASET" "$BASE_PATH"

ls -l target/page.wasm "$OUT_DIR"
