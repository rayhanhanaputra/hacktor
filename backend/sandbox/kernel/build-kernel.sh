#!/bin/bash
# Build an x86_64 KASAN kernel out of tree:  /src (read-only) -> /build/bzImage
# Mirrors the OpenAI setup: stock defconfig + KASAN, with KASLR/SMEP/SMAP left on.
# /build/extra.config holds extra CONFIG_ lines a PoC needs (one per line).
set -euo pipefail
CROSS=""
[ "$(uname -m)" = "x86_64" ] || CROSS="x86_64-linux-gnu-"
M=(make -s -C /src O=/build ARCH=x86_64 CROSS_COMPILE="$CROSS" -j"$(nproc)")
CFG=(/src/scripts/config --file /build/.config)

want="$(cat /build/extra.config 2>/dev/null || true)"
if [ ! -f /build/bzImage ] || [ "$want" != "$(cat /build/.hacktor-extra 2>/dev/null || true)" ]; then
  "${M[@]}" defconfig
  "${M[@]}" kvm_guest.config >/dev/null 2>&1 || true
  "${CFG[@]}" -e KASAN -e KASAN_GENERIC -e KASAN_INLINE -e KASAN_VMALLOC \
              -e SLUB_DEBUG -e KALLSYMS -e KALLSYMS_ALL -e DEBUG_KERNEL -e STACKTRACE \
              -e DEVTMPFS -e BLK_DEV_INITRD -e RD_GZIP -e SERIAL_8250 -e SERIAL_8250_CONSOLE \
              -e USER_NS -e UBSAN -e UBSAN_BOUNDS -d WERROR -d MODULES
  while IFS= read -r line; do
    line="${line%%#*}"; line="$(echo "$line" | tr -d '[:space:]')"
    [[ "$line" =~ ^CONFIG_([A-Za-z0-9_]+)=(.*)$ ]] || continue
    k="${BASH_REMATCH[1]}"; v="${BASH_REMATCH[2]}"
    case "$v" in
      y|m) "${CFG[@]}" -e "$k" ;;          # no modules in the initramfs: build everything in
      n)   "${CFG[@]}" -d "$k" ;;
      \"*) "${CFG[@]}" --set-str "$k" "${v//\"/}" ;;
      *)   "${CFG[@]}" --set-val "$k" "$v" ;;
    esac
  done <<< "$want"
  "${M[@]}" olddefconfig
  "${M[@]}" bzImage
  cp /build/arch/x86/boot/bzImage /build/bzImage
  printf '%s' "$want" > /build/.hacktor-extra
fi
grep -q '^CONFIG_KASAN=y' /build/.config && echo "[[KERNEL_READY]] KASAN kernel at /build/bzImage"
