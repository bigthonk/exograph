# The builder for the Rattle toolchain: x86-64 Linux, which Docker emulates with QEMU on
# an Apple Silicon Mac. Docker Desktop's "Use Rosetta for x86_64/amd64 emulation" must be
# off: Rosetta for Linux has no AVX2, which Rattle needs.
FROM --platform=linux/amd64 ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential ca-certificates curl git gawk xz-utils zstd unzip python3 pkg-config \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /usr/local/bin/bazel \
      https://github.com/bazelbuild/bazelisk/releases/latest/download/bazelisk-linux-amd64 \
    && chmod +x /usr/local/bin/bazel
ENV RUSTUP_HOME=/opt/rustup CARGO_HOME=/opt/cargo PATH=/opt/cargo/bin:$PATH
RUN curl -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain none
WORKDIR /src/rattle
