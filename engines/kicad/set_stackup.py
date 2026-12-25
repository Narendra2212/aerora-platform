import re, shutil, difflib, pathlib

PCB = pathlib.Path(r"C:\Users\aa\Downloads\MP2-ESC-main\MP2-ESC-main\Kicad_Project\CCC_ESC.kicad_pcb")
THICK = {"F.Cu": 0.07, "In1.Cu": 0.035, "In2.Cu": 0.035, "B.Cu": 0.07,
         "dielectric 1": 0.10, "dielectric 2": 0.77, "dielectric 3": 0.10}
TOTAL = 1.2   # mm, solder mask included (that is how KiCad sums it)

def close(s, i):
    d = 0; q = False
    for j in range(i, len(s)):
        c = s[j]
        if c == '"' and s[j-1] != '\\': q = not q
        elif not q:
            if c == '(': d += 1
            elif c == ')':
                d -= 1
                if d == 0: return j + 1
    raise SystemExit("unbalanced parentheses - nothing written")

raw = PCB.read_bytes().decode("utf-8")
bak = PCB.with_name(PCB.name + ".pre_stackup")
if bak.exists(): raise SystemExit(f"{bak.name} already exists - rename it first")
n_fp = raw.count('(footprint "')

# 1. page size
txt, n = re.subn(r'\(paper\s+"A4"\)', '(paper "A3")', raw, count=1)
if n != 1: raise SystemExit('(paper "A4") not found - nothing written')

# 2. total thickness in (general ...)
g0 = txt.find("(general"); g1 = close(txt, g0)
gen, n = re.subn(r'\(thickness\s+[0-9.]+\)', f'(thickness {TOTAL})', txt[g0:g1], count=1)
if n != 1: raise SystemExit("general thickness not found - nothing written")
txt = txt[:g0] + gen + txt[g1:]

# 3. stackup layer thicknesses
s0 = txt.find("(stackup")
if s0 < 0: raise SystemExit("no stackup block - nothing written")
s1 = close(txt, s0); block = txt[s0:s1]
edits, found = [], set()
for m in re.finditer(r'\(layer\s+"([^"]+)"', block):
    name = m.group(1)
    if name not in THICK: continue
    a = m.start(); b = close(block, a)
    new, n = re.subn(r'\(thickness\s+[-0-9.eE]+\)', f'(thickness {THICK[name]})', block[a:b], count=1)
    if n != 1: raise SystemExit(f"no thickness in layer {name} - nothing written")
    edits.append((a, b, new)); found.add(name)
if found != set(THICK): raise SystemExit(f"missing stackup layers {sorted(set(THICK)-found)} - nothing written")
for a, b, new in reversed(edits): block = block[:a] + new + block[b:]
total = sum(float(x) for x in re.findall(r'\(thickness\s+([0-9.]+)\)', block))
if abs(total - TOTAL) > 1e-6:
    raise SystemExit(f"stackup sums to {total:.4f} mm, not {TOTAL} - nothing written. Send me this number.")
txt = txt[:s0] + block + txt[s1:]

# checks, then write
end = close(txt, txt.index("("))
if txt[end:].strip() or txt.count('(footprint "') != n_fp: raise SystemExit("sanity check failed - nothing written")
shutil.copy2(PCB, bak)
PCB.write_bytes(txt.encode("utf-8"))
for l in difflib.unified_diff(raw.splitlines(), txt.splitlines(), lineterm="", n=0):
    if l[:1] in "+-" and l[:3] not in ("+++", "---"): print(l)
print("done; backup:", bak.name)