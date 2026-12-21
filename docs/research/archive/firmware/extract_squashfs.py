from pathlib import Path
from io import BytesIO
import hashlib
import json
from dissect.squashfs import SquashFS

root = Path(__file__).resolve().parent
for model in ("c200", "c200e"):
    image = root / f"{model}_1_094.bin"
    data = image.read_bytes()
    fs = SquashFS(BytesIO(data[0x300000:]))
    out = root / f"{model}-rootfs"
    out.mkdir(exist_ok=True)
    records = []
    total = 0

    def walk(node, parts=()):
        global total
        for child in node.iterdir():
            if child.name in (".", ".."):
                continue
            assert all(c not in child.name for c in ("/", "\\", ":")), child.name
            rel = parts + (child.name,)
            dest = out.joinpath(*rel)
            assert dest.resolve().is_relative_to(out.resolve())
            row = {"path": "/".join(rel), "mode": oct(child.mode), "size": child.size}
            if child.is_symlink():
                row.update(type="symlink", target=child.link)
            elif child.is_dir():
                row["type"] = "directory"
                dest.mkdir(exist_ok=True)
                walk(child, rel)
            elif child.is_file():
                row["type"] = "file"
                assert child.size < 50 * 1024 * 1024
                b = child.open().read()
                total += len(b)
                assert total < 300 * 1024 * 1024
                row["sha256"] = hashlib.sha256(b).hexdigest()
                dest.write_bytes(b)
            else:
                row["type"] = "special-not-extracted"
            records.append(row)

    walk(fs.root)
    (root / f"{model}-rootfs-inventory.json").write_text(json.dumps(records, indent=2))
    print(model, "records", len(records), "regular-file bytes", total)
