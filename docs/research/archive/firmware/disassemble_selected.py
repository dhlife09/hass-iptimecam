from pathlib import Path
from elftools.elf.elffile import ELFFile
from capstone import Cs, CS_ARCH_MIPS, CS_MODE_MIPS32, CS_MODE_LITTLE_ENDIAN
import json
import hashlib

root = Path(__file__).resolve().parent
rows = []
for model in ("c200", "c200e"):
    p = root / f"{model}-rootfs/opt/app/bin/Challenge"
    with p.open("rb") as f:
        elf = ELFFile(f)
        symbols = list(elf.get_section_by_name(".dynsym").iter_symbols())
        byaddr = {s["st_value"]: s.name for s in symbols if s["st_value"]}

        def readva(va, size):
            for seg in elf.iter_segments():
                if (
                    seg["p_type"] == "PT_LOAD"
                    and seg["p_vaddr"] <= va < seg["p_vaddr"] + seg["p_filesz"]
                ):
                    f.seek(seg["p_offset"] + va - seg["p_vaddr"])
                    return f.read(size)
            return b""

        for name in (
            "QrCodeYuvToStr",
            "_ZN13CAudioManager11onPlayVoiceEPc",
            "_ZN13CAudioManager9PlayVoiceEPhiii",
        ):
            s = next(s for s in symbols if s.name == name)
            b = readva(s["st_value"], s["st_size"])
            md = Cs(CS_ARCH_MIPS, CS_MODE_MIPS32 | CS_MODE_LITTLE_ENDIAN)
            lines = []
            for ins in md.disasm(b, s["st_value"]):
                extra = ""
                if ins.mnemonic in ("jal", "j"):
                    try:
                        extra = byaddr.get(int(ins.op_str, 16), "")
                    except ValueError:
                        pass
                lines.append(f"{ins.address:08x}: {ins.mnemonic:9s} {ins.op_str:32s} {extra}")
            (root / f"{model}-{name}.asm.txt").write_text("\n".join(lines))
            rows.append(
                {
                    "model": model,
                    "function": name,
                    "va": hex(s["st_value"]),
                    "bytes": len(b),
                    "sha256": hashlib.sha256(b).hexdigest(),
                }
            )
(root / "native-functions.json").write_text(json.dumps(rows, indent=2))
print(json.dumps(rows, indent=2))
