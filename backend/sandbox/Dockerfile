# PoC sandbox. Build once:  docker build -t hacktor-sandbox:latest backend/sandbox
# Runs with --network none, read-only /src, non-root uid 1000, all caps dropped.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        clang llvm lld libclang-rt-18-dev gcc g++ make cmake ninja-build pkg-config \
        python3 python3-pip git ca-certificates file xxd \
        rustc cargo golang-go \
        zlib1g-dev libssl-dev libxml2-dev libpng-dev libjpeg-dev libfreetype-dev \
    && rm -rf /var/lib/apt/lists/*

RUN id -u 1000 >/dev/null 2>&1 || useradd -m -u 1000 poc
ENV HOME=/tmp CC=clang CXX=clang++ \
    GOCACHE=/tmp/go-cache CARGO_HOME=/tmp/cargo GOFLAGS=-mod=mod
USER 1000
WORKDIR /poc
