#!/usr/bin/env python3
"""Writes the video BIOS of one graphics adapter from the firmware's ACPI VFCT table (#465, the kiosk display).

The Radeon 680M of pve-lab is an integrated adapter: it has no option ROM of its own to read through sysfs, and its
video BIOS is handed to the operating system in the ACPI table VFCT. A guest given the adapter needs that image as a
ROM file (Proxmox hostpci romfile=, a file under /usr/share/kvm). This reads the table the way Linux's amdgpu does
(amdgpu_acpi_vfct_bios): after the 36-byte ACPI header, a 16-byte UUID, the offset of the first image (u32); each image
is a 28-byte header (bus, device, function as u32; vendor, device, subsystem vendor, subsystem as u16; revision and
length as u32) followed by `length` bytes. The image of the given vendor:device is written, if it starts with the
option ROM signature 55 AA. Nothing else is read or written; the file is replaced only when its content changes.

  kiosk-vfct-rom --device 1002:1681 --out /usr/share/kvm/kiosk-680m-vbios.rom [--table /sys/firmware/acpi/tables/VFCT]

Exit 0 with "unchanged" or "written <bytes>"; 1 with the reason when the table or the image is missing or malformed.
"""
import argparse
import os
import struct
import sys
import tempfile

ACPI_HEADER = 36
IMAGE_HEADER = struct.Struct("<IIIHHHHII")  # bus, device, function, vendor, device id, ss vendor, ss id, revision, length


def images(table):
    if len(table) < ACPI_HEADER + 20 or table[:4] != b"VFCT":
        raise ValueError("not a VFCT table")
    (offset,) = struct.unpack_from("<I", table, ACPI_HEADER + 16)
    while offset + IMAGE_HEADER.size <= len(table):
        bus, dev, fn, vendor, device, ssvid, ssid, revision, length = IMAGE_HEADER.unpack_from(table, offset)
        start = offset + IMAGE_HEADER.size
        if length == 0 or start + length > len(table):
            break
        yield (vendor, device, bus, dev, fn), table[start:start + length]
        offset = start + length


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", required=True, help="vendor:device in hex, e.g. 1002:1681")
    parser.add_argument("--out", required=True)
    parser.add_argument("--table", default="/sys/firmware/acpi/tables/VFCT")
    args = parser.parse_args(argv)
    vendor, device = (int(part, 16) for part in args.device.split(":"))
    try:
        with open(args.table, "rb") as handle:
            table = handle.read()
        found = [image for (v, d, *_), image in images(table) if (v, d) == (vendor, device)]
    except (OSError, ValueError) as error:
        print(f"{args.table}: {error}", file=sys.stderr)
        return 1
    if not found:
        print(f"{args.table}: no image for {args.device}", file=sys.stderr)
        return 1
    image = found[0]
    if image[:2] != b"\x55\xaa":
        print(f"{args.table}: the image for {args.device} is not an option ROM (no 55 AA signature)", file=sys.stderr)
        return 1
    try:
        with open(args.out, "rb") as handle:
            if handle.read() == image:
                print("unchanged")
                return 0
    except FileNotFoundError:
        pass
    directory = os.path.dirname(os.path.abspath(args.out))
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as handle:
        handle.write(image)
    os.chmod(handle.name, 0o644)
    os.replace(handle.name, args.out)
    print(f"written {len(image)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
