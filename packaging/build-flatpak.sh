#!/bin/sh
# Build and install the Flatpak locally. Needs flatpak and flatpak-builder, plus the GNOME 48 runtime and SDK:
#   flatpak install flathub org.gnome.Platform//48 org.gnome.Sdk//48
set -e
cd "$(dirname "$0")/.."
flatpak-builder --user --install --force-clean build-dir packaging/flatpak/io.github.peanutforge.PeanutForge.yml
echo "Run it with: flatpak run io.github.peanutforge.PeanutForge"
echo "Bundle:      flatpak-builder --repo=repo --force-clean build-dir packaging/flatpak/*.yml && flatpak build-bundle repo peanut-forge.flatpak io.github.peanutforge.PeanutForge"
