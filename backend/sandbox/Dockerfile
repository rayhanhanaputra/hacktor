# PoC sandbox. Build once:  docker build -t hacktor-sandbox:latest backend/sandbox
# Runs with --network none, read-only /src, non-root uid 1000, all caps dropped. The one exception is the
# optional dependency-install step (hacktor/deps.py), which uses the same image with network on.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        clang llvm lld libclang-rt-18-dev gcc g++ make cmake ninja-build pkg-config \
        python3 python3-pip git ca-certificates file xxd \
        rustc cargo golang-go \
        zlib1g-dev libssl-dev libxml2-dev libpng-dev libjpeg-dev libfreetype-dev \
        openjdk-21-jdk-headless maven nodejs npm php-cli php-xml php-mbstring php-sqlite3 php-curl php-zip php-intl \
        composer ruby ruby-dev ruby-bundler dotnet-sdk-8.0 \
        sqlite3 libsqlite3-dev unzip time autoconf automake libtool meson gettext \
        libglib2.0-dev libtiff-dev libgif-dev libspiro-dev libuninameslist-dev libwoff-dev libreadline-dev libpango1.0-dev libcairo2-dev libyaml-dev libffi-dev python3-dev \
    && npm install -g typescript@5 \
    && npm cache clean --force \
    && rm -rf /var/lib/apt/lists/*

RUN id -u 1000 >/dev/null 2>&1 || useradd -m -u 1000 poc
# PoCs run as the host uid that owns the work dir; .NET needs that uid to exist with a writable home.
RUN for u in $(seq 1001 1010); do id -u $u >/dev/null 2>&1 || useradd -m -N -g 100 -u $u -s /bin/bash poc$u; done
ENV HOME=/tmp CC=clang CXX=clang++ \
    GOCACHE=/tmp/go-cache CARGO_HOME=/tmp/cargo GOFLAGS=-mod=mod \
    DOTNET_CLI_HOME=/tmp NUGET_PACKAGES=/tmp/nuget DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
USER 1000
WORKDIR /poc
