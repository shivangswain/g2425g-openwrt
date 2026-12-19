#!/bin/sh
# Read numeric MTD metadata only. A directory argument selects host fixtures.
set -eu
base=${1:-/sys/class/mtd}
i=0
for dir in "$base"/mtd[0-9]*; do
    [ -d "$dir" ] || continue
    case "$dir" in *ro) continue ;; esac
    i=$((i + 1))
done
[ "$i" -gt 0 ] || exit 1
n=0
while [ "$n" -lt "$i" ]; do
    row=mtd$n
    for key in offset size erasesize writesize; do
        file=$base/mtd$n/$key
        if ! read -r value < "$file"; then
            echo "Missing $key for mtd$n" >&2
            exit 1
        fi
        case "$value" in ''|*[!0-9]*) exit 1 ;; esac
        row="$row $value"
    done
    printf '%s\n' "$row"
    n=$((n + 1))
done
