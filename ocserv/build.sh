#!/usr/bin/env sh

set -e

wget https://www.infradead.org/ocserv/download/ocserv-$VERSION.tar.xz
tar xf ocserv-$VERSION.tar.xz
cd ocserv-$VERSION

meson setup build \
    -Dlz4=disabled \
    -Dpam=disabled \
    -Dradius=disabled \
    -Dgssapi=disabled \
    -Dliboath=disabled \
    -Dsystemd=disabled \
    -Dmaxmind=disabled \
    -Dutmp=disabled \
    -Dgeoip=disabled \
    -Dlibwrap=disabled \
    -Dcompression=disabled \
    -Dlibnl=enabled \
    -Dtests=false \
    -Dtun-tests=false \
    -Droot-tests=false \
    -Dlocal-pcl=true \
    -Dlocal-talloc=true \
    -Dfirewall-script=iptables \
    -Dpager=""

ninja -C build
meson install -C build
