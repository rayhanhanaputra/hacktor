#!/bin/bash
# Compile the PoC (static x86_64), pack it with our init into an initramfs, boot the
# KASAN kernel in QEMU without network, and print the serial console.
#   env: BUILD_CMD (must produce ./poc using $CC), VM_TIMEOUT (seconds)
set -uo pipefail
CROSS=""
[ "$(uname -m)" = "x86_64" ] || CROSS="x86_64-linux-gnu-"
export CC="${CROSS}gcc -static -pthread"
cd /poc
( eval "$BUILD_CMD" ) 2>&1 | tail -c 20000
if [ ! -x ./poc ]; then echo "[[BUILD_FAILED]] ./poc was not produced"; exit 97; fi
file ./poc | grep -q 'x86-64' || { echo "[[BUILD_FAILED]] ./poc is not an x86-64 binary"; exit 97; }

R=/tmp/rootfs
mkdir -p $R/proc $R/sys $R/dev $R/tmp
cp /opt/hacktor/init $R/init && cp ./poc $R/poc
[ -d ./data ] && cp -r ./data $R/data
(cd $R && find . | cpio -o -H newc --quiet | gzip -1) > /tmp/initramfs.gz

ACCEL=(-accel tcg -cpu max)
if [ -e /dev/kvm ] && [ "$(uname -m)" = "x86_64" ]; then ACCEL=(-enable-kvm -cpu host); fi
echo "[[RUN]]"
timeout "${VM_TIMEOUT:-240}" qemu-system-x86_64 "${ACCEL[@]}" -m 2048 -smp 2 \
  -kernel /build/bzImage -initrd /tmp/initramfs.gz -nographic -no-reboot -nic none \
  -append "console=ttyS0 oops=panic panic=-1 kasan_multi_shot=1 loglevel=7 rdinit=/init" 2>&1 | tail -c 150000
echo "[[VM_EXIT]] ${PIPESTATUS[0]}"
