#!/bin/sh
# Host-side checks only.
set -eu
cd "$(dirname "$0")"
python3 -B -m unittest -v test_layout test_slot_b test_stock_map
if [ -n "${ISSUE72_DTS:-}" ] || [ -n "${ISSUE72_INCLUDE:-}" ]; then
    python3 -B verify_trees.py "${ISSUE72_DTS:?}" "${ISSUE72_INCLUDE:?}"
fi
