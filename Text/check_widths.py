import re
from pathlib import Path
root = Path('Translation/Plot')
glyphs = Path('korean_glyphs.txt').read_text(encoding='utf-8')
base = {c: 0x80+i for i,c in enumerate(glyphs) if c != ' '}

def visible_len(line):
    line = re.sub(r'\[[^\]]+\]', '', line)
    n = 0
    for ch in line:
        if ch == '\n': continue
        n += 1
    return n

bad = []
for f in sorted(root.glob('*.txt')):
    text = f.read_text(encoding='utf-8')
    for i, line in enumerate(text.splitlines()):
        toks = re.findall(r'\[0x80[0-9a-fA-F]{2}\]', line)
        if not toks or not line.rstrip().endswith(toks[-1]):
            bad.append((f.name, i+1, 'terminator', line))
            continue
        vlen = visible_len(line)
        if vlen > 25:
            bad.append((f.name, i+1, f'width={vlen}', line))
print(len(bad))
for b in bad[:60]:
    print(b)
