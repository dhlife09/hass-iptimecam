from pathlib import Path
import json
import re

p = Path(__file__).resolve().parents[1]
a = {x["path"]: x for x in json.loads((p / "c200-rootfs-inventory.json").read_text())}
b = {x["path"]: x for x in json.loads((p / "c200e-rootfs-inventory.json").read_text())}
common = [k for k in a.keys() & b.keys() if a[k]["type"] == b[k]["type"] == "file"]
same = [k for k in common if a[k]["sha256"] == b[k]["sha256"]]
changed = [k for k in common if a[k]["sha256"] != b[k]["sha256"]]
timestamp_only = []
meaningful_web = []
for k in changed:
    if k.startswith("usr/www/") and k.endswith((".html", ".js", ".css")):
        av = (p / "c200-rootfs" / k).read_bytes()
        bv = (p / "c200e-rootfs" / k).read_bytes()
        if re.sub(rb"2026-06-10,12:(?:14:43|21:07)", b"BUILD_TIME", av) == re.sub(
            rb"2026-06-10,12:(?:14:43|21:07)", b"BUILD_TIME", bv
        ):
            timestamp_only.append(k)
        else:
            meaningful_web.append(k)
report = {
    "common_regular_files": len(common),
    "identical_regular_files": len(same),
    "changed_regular_files": len(changed),
    "only_c200": sorted(a.keys() - b.keys()),
    "only_c200e": sorted(b.keys() - a.keys()),
    "javascript_common": sum(k.endswith(".js") for k in common),
    "javascript_identical": sum(k.endswith(".js") for k in same),
    "changed_web_only_timestamp": timestamp_only,
    "other_changed_web": meaningful_web,
    "changed_files": changed,
}
(p / "comparison/summary.json").write_text(json.dumps(report, indent=2))
print(
    json.dumps(
        {
            k: v
            for k, v in report.items()
            if k not in ("changed_web_only_timestamp", "changed_files")
        },
        indent=2,
    )
)
