#!/bin/sh
export PYTHONPATH=/app/share/peanut-forge${PYTHONPATH:+:$PYTHONPATH}
exec python3 -m peanut_forge "$@"
