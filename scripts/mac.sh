#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../apps/desktop"
[[ $(uname -s) == Darwin ]] || { echo 'Build on macOS' >&2; exit 1; }
arch=$(node -p 'process.arch')
version=$(python3 -c 'import tomllib; print(tomllib.load(open("../../pyproject.toml","rb"))["project"]["version"])')
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
uv python install 3.12 --no-bin --install-dir "$PWD/runtime"
runtime=$(find runtime -maxdepth 1 -type d -name 'cpython-3.12.*-macos-*-none' | sort -V | tail -1)
test -n "$runtime"
cp -R "$runtime" "$stage/python"
uv build --wheel --out-dir "$stage/wheels" ../..
uv pip install --python "$stage/python/bin/python3.12" --break-system-packages --link-mode copy "$stage"/wheels/*.whl
cmp ../../src/lintel_harness/watch/static/app.js "$stage/python/lib/python3.12/site-packages/lintel_harness/watch/static/app.js"
mkdir "$stage/app"
cp -R src assets package.json "$stage/app/"
electron=$(node -p 'require("./package.json").devDependencies.electron')
pnpm exec electron-packager "$stage/app" Lintel --platform=darwin --arch="$arch" \
  --icon="$PWD/assets/Lintel.icns" --app-bundle-id=dev.najdi.lintel --app-version="$version" --electron-version="$electron" \
  --no-prune --out=out --overwrite
target="out/Lintel-darwin-$arch/Lintel.app"
mv "$stage/python" "$target/Contents/Resources/python"
codesign --force --deep --sign - "$target"
codesign --verify --deep --strict "$target"
TMPDIR="$stage/" XDG_STATE_HOME="$stage/state" "$target/Contents/MacOS/Lintel" --smoke-test
ditto -c -k --keepParent "$target" "out/Lintel-macos-$arch.zip"
