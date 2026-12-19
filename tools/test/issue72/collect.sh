#!/bin/sh
# Save what stock_map.py needs from a stock unit, over SSH. Run it on the PC.
# On the router it only reads. ssh asks for the login itself, once.
set -eu

usage() {
	echo "Usage: sh collect.sh [--all] NEW_DIRECTORY USER@ROUTER" >&2
	echo "  --all  save every partition, not only the loader, slots and flags" >&2
	exit 2
}
die() { echo "collect: $*" >&2; exit 1; }

all=0
[ "${1:-}" = --all ] && { all=1; shift; }
[ $# = 2 ] || usage
dir=$1 target=$2
case "$dir$target" in -*) usage ;; esac
case "$target" in -*) usage ;; *@*) ;; *) usage ;; esac

[ ! -e "$dir" ] || die "$dir exists. Give a new directory"
parent=$(dirname -- "$dir")
[ -d "$parent" ] || die "$parent does not exist"
! git -C "$parent" rev-parse --is-inside-work-tree >/dev/null 2>&1 ||
	die "$dir is inside a Git checkout. These files hold private data"

umask 077
mkdir -- "$dir"
tmp=$(mktemp -d)
cleanup() {
	ssh -o ControlPath="$tmp/s" -O exit "$target" >/dev/null 2>&1 || true
	rm -rf "$tmp"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

# One connection, so one login prompt.
box() { ssh -o ControlMaster=auto -o ControlPath="$tmp/s" -o ControlPersist=60 "$target" "$@"; }
sum() { if command -v sha256sum >/dev/null; then sha256sum; else shasum -a 256; fi | cut -d' ' -f1; }

box 'cat /proc/mtd' > "$dir/proc_mtd.txt" || die "could not read /proc/mtd"
grep -q '^dev: ' "$dir/proc_mtd.txt" || die "this login does not give a Linux shell"

# shellcheck disable=SC2016 # expanded on the router
box 'i=0; while [ -d /sys/class/mtd/mtd$i ]; do d=/sys/class/mtd/mtd$i
echo mtd$i $(cat $d/size $d/erasesize $d/writesize); i=$((i+1)); done' > "$dir/geometry.txt"

# Not every build has all of these.
box 'cat /proc/driver/spi_nand_debug' > "$dir/spi_nand_debug.txt" 2>&1 || true
box 'cat /proc/version /proc/cmdline /proc/cpuinfo /proc/iomem' > "$dir/system.txt" 2>&1 || true
box 'grep -iE "bmt|bbt|spi_nand" /proc/kallsyms' > "$dir/kallsyms.txt" 2>&1 || true
box 'dmesg' > "$dir/dmesg.txt" 2>&1 || true

# "rootfs" lies inside "linux". Mounted areas change while stock runs, so a
# second read can differ there.
failed=0
sed -n 's/^mtd\([0-9]*\): .* "\([A-Za-z0-9_-]*\)"$/\1 \2/p' "$dir/proc_mtd.txt" > "$tmp/parts"
while read -r n name <&3; do
	case "$name" in
	rootfs) continue ;;
	bootloader | linux | image0 | image1 | flag | flagback) ;;
	*) [ "$all" = 1 ] || continue ;;
	esac
	echo "Reading mtd$n ($name)"
	box "cat /dev/mtd$n" > "$dir/mtd$n.bin" </dev/null || die "reading mtd$n failed"
	here=$(sum < "$dir/mtd$n.bin")
	there=$(box "sha256sum /dev/mtd$n" </dev/null | cut -d' ' -f1)
	echo "$here  mtd$n.bin" >> "$dir/SHA256SUMS"
	[ "$here" = "$there" ] && continue
	case "$name" in
	config | log | extfs | data) echo "  changed between two reads (in use)" ;;
	*) echo "  MISMATCH between two reads" >&2; failed=1 ;;
	esac
done 3< "$tmp/parts"
[ "$failed" = 0 ] || die "some areas did not read back the same. Do not rely on $dir"

echo "Saved in $dir. Keep it private and out of Git."
echo "Next: python3 -B $(dirname -- "$0")/stock_map.py $dir"
