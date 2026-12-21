from pathlib import Path
import hashlib
import json
import struct

root = Path(__file__).resolve().parent
rows = []
for p in root.glob("*.bin"):
    b = p.read_bytes()
    hits = {}
    for name, magic in [
        ("squashfs", b"hsqs"),
        ("squashfs_be", b"sqsh"),
        ("uimage", bytes.fromhex("27051956")),
        ("gzip", b"\x1f\x8b\x08"),
        ("xz", b"\xfd7zXZ\x00"),
        ("zip", b"PK\x03\x04"),
        ("ubi", b"UBI#"),
    ]:
        offsets = []
        off = 0
        while (off := b.find(magic, off)) >= 0:
            offsets.append(off)
            off += 1
        hits[name] = offsets[:30]
    row = {
        "name": p.name,
        "size": len(b),
        "sha256": hashlib.sha256(b).hexdigest(),
        "first128": b[:128].hex(),
        "signatures": hits,
    }
    for off in hits["squashfs"]:
        hdr = struct.unpack_from("<5I6H8Q", b, off)
        row.setdefault("squashfs_headers", []).append(
            {"offset": off, "version": hdr[9:11], "compression": hdr[5], "bytes_used": hdr[12]}
        )
    rows.append(row)
(root / "image-inventory.json").write_text(json.dumps(rows, indent=2))
print(json.dumps(rows, indent=2))
