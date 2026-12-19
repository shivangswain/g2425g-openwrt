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
identifies the layout. Keep the installer refusal in place.

## Compare reported offsets

On an authorised stock console, save the output of `cat /proc/mtd` and
`sh offsets.sh` from the same boot as separate local text files. The latter
only reads offset, size, erase size and write size from sysfs. It never opens
a flash device. Keep the reports outside the checkout. On the host run

```sh
python3 tools/test/issue72/slot_b.py saved-table.txt saved-offsets.txt
```

This compares each reported logical offset and the geometry against the
table. It rejects incomplete reports, a rootfs outside the running slot,
and a running slot B. If the stock kernel omits offsets, stop here. Do
not substitute inferred values. A match cannot prove bad-block remapping,
image validity, bootloader behaviour or a working fallback.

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

1. Verify the logical partition offsets, flash geometry, boot flags and recovery
   behaviour on a spare board with the same hardware and bootloader.
2. Verify RAM startup and return to stock before enabling flash access.
   Test a failed boot and an unconfirmed boot with no WAN. The trial timer
   requires a running system and cannot undo writes to stock A.
3. Implement and validate a distinct board map across the device tree, slot
   composition, calibration, upgrade path and installer. Preserve refusal on
   every unrecognised combination.
