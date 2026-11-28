#!/usr/bin/env bash
set -euo pipefail

build_dir=out/build/wasm
package_dir=out/wasm/sunfish4

rm -rf "$build_dir" "$package_dir"
emcmake cmake -S src/wasm -B "$build_dir" -DCMAKE_BUILD_TYPE=Release \
  -DSUNFISH_USE_NNUE="${SUNFISH_USE_NNUE:-ON}" \
  -DSUNFISH_NNUE_MODEL="${SUNFISH_NNUE_MODEL:-KING_RELATIVE_128}"
cmake --build "$build_dir" --parallel
chmod a-x "$build_dir/sunfish4.wasm"

cmake --install "$build_dir" --prefix "$PWD/$package_dir"

echo "Wasm engine package: $package_dir"
