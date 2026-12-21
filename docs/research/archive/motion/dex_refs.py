import struct
import zipfile
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "input/kr.co.iptime.iptime_cam.apk"
b = zipfile.ZipFile(p).read("classes2.dex")


def uleb(p):
    v = shift = 0
    while True:
        n = b[p]
        p += 1
        v |= (n & 127) << shift
        if not n & 128:
            return v, p
        shift += 7


def tab(o):
    return struct.unpack_from("<II", b, o)


n, o = tab(0x38)
strings = []
for i in range(n):
    _, p = uleb(struct.unpack_from("<I", b, o + i * 4)[0])
    strings.append(b[p : b.index(0, p)].decode("utf-8", "replace"))
n, o = tab(0x40)
types = [strings[struct.unpack_from("<I", b, o + 4 * i)[0]] for i in range(n)]
mc, mo = tab(0x58)
cc, co = tab(0x60)
indices = [i for i, s in enumerate(strings) if "meventlog" in s]
print("strings", [(i, strings[i]) for i in indices])
for i in range(cc):
    vals = struct.unpack_from("<8I", b, co + 32 * i)
    p = vals[6]
    if not p:
        continue
    counts = []
    for _ in range(4):
        v, p = uleb(p)
        counts.append(v)
    for count in counts[:2]:
        for _ in range(count):
            _, p = uleb(p)
            _, p = uleb(p)
    for count in counts[2:]:
        idx = 0
        for _ in range(count):
            d, p = uleb(p)
            idx += d
            _, p = uleb(p)
            code, p = uleb(p)
            if not code:
                continue
            size = struct.unpack_from("<I", b, code + 12)[0]
            body = b[code + 16 : code + 16 + size * 2]
            for si in indices:
                pattern = struct.pack("<H", si)
                for off in range(0, len(body) - 3, 2):
                    if body[off] == 0x1A and body[off + 2 : off + 4] == pattern:
                        cls, _, name = struct.unpack_from("<HHI", b, mo + 8 * idx)
                        print(types[cls], strings[name], hex(code), hex(off))
