#!/usr/bin/env bash
# Build a static, CPU-only llama-server for a Broadwell Intel Mac on macOS 12.3+.
set -euo pipefail
cd "$(dirname "$0")/.."
TAG="${LLAMA_TAG:-b13710}"
mkdir -p build
[ -d build/llama.cpp ] || git clone --depth 1 --branch "$TAG" https://github.com/ggml-org/llama.cpp build/llama.cpp
# GGML_NATIVE=OFF: the build machine's CPU features (e.g. AVX-512) do not exist on the target.
cmake -S build/llama.cpp -B build/llama.cpp/build \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_OSX_ARCHITECTURES=x86_64 -DCMAKE_OSX_DEPLOYMENT_TARGET=12.3 \
  -DGGML_NATIVE=OFF -DGGML_AVX=ON -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON \
  -DGGML_METAL=OFF -DGGML_ACCELERATE=OFF -DGGML_BLAS=OFF -DGGML_OPENMP=OFF \
  -DBUILD_SHARED_LIBS=OFF -DLLAMA_OPENSSL=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF \
  -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF
cmake --build build/llama.cpp/build --config Release --target llama-server -j "$(sysctl -n hw.ncpu)"
cp build/llama.cpp/build/bin/llama-server build/llama-server
