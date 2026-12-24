#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# boot.sh KERNEL FOLDER COMMAND: starts an emulated ARM64 computer with a real kernel, and runs COMMAND with bash in a
# copy of FOLDER. KERNEL is a part of a name in /arm64/kernels, such as 1019-nvidia-64k. Prints what COMMAND prints and
# gives its status, or 125 if it didn't get that far. SECONDS_MAX is how long it may take, 300 if it isn't set.
#
# CPU is the emulated processor. A Spark has Cortex-X925 and Cortex-A725, which this QEMU (8.2.2) doesn't know. `neoverse-n2`
# is near them. Don't take `max`: it has instructions that a Spark lacks, and with those that copy and fill memory (`MOPS`)
# this kernel lost whole pages after 6 to 11 minutes under load. They were full of zeros, and programs died of it. With
# `arm64.nomops`, or with this model, nothing was lost in 30 minutes. `pauth-impdef=on` only makes signatures quick.
set -euo pipefail
kernel=$(ls /arm64/kernels/vmlinuz-*"$1") work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
root=$work/root; cp -a /arm64/root "$root"
rm -rf "$root/bin"; mkdir -p "$root"/{proc,sys,dev,tmp,usr/sbin}
for link in bin lib sbin; do ln -s "usr/$link" "$root/$link"; done
ln -s python3.12 "$root/usr/bin/python3"
cp -rL "$2" "$root/work"; printf '%s\n' "$3" > "$root/command"
cat > "$root/init" <<'INIT'
#!/usr/bin/busybox sh
export PATH=/usr/bin:/bin:/usr/sbin HOME=/tmp
busybox mount -t proc proc /proc; busybox --install -s /usr/sbin
mount -t sysfs sysfs /sys; mount -t devtmpfs dev /dev 2> /dev/null; mount -t tmpfs tmp /tmp
ln -s /proc/self/fd /dev/fd; ln -s /proc/self/fd/0 /dev/stdin; ip link set lo up
cd /work; { bash /command; echo "status $?" > /tmp/status; } 2>&1 < /dev/null | sed 's/^/@/'
echo "@@$(cat /tmp/status)"; poweroff -f
INIT
chmod 755 "$root/init"
(cd "$root" && find . | cpio -o -H newc --quiet | gzip -1) > "$work/files"
timeout "${SECONDS_MAX:-300}" qemu-system-aarch64 -machine virt,gic-version=3 -cpu "${CPU:-neoverse-n2,pauth-impdef=on}" -accel tcg,thread=multi \
  -smp 2 -m 3G -nographic -no-reboot -nic none -kernel "$kernel" -initrd "$work/files" \
  -append 'console=ttyAMA0 rdinit=/init panic=-1 quiet' < /dev/null | tr -d '\r' > "$work/console" || true
sed -n 's/^@\([^@]\)/\1/p; s/^@$//p' "$work/console"
status=$(sed -n 's/^@@status //p' "$work/console")
[ -n "$status" ] || { tail -20 "$work/console" >&2; exit 125; }
exit "$status"
