#!/bin/bash
# Build the tools into a folder: tools/studio-mac/build.sh <out_dir>. It needs macOS 27 or later and Xcode's Swift.
set -euo pipefail
[ $# -eq 1 ] || { echo "usage: $0 <out_dir>" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$1"
out=$(cd "$1" && pwd)
swiftc -O -swift-version 6 -module-name StudioMac "$here"/*.swift -o "$out/studio-mac"
# Hard links and not symbolic ones: the program goes by the name it is called by, and following a link would lose it.
for tool in voice eye ear writer titles graphic music; do ln -f "$out/studio-mac" "$out/mac-$tool"; done
