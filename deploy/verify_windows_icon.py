"""Build-time verification that the executable embeds the required icon frames."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

REQUIRED = {(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)}


def icon_group_sizes(data: bytes):
    reserved, kind, count = struct.unpack_from("<HHH", data)
    if reserved != 0 or kind != 1 or len(data) < 6 + 14 * count:
        raise ValueError("Invalid group icon resource")
    return {(data[6 + i * 14] or 256, data[7 + i * 14] or 256)
            for i in range(count)}


def verify(path: Path):
    # pefile is installed by PyInstaller on Windows; no extra runtime dependency.
    import pefile

    with pefile.PE(str(path)) as pe:
        groups = [entry for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries
                  if entry.id == 14]  # RT_GROUP_ICON
        for group in groups:
            for name in group.directory.entries:
                for language in name.directory.entries:
                    resource = language.data.struct
                    data = pe.get_data(resource.OffsetToData, resource.Size)
                    sizes = icon_group_sizes(data)
                    if REQUIRED.issubset(sizes):
                        print(f"{path.name}: embedded icon sizes {sorted(sizes)}")
                        return
    raise RuntimeError(f"No complete multi-resolution app icon in {path}")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
