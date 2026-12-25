# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# Ubuntu's ARM64 kernels, and what `boot.sh` needs to start them on an x86-64 or ARM64 computer.
FROM ubuntu:24.04
RUN dpkg --add-architecture arm64 \
 && sed -i "s/^Types: deb$/&\nArchitectures: $(dpkg --print-architecture)/" /etc/apt/sources.list.d/ubuntu.sources \
 && printf '%s\n' 'Types: deb' 'URIs: http://ports.ubuntu.com/ubuntu-ports/' 'Suites: noble noble-updates noble-security' \
      'Components: main restricted universe' 'Architectures: arm64' \
      'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg' > /etc/apt/sources.list.d/arm64.sources \
 && apt-get update && apt-get install -y --no-install-recommends qemu-system-arm cpio python3
# A kernel with pages of 4 KiB, the same one with 64 KiB, and the one of a DGX Spark, also with 64 KiB.
RUN mkdir -p /arm64/debs /arm64/root && cd /arm64/debs \
 && generic=$(apt-cache depends linux-image-generic-64k:arm64 | grep -o 'linux-image-[0-9][^ :]*' | head -1) \
 && apt-get download "$generic:arm64" "${generic%-64k}:arm64" linux-image-7.0.0-1019-nvidia-64k:arm64 \
      busybox-static:arm64 bash:arm64 libtinfo6:arm64 libc6:arm64 zlib1g:arm64 libexpat1:arm64 libffi8:arm64 \
      python3.12-minimal:arm64 libpython3.12-minimal:arm64 libpython3.12-stdlib:arm64 \
 && for package in *.deb; do dpkg -x "$package" /arm64/root; done && rm -r /arm64/debs \
 && mv /arm64/root/boot /arm64/kernels && rm -rf /arm64/root/lib/modules /arm64/root/usr/lib/modules \
 && chmod -R a+rX /arm64 && ls /arm64/kernels
COPY boot.sh /usr/local/bin/
