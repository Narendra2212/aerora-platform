import re, shutil, pathlib

SCH = pathlib.Path(r"C:\Users\aa\Downloads\MP2-ESC-main\MP2-ESC-main\Kicad_Project\CCC_ESC.kicad_sch")
REFS = ["D10"] + [f"D{n}" for n in range(12, 30)]          # D10, D12..D29 = 19 parts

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

txt = SCH.read_bytes().decode("utf-8")
bak = SCH.with_name(SCH.name + ".pre_dnp")
if bak.exists(): raise SystemExit(f"{bak.name} already exists - rename it first")
n_sym = len(re.findall(r'\(symbol\s', txt))
lib_end = close(txt, txt.index("(lib_symbols"))          # instances come after this
edits = []
for ref in REFS:
    hits = [m.start() for m in re.finditer(r'\(property\s+"Reference"\s+"%s"' % re.escape(ref), txt) if m.start() > lib_end]
    if len(hits) != 1: raise SystemExit(f"{ref}: found {len(hits)} instances, expected 1 - nothing written")
    a = max(m.start() for m in re.finditer(r'\(symbol\s', txt[:hits[0]]) if m.start() > lib_end)
    b = close(txt, a)
    blk = txt[a:b]
    if "(dnp yes)" in blk: print(ref, "already DNP"); continue
    if blk.count("(dnp no)") != 1: raise SystemExit(f"{ref}: no single (dnp no) in its block - nothing written")
    edits.append((a, b, blk.replace("(dnp no)", "(dnp yes)")))
for a, b, new in sorted(edits, reverse=True): txt = txt[:a] + new + txt[b:]
end = close(txt, txt.index("("))
if txt[end:].strip() or len(re.findall(r'\(symbol\s', txt)) != n_sym: raise SystemExit("sanity check failed - nothing written")
shutil.copy2(SCH, bak)
SCH.write_bytes(txt.encode("utf-8"))
print("set DNP on", len(edits), "symbols; backup:", bak.name)