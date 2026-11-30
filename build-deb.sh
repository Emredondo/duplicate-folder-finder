#!/bin/sh
set -eu

cd "$(dirname "$0")"
output=${1:-dist}
version=$(sed -n 's/^__version__ = "\([^"]*\)"$/\1/p' duplicate-folder-finder.py)
test -n "$version"
mkdir -p "$output"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
chmod 0755 "$stage"
app=duplicate-folder-finder

install -d "$stage/DEBIAN" "$stage/usr/bin" "$stage/usr/lib/$app" \
    "$stage/usr/share/applications" "$stage/usr/share/doc/$app"
install -m 0755 "$app.py" "$stage/usr/lib/$app/$app.py"
install -m 0644 folder_operations.py "$stage/usr/lib/$app/"
ln -s "../lib/$app/$app.py" "$stage/usr/bin/$app"
install -m 0644 "debian/$app.desktop" "$stage/usr/share/applications/"
gzip -n -c CHANGELOG.md > "$stage/usr/share/doc/$app/changelog.gz"

cat > "$stage/DEBIAN/control" <<CONTROL
Package: $app
Version: $version
Section: utils
Priority: optional
Architecture: all
Maintainer: Duplicate Folder Finder Project
Depends: python3, python3-gi, gir1.2-gtk-3.0
Description: Buscador y administrador de directorios homónimos
 Busca carpetas con nombres iguales en el primer nivel de cada raíz
 seleccionada y muestra su ubicación.
CONTROL

dpkg-deb --root-owner-group --build "$stage" "$output/${app}_${version}_all.deb"
