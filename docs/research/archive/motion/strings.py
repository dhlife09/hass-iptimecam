from pathlib import Path
import re

root = Path(__file__).resolve().parents[1] / "firmware/c200-rootfs"
for rel in ["usr/www/cgi/iux_get.cgi", "opt/app/bin/Challenge"]:
    print("\nFILE", rel)
    data = (root / rel).read_bytes()
    matches = [
        (m.start(), m.group().decode("ascii"))
        for m in re.finditer(rb"[ -~]{5,}", data)
        if re.search(rb"motion|alarm|event|notify|pullpoint|Subscribe", m.group(), re.I)
    ]
    for offset, s in matches:
        if len(s) < 350:
            print(hex(offset), s)
