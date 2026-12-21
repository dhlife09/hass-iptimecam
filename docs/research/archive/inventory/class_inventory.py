import json
import struct
import zipfile
from pathlib import Path
from inventory import dex_strings

root = Path(__file__).resolve().parent.parent
with zipfile.ZipFile(root / "input/kr.co.iptime.iptime_cam.apk") as z:
    b = z.read("classes2.dex")
s = [x["text"] for x in dex_strings(b)]


def tab(off):
    return struct.unpack_from("<II", b, off)


tc, to = tab(0x40)
types = [s[struct.unpack_from("<I", b, to + 4 * i)[0]] for i in range(tc)]
pc, po = tab(0x48)
fc, fo = tab(0x50)
mc, mo = tab(0x58)
cc, co = tab(0x60)


def uleb(p):
    v = 0
    shift = 0
    while True:
        n = b[p]
        p += 1
        v |= (n & 127) << shift
        if not n & 128:
            return v, p
        shift += 7


def proto(i):
    _, ret, p = struct.unpack_from("<III", b, po + 12 * i)
    args = (
        []
        if p == 0
        else [
            types[struct.unpack_from("<H", b, p + 4 + 2 * j)[0]]
            for j in range(struct.unpack_from("<I", b, p)[0])
        ]
    )
    return "(" + "".join(args) + ")" + types[ret]


wanted = [
    "/iptimeCamConnection;",
    "/HttpConnection;",
    "/IptimeSettingManager;",
    "/PTZController;",
    "/ipCAM_Obj;",
    "/utils/iptimeCAM_settings;",
    "/utils/iptimeSettings;",
]
rows = []
for i in range(cc):
    vals = struct.unpack_from("<8I", b, co + 32 * i)
    name = types[vals[0]]
    if not any(name.endswith(w) for w in wanted):
        continue
    p = vals[6]
    counts = []
    if not p:
        continue
    for _ in range(4):
        v, p = uleb(p)
        counts.append(v)
    fields = []
    methods = []
    for count in counts[:2]:
        idx = 0
        for _ in range(count):
            d, p = uleb(p)
            idx += d
            flags, p = uleb(p)
            _, t, si = struct.unpack_from("<HHI", b, fo + idx * 8)
            fields.append({"name": s[si], "type": types[t], "index": idx, "access": flags})
    for count in counts[2:]:
        idx = 0
        for _ in range(count):
            d, p = uleb(p)
            idx += d
            flags, p = uleb(p)
            code, p = uleb(p)
            _, pr, si = struct.unpack_from("<HHI", b, mo + idx * 8)
            methods.append(
                {
                    "name": s[si],
                    "prototype": proto(pr),
                    "index": idx,
                    "access": flags,
                    "code_offset": code,
                }
            )
    rows.append({"class": name, "class_def_index": i, "fields": fields, "methods": methods})
(root / "inventory/focused-class-inventory.json").write_text(
    json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
)
for row in rows:
    print(row["class"], len(row["fields"]), "fields", len(row["methods"]), "methods")
    print(", ".join(x["name"] for x in row["methods"]))
