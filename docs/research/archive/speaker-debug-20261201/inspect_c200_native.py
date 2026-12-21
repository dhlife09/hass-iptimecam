from pathlib import Path
import struct
from elftools.elf.elffile import ELFFile
from capstone import Cs, CS_ARCH_MIPS, CS_MODE_MIPS32, CS_MODE_LITTLE_ENDIAN
import re

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "firmware/c200-rootfs"
for rel in ["usr/www/cgi/iux_set.cgi", "opt/app/bin/Challenge"]:
    path = ROOT / rel
    with path.open("rb") as f:
        elf = ELFFile(f)
        symbols = list(elf.get_section_by_name(".dynsym").iter_symbols())
        print(
            rel,
            [
                (s.name, hex(s["st_value"]), s["st_size"])
                for s in symbols
                if re.search(r"voice|audio|main|upload|file", s.name, re.I)
            ][:90],
        )
        segs = [s for s in elf.iter_segments() if s["p_type"] == "PT_LOAD"]

        def readva(va, n):
            for s in segs:
                if s["p_vaddr"] <= va < s["p_vaddr"] + s["p_filesz"]:
                    f.seek(s["p_offset"] + va - s["p_vaddr"])
                    return f.read(min(n, s["p_filesz"] - (va - s["p_vaddr"])))
            return b""

        gp = struct.unpack("<I", elf.get_section_by_name(".reginfo").data()[-4:])[0]
        dyn = {
            t.entry.d_tag: t.entry.d_val for t in elf.get_section_by_name(".dynamic").iter_tags()
        }
        got = elf.get_section_by_name(".got")["sh_addr"]
        gotnames = {
            got + 4 * (dyn["DT_MIPS_LOCAL_GOTNO"] + i - dyn["DT_MIPS_GOTSYM"]): s.name
            for i, s in enumerate(symbols)
            if i >= dyn["DT_MIPS_GOTSYM"]
        }
        names = {s["st_value"]: s.name for s in symbols if s["st_value"]}
        code = elf.get_section_by_name(".text")
        regs = {}
        lines = []
        md = Cs(CS_ARCH_MIPS, CS_MODE_MIPS32 | CS_MODE_LITTLE_ENDIAN)
        md.skipdata = True
        for ins in md.disasm(code.data(), code["sh_addr"]):
            extra = []
            args = ins.op_str.split(", ")
            if ins.address in names:
                extra.append("FUNCTION " + names[ins.address])
                regs = {}
            if ins.mnemonic == "lui" and len(args) == 2:
                regs[args[0]] = int(args[1], 0) << 16
            elif ins.mnemonic == "lw" and len(args) == 2:
                m = re.fullmatch(r"(-?0x[0-9a-f]+|-?\d+)\(\$gp\)", args[1])
                if m:
                    ptr = gp + int(m[1], 0)
                    data = readva(ptr, 4)
                    if len(data) == 4:
                        val = struct.unpack("<I", data)[0]
                        regs[args[0]] = val
                        extra.append(gotnames.get(ptr, names.get(val, hex(val))))
            elif ins.mnemonic == "addiu" and len(args) == 3 and args[1] in regs:
                val = regs[args[1]] + int(args[2], 0)
                regs[args[0]] = val
                raw = readva(val, 180).split(b"\0")[0]
                if len(raw) > 2 and all(32 <= b < 127 or b in (10, 13, 9) for b in raw):
                    extra.append(repr(raw.decode()))
            elif ins.mnemonic == "move" and len(args) == 2:
                if args[1] in regs:
                    regs[args[0]] = regs[args[1]]
                else:
                    regs.pop(args[0], None)
            elif ins.mnemonic in ("jalr", "jal"):
                if ins.mnemonic == "jal":
                    extra.append(names.get(int(args[0], 0), ""))
                regs = {}
            lines.append(
                f"{ins.address:08x}: {ins.mnemonic:9s} {ins.op_str:35s} " + " | ".join(extra)
            )
        out = HERE / ("c200-" + path.name + ".annotated.asm")
        out.write_text("\n".join(lines), encoding="utf-8")
        print("Saved", out.name, "gp", hex(gp))
