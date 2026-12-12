#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build"
mkdir -p "$BUILD"

# 首选 cmake + 系统编译器的正规构建。
if command -v cmake >/dev/null 2>&1; then
  cmake -S "$ROOT/solver" -B "$BUILD/normal" -DSPECFOLD_ASAN=OFF
  cmake --build "$BUILD/normal" -j
  cmake -S "$ROOT/solver" -B "$BUILD/asan" -DSPECFOLD_ASAN=ON
  cmake --build "$BUILD/asan" -j
  echo "built normal=$BUILD/normal/fft_solve asan=$BUILD/asan/fft_solve"
  exit 0
fi

# 退化路径：无 cmake 时直接调 C++ 编译器（容器内一定走上面的正规路径）。
CXX_BIN="${CXX:-}"
if [ -z "$CXX_BIN" ]; then
  for cand in g++ clang++ c++; do
    if command -v "$cand" >/dev/null 2>&1; then CXX_BIN="$cand"; break; fi
  done
fi
if [ -z "$CXX_BIN" ]; then
  echo "error: 未找到 cmake 或 C++ 编译器，无法构建折演算子" >&2
  exit 1
fi

mkdir -p "$BUILD/normal" "$BUILD/asan"
"$CXX_BIN" -std=c++17 -O2 -g -I"$ROOT/solver/include" "$ROOT"/solver/src/*.cpp \
  -o "$BUILD/normal/fft_solve"
"$CXX_BIN" -std=c++17 -O1 -g -fsanitize=address -fno-omit-frame-pointer \
  -I"$ROOT/solver/include" "$ROOT"/solver/src/*.cpp -o "$BUILD/asan/fft_solve"
echo "built (fallback) normal=$BUILD/normal/fft_solve asan=$BUILD/asan/fft_solve"
