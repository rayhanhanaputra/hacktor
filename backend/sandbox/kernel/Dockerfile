# Kernel validation image: x86_64 KASAN kernel build + QEMU.
# Build once:  docker build -t hacktor-kernel:latest backend/sandbox/kernel
# On Apple Silicon this cross-compiles for x86_64 and runs QEMU in TCG mode (slower,
# but it is the same emulation the OpenAI pipeline used); on x86_64 Linux hosts
# with /dev/kvm it uses KVM.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential bc bison flex libelf-dev libssl-dev dwarves cpio gzip kmod \
        python3 perl rsync file git ca-certificates qemu-system-x86 \
    && if [ "$(dpkg --print-architecture)" != "amd64" ]; then \
         apt-get install -y --no-install-recommends gcc-x86-64-linux-gnu binutils-x86-64-linux-gnu libc6-dev-amd64-cross; \
       fi \
    && rm -rf /var/lib/apt/lists/*

COPY init.c fetch-source.sh build-kernel.sh run-poc.sh /opt/hacktor/
RUN CROSS=""; [ "$(uname -m)" = "x86_64" ] || CROSS="x86_64-linux-gnu-"; \
    ${CROSS}gcc -static -O2 -o /opt/hacktor/init /opt/hacktor/init.c \
    && chmod 0755 /opt/hacktor/*.sh /opt/hacktor/init \
    && file /opt/hacktor/init | grep -q x86-64

RUN id -u 1000 >/dev/null 2>&1 || useradd -m -u 1000 poc
ENV HOME=/tmp
WORKDIR /poc
