#!/bin/sh
# Run from the source tree: ./run-dev.sh   (needs python3-gi, GTK 4 and libadwaita 1.5+)
cd "$(dirname "$0")" && exec python3 -m peanut_forge "$@"
