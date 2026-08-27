# Devlog

## 2026-08-27 — Korean dialogue silently drops specific glyphs (root cause found + fixed)

### Symptom
Random individual Korean characters vanish from dialogue boxes at runtime, e.g.:
- `직접 즐길 수 있다!` → renders as `직 길 수 있다!` (drops 접, 즐)
- `이런 게 생겼다니...` → renders as `이런 게 생다니...` (drops 겼)

Font tiles and ROM text encoding were independently verified correct (`Text/verify_korean_gates.py`
passes, and the raw font bytes decode to the right glyph shapes). The bug is purely in the base
game's runtime text-copy routine at ROM address `0x08009970` (the function that copies the word
stream into the small render-side character buffer before drawing).

### Root cause
That routine is a straight port of the original Spanish/English text engine, which reserves a
bit-pattern in each 16-bit text word as a control/compression signal:

```
if (word & 0xE00) == 0x200:
    skip this word entirely (treated as a control code, not a glyph)
```

Our Korean extension packs each glyph as `0x4000 | (0x80 + glyph_index)` (bit14 = "use the
Korean/combined font", low bits = index into `Text/korean_glyphs.txt`). The `0xE00` mask only
looks at bits 9–11, which the `0x4000` marker bit doesn't touch — so this reduces to a condition
on the raw glyph index:

```
(0x80 + glyph_index) & 0xE00 == 0x200   <=>   384 <= glyph_index <= 895
```

**Any Korean glyph whose position in `korean_glyphs.txt` falls in `[384, 895]` gets silently
skipped by the original engine's control-code check**, regardless of surrounding text length or
line width. At the time of the fix, 379 of the 763 glyphs then in use fell in that range —
roughly half the font. This is a single systemic bug, not something tied to specific characters
or lines; earlier attempts to "fix" it by shortening/rewording individual lines were addressing
the wrong variable and did not work (confirmed empirically: `직접 즐길 수 있다!` still dropped `즐`
even after shortening the line to fit under any plausible width cap).

Confirmed via a live Mesen2 Lua trace (`debug_glyph_trace.lua`, temporary, not committed) hooking
`0x08009970` (copy entry), `0x08009AAE` (array write), `0x0900DEC0` (Korean glyph DMA hook), and
`0x08009A22` (length-reset transition). The trace showed the ROM word for 접/즐/겼 being read
correctly during the width-measurement pass, then never appearing in any `ARRAY_WRITE` event for
the render buffer — i.e. dropped inside `0x08009970` itself. Disassembly of that function
(via capstone against the ROM directly, since Mesen's built-in `disassemble` MCP tool is
currently broken — crashes the adapter on some inputs) located the exact branch:

```
0x08009A80: movs r1, #0xE0
0x08009A82: lsls r1, r1, #4      ; r1 = 0xE00
0x08009A86: adds r1, r2, #0
0x08009A88: ands r1, r0          ; r1 = source_word & 0xE00
0x08009A8A: movs r0, #0x80
0x08009A8C: lsls r0, r0, #2      ; r0 = 0x200
0x08009A92: cmp r1, r0
0x08009A94: beq 0x8009b20        ; equal -> skip straight to loop continuation, no array write
```

### Fix
`Text/korean_font.py`'s `collect_glyphs()` now inserts 512 unused placeholder glyphs (Unicode
Private Use Area codepoints, `U+E000..U+E1FF`, which never appear in real translation text) right
before the 384th real glyph. This pushes every real character that would have landed in the
dangerous `[384, 895]` index band up to `896+`, which is safe (verified no other collision band
exists within our realistic glyph-count range — the next `(word & 0xE00) == 0x200` band doesn't
recur until index ~2432, far past our ~1300-glyph total including padding). No ASM patch needed;
the game's original routine is left untouched, and any future new Korean character added to the
translation is automatically safe regardless of where it happens to land in scan order.

### Debugging notes for next time
- `mcp__emucap-control__disassemble` crashes the Mesen adapter process on at least some inputs —
  avoid it; disassemble ROM bytes directly with `capstone` (`CS_ARCH_ARM, CS_MODE_THUMB`) instead.
- The text engine redraws the *entire* visible prefix from scratch every frame (typewriter
  effect), so naive per-event Lua/MCP tracing balloons quadratically. Log to a file
  (`io.open`/`io.write` works fine in Mesen2's Lua sandbox) and grep for the last `LENGTH_RESET`
  before the box you care about, rather than reading the live console.
- Mesen2's Lua API is `emu.getCpuState()` for CPU registers — **not** `emu.getState()`, which
  covers PPU/APU/timers/etc. but has no `cpu` key at all. `emu.callbackType.exec/read/write` (not
  `emu.memCallbackType`, which is a BizHawk-ism).
- The emucap-control MCP bridge can silently drop its transport connection after the session sits
  idle for a long time (hours); `status` then reports `connected:false` forever and `launch`
  refuses to reattach without `replace:true` (which kills and restarts Mesen, losing any
  manually-loaded Script Window state). No in-place recovery was found this session.
