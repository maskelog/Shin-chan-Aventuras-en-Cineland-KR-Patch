"""Build the variable-size, 8x16 Korean 4bpp dialogue font extension."""

from pathlib import Path
import struct

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent
LATIN_SLOT_COUNT = 128
# Text words reserve bit 15 for terminators; the renderer uses the full
# remaining value as its font index.
MAX_KOREAN_SLOTS = 0x8000 - LATIN_SLOT_COUNT
# Menu words use bits 9-11 as renderer commands, so their visible glyph index
# must stay below 0x80. These low slots are not referenced by any translated
# visible Latin glyph and are loaded through the Korean marker hook.
MENU_GLYPH_SLOTS = (
    13, 16, 20, 21, 24, 27, 31, 33, 35, 36, 38, 39, 40, 41, 42, 43, 44,
    45, 47, 48, 49, 50, 51, 52, 53, 55, 57, 58, 59, 60, 61, 62, 63, 64,
    65, 66, 67, 68, 69, 70, 71, 72, 73, 74, 75, 76, 77, 78, 79, 80, 81,
    82, 83, 84, 86, 87, 88, 89, 90, 92, 94, 96, 99, 102, 103, 104, 105,
    106, 107,
)

# The dialogue renderer marks a Korean glyph word as `0x4000 | (0x80 + index)`.
# The original engine's word reader treats any word with `(word & 0xE00) ==
# 0x200` as a control/compression code and silently drops it instead of
# drawing it -- the same bits-9-11 command scheme that forces MENU_GLYPH_SLOTS
# to stay below 0x80 above. For dialogue words the marker bit (0x4000) doesn't
# touch bits 9-11, so this reduces to a trap on the raw index range
# `0x80 + index` in `[0x200, 0x3FF]`, i.e. `index` in `[384, 895]`. Any real
# glyph landing there is invisible even though it's read from ROM correctly.
# Padding that range out with unused placeholder codepoints before assigning
# real glyphs pushes every real character past the trap.
DANGEROUS_INDEX_START = 384
DANGEROUS_INDEX_COUNT = 512
_PADDING_BASE = 0xE000  # Unicode Private Use Area; never appears in real text


def collect_glyphs():
    glyphs = []
    seen = set()
    for path in sorted((ROOT / "Translation").rglob("*.txt")):
        for char in path.read_text(encoding="utf-8", errors="strict"):
            if "\uac00" <= char <= "\ud7a3" and char not in seen:
                if len(glyphs) == DANGEROUS_INDEX_START:
                    for pad_i in range(DANGEROUS_INDEX_COUNT):
                        glyphs.append(chr(_PADDING_BASE + pad_i))
                seen.add(char)
                glyphs.append(char)
    if len(glyphs) > MAX_KOREAN_SLOTS:
        raise RuntimeError(
            f"Korean font uses {len(glyphs)} glyphs, but only {MAX_KOREAN_SLOTS} slots are available"
        )
    return "".join(glyphs)


def collect_menu_glyphs():
    glyphs = sorted({
        char
        for path in (ROOT / "Translation" / "Menu").glob("*.txt")
        for char in path.read_text(encoding="utf-8", errors="strict")
        if "\uac00" <= char <= "\ud7a3"
    })
    if len(glyphs) > len(MENU_GLYPH_SLOTS):
        raise RuntimeError(
            f"Menu font uses {len(glyphs)} Korean glyphs, but only "
            f"{len(MENU_GLYPH_SLOTS)} safe low slots are reserved"
        )
    return "".join(glyphs)


def render_mask(font, char):
    # Keep the source raster at the native 8px cell width. Horizontal
    # compression makes adjacent Korean strokes merge and hurts readability.
    image = Image.new("L", (9, 16), 0)
    draw = ImageDraw.Draw(image)
    draw.fontmode = "1"
    box = draw.textbbox((0, 0), char, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    draw.text(
        ((9 - w) // 2 - box[0], (16 - h) // 2 - box[1]),
        char,
        fill=255,
        font=font,
    )
    # Keep native pixels; discard only the outermost column when the 9px
    # raster exceeds the game's fixed 8px cell.
    return image.crop((0, 0, 8, 16))


def make_glyph(font, char, solid_ink=None):
    image = render_mask(font, char)
    data = bytearray()
    for y in range(16):
        for x in range(0, 8, 2):
            pa = image.getpixel((x, y))
            pb = image.getpixel((x + 1, y))
            a = solid_ink if pa >= 32 and solid_ink is not None else (3 if pa >= 160 else (2 if pa >= 32 else 1))
            b = solid_ink if pb >= 32 and solid_ink is not None else (3 if pb >= 160 else (2 if pb >= 32 else 1))
            data.append(a | (b << 4))
    return bytes(data)


def main():
    font = ImageFont.truetype(r"C:\\Windows\\Fonts\\HANDotumB.ttf", 9)
    used_glyphs = collect_glyphs()
    menu_glyphs = collect_menu_glyphs()
    glyphs = used_glyphs
    out = b"".join(make_glyph(font, char) for char in glyphs)
    # Menu text uses the same dark ink index as the original Latin font. Keep
    # the aliases solid so small Hangul strokes do not fade into the panel.
    (ROOT / "korean_font.bin").write_bytes(out)
    clean_rom = (ROOT / "rom_clean.gba").read_bytes()
    latin_font = bytearray(clean_rom[0xA8CEC : 0xA8CEC + (LATIN_SLOT_COUNT * 64)])
    if len(latin_font) != LATIN_SLOT_COUNT * 64:
        raise RuntimeError("The clean ROM does not contain the expected Latin font")
    for slot, char in zip(MENU_GLYPH_SLOTS, menu_glyphs):
        latin_font[slot * 64 : (slot + 1) * 64] = make_glyph(font, char, solid_ink=2)
    (ROOT / "dialogue_font.bin").write_bytes(bytes(latin_font) + out)
    (ROOT / "menu_glyph_map.txt").write_text(
        "".join(f"{slot}\t{char}\n" for slot, char in zip(MENU_GLYPH_SLOTS, menu_glyphs)),
        encoding="utf-8",
    )
    (ROOT / "korean_map.bin").write_bytes(
        b"".join(struct.pack("<H", 0x80 + index) for index in range(LATIN_SLOT_COUNT))
    )
    (ROOT / "korean_glyphs.txt").write_text(glyphs, encoding="utf-8")

    rows = max(1, (len(glyphs) + 15) // 16)
    sheet = Image.new("L", (16 * 8, rows * 16), 0)
    for index, char in enumerate(glyphs):
        cell = render_mask(font, char)
        sheet.paste(cell, ((index % 16) * 8, (index // 16) * 16))
    sheet.save(ROOT / "korean_font_check.png")
    print(
        f"Built {len(used_glyphs)} Korean glyphs ({len(out)} bytes), "
        f"including {len(menu_glyphs)} marked dark menu aliases"
    )


if __name__ == "__main__":
    main()


