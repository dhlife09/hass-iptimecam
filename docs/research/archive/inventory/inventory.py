import hashlib
import json
import re
import struct
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
out = root / "inventory"
out.mkdir(exist_ok=True)


def dex_strings(b):
    if not b.startswith(b"dex\n"):
        return []
    count, off = struct.unpack_from("<II", b, 0x38)
    result = []
    for i in range(count):
        p = struct.unpack_from("<I", b, off + 4 * i)[0]
        orig = p
        while b[p] & 128:
            p += 1
        p += 1
        end = b.index(0, p)
        result.append({"index": i, "offset": orig, "text": b[p:end].decode("utf-8", "replace")})
    return result


pattern = re.compile(
    r"c200|iptime|onvif|rtsp|cgi[-/_.]|ptz|tutk|iotc|avapi|p2p|snapshot|playback|ircut|infrared|night.?vision|/login|/get|/set",
    re.I,
)
result = {
    "scope": "Static ZIP, DEX string tables, and ELF printable strings only; no code execution or network probes. String presence alone does not establish reachable behavior.",
    "artifacts": [],
}
for path in [root / "input/kr.co.iptime.iptime_cam.apk", root / "input/config.armeabi_v7a.apk"]:
    a = {
        "name": path.name,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "members": [],
        "dex": [],
        "native": [],
    }
    with zipfile.ZipFile(path) as z:
        for n in z.infolist():
            a["members"].append({"name": n.filename, "size": n.file_size})
            if n.filename.endswith(".dex"):
                values = dex_strings(z.read(n))
                (out / (path.stem + "-" + n.filename + "-strings.json")).write_text(
                    json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                hits = [x for x in values if pattern.search(x["text"])]
                a["dex"].append({"member": n.filename, "string_count": len(values), "hits": hits})
            elif n.filename.endswith(".so"):
                b = z.read(n)
                strings = [
                    {"offset": m.start(), "text": m.group().decode("ascii")}
                    for m in re.finditer(rb"[\x20-\x7e]{5,}", b)
                ]
                hits = [x for x in strings if pattern.search(x["text"])]
                a["native"].append(
                    {"member": n.filename, "sha256": hashlib.sha256(b).hexdigest(), "hits": hits}
                )
    result["artifacts"].append(a)
(out / "static-inventory.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
)
for a in result["artifacts"]:
    print(a["name"], a["sha256"])
    for d in a["dex"]:
        print("DEX", d["member"], d["string_count"], "strings", len(d["hits"]), "candidate hits")
    for n in a["native"]:
        print("NATIVE", n["member"], len(n["hits"]), "candidate hits")
