# Nokia G-2425G-A hardware 3TN00562DBAA

These host tests cover [issue #72](https://github.com/dtechterminal/g2425g-openwrt/issues/72).
The two sanitized tables come from reports with stock firmware running from
[slot A](https://github.com/dtechterminal/g2425g-openwrt/issues/72#issuecomment-7832525458)
and [slot B](https://github.com/dtechterminal/g2425g-openwrt/issues/72#issuecomment-7832977072).
They contain partition metadata only. Neither table is a dump from the target unit.

## Check a saved table

Run `sh tools/test/issue72/test.sh` from the repository root with Python 3 on
the host. To classify an existing local copy of a stock partition table, use
`python3 tools/test/issue72/layout.py path/to/saved-table.txt`. A match only
identifies the layout. The installer recognises it too, prints diagnostics and
writes nothing.

## Read the addresses from a stock backup

The stock 3.18 kernel has no `offset` files in sysfs, so the running system
cannot report where its partitions start. The firmware itself can. The stock
kernel has a partition table with explicit offsets compiled in, and the
bootloader hard-codes the addresses of slot B and the boot flags.

On the PC, with a root login to the stock firmware, run

```sh
sh tools/test/issue72/collect.sh NEW_DIRECTORY USER@ROUTER
python3 -B tools/test/issue72/stock_map.py NEW_DIRECTORY
```

`collect.sh` asks for the login once and only reads on the router. It saves
`/proc/mtd`, the geometry, kernel messages, the bootloader, both slots and both
flag areas, and compares each with a second read. `--all` saves every partition
except the nested rootfs. Areas in use can change between the two reads. The
directory must be new and outside any Git checkout. It holds private data.

`stock_map.py` works offline. It stops at the first disagreement between
`/proc/mtd`, the CRC of the running slot, the kernel's partition table, the
bootloader's addresses and the model. It also stops if slot B is running. A pass
does not prove bad-block remapping, the fail counter or a working fallback. The
tests use synthetic firmware. No real backup has been checked yet.

## Check the device trees

With the port patches applied to the pinned OpenWrt source and the target
Linux headers prepared, set these absolute paths. Use a host with cc, dtc and
fdtget available.

```sh
ISSUE72_DTS="$OPENWRT_DIR/target/linux/econet/dts" \
ISSUE72_INCLUDE="$LINUX_DIR/include" \
sh tools/test/issue72/test.sh
```

The test builds temporary device trees and reads the original project's
partition map from its compiled tree. It models contiguous logical partitions
and counts the nested rootfs only once. The two reports imply a 7.5 MiB
overlap between the project's slot B map and this variant's stock slot A.
Both the WiFi calibration block and the start of UBI fall in that overlap.
The test also compiles a standalone read-only partition map, with no NAND
controller. It keeps the kernel and WiFi calibration offsets relative to
slot B from the port's flash tools and assigns the rest of B to UBI. It
checks the compiled ranges against stock A and all shared areas. This is
a capacity model only. It does not create a firmware image or change the
installer, boot flags or board description.

## Serial prototype

The separate DTS uses the EN7528 SoC description, memory limit, watchdog
and optical TX disable request from the port. It omits the SPI flash
controller, network interfaces and optical controller nodes. There is no
firmware target or install path. It has only been compiled and inspected on
the host. A serial boot would also require a compatible kernel and initramfs,
a known recovery path and independent validation of the bootloader. The
bootloader can update flags before Linux starts.

## Remaining hardware work

1. Run the two steps above on a real unit. Verify boot flags and recovery
   behaviour on a spare board with the same hardware and bootloader.
2. Verify RAM startup and return to stock before enabling flash access.
   Test a failed boot and an unconfirmed boot with no WAN. The trial timer
   requires a running system and cannot undo writes to stock A.
3. Implement and validate a distinct board map across the device tree, slot
   composition, calibration, upgrade path and installer. Preserve refusal on
   every unrecognised combination.
