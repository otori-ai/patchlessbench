#!/bin/sh
# Pinned ZCode CLI and official provider catalog (revision 48).
set -eu
case "$1" in
  amd64) arch=x64; digest=402f0eea0e3dfa23e3176525ae08d0f4101ced64ddbbe77c88ade87c53ab256a ;;
  arm64) arch=arm64; digest=961a872c505473b03649faf5f4eff8055b214dd017d5a79da532fabbca17de25 ;;
  *) exit 1 ;;
esac
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -fsSL --retry 3 "https://cdn-zcode.z.ai/zcode/electron/releases/4.0.0/linux-$arch/ZCode-4.0.0-linux-$arch.deb" -o "$work/zcode.deb"
echo "$digest  $work/zcode.deb" | sha256sum -c -
mkdir -p /opt/zcode
cd "$work"
dpkg-deb --fsys-tarfile zcode.deb | tar -xf - ./opt/ZCode/resources/glm/zcode.cjs
mv opt/ZCode/resources/glm/zcode.cjs /opt/zcode/
curl -fsSL --retry 3 https://cdn-zcode.z.ai/zcode/config/zcode-builtin-production-4135.json -o /opt/zcode/zcode-builtin.json
echo '611790135067e9898b74fe172e4c91ddc3d46c9576f342154f871197ff3a1639  /opt/zcode/zcode-builtin.json' | sha256sum -c -
