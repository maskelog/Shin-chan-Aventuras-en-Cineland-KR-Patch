#!/usr/bin/env python3
"""Post-build verifier for this project's 16-bit GBA Korean text tables.

The verifier is deliberately read-only.  It reads ``parser.py`` through the
Python AST (never imports it, because importing that module rebuilds Parsed/),
then compares Translation, Parsed, fixed ROM pointer tables, and the final ROM.
It prints one JSON report followed by ``VERDICT: PASS`` or ``VERDICT: FAIL``.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import struct
import sys
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
TEXT = ROOT / "Text"
ROM_PATH = ROOT / "rom_translated.gba"
CPU_ROM_BASE = 0x08000000
MAX_LAST_STRING_BYTES = 0x1000
SAMPLE_LIMIT = 30


@dataclass(frozen=True)
class TableSpec:
    name: str
    offset: int
    count: int
    nested: bool


TABLES = (
    TableSpec("ItemGet", 4857864, 119, True),
    TableSpec("Menu", 4801544, 80, False),
    TableSpec("Names", 4842720, 35, False),
    TableSpec("NPC", 4853612, 706, True),
    TableSpec("Plot", 4869340, 630, True),
)

KOREAN_RENDER_MARKER = 0x4000


@dataclass
class FailureLog:
    count: int = 0
    samples: list[dict[str, Any]] = field(default_factory=list)

    def add(self, **detail: Any) -> None:
        self.count += 1
        if len(self.samples) < SAMPLE_LIMIT:
            self.samples.append(detail)


@dataclass
class Entry:
    table: str
    file: str
    line_no: int
    source: str
    expected: list[int]
    token_words: list[tuple[int, int, str]]
    pointer: int
    pointer_offset: int

    @property
    def id(self) -> str:
        return f"{self.table}/{self.file}:{self.line_no}"


def load_literal_dicts() -> tuple[dict[str, str], dict[str, str]]:
    """Safely obtain parser.py's literal maps without executing parser.py."""
    # The legacy parser has harmless non-raw Windows-path string escapes;
    # suppress only its AST parse warnings so verifier output stays JSON-only.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        module = ast.parse((TEXT / "parser.py").read_text(encoding="utf-8"))
    found: dict[str, dict[str, str]] = {}
    for node in module.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id in {"characterDict", "codeDic"}:
                value = ast.literal_eval(node.value)
                if not isinstance(value, dict) or not all(
                    isinstance(k, str) and isinstance(v, str) for k, v in value.items()
                ):
                    raise ValueError(f"parser.py {target.id} is not a literal string dictionary")
                found[target.id] = value
    if set(found) != {"characterDict", "codeDic"}:
        raise ValueError("parser.py characterDict/codeDic literals were not found")
    return found["characterDict"], found["codeDic"]


def build_codec() -> tuple[dict[str, int], dict[str, int], set[str], dict[int, str], set[str], set[str]]:
    raw_chars, raw_controls = load_literal_dicts()
    glyphs = (TEXT / "korean_glyphs.txt").read_text(encoding="utf-8")

    # Exactly mirror parser.py: the index is the file position and literal
    # spaces do not receive a Korean slot.
    for index, char in enumerate(glyphs):
        if char != " ":
            raw_chars[char] = f" {0x80 + index}"

    # parser.py contains a newline sentinel for its line-oriented reader.  A
    # Translation line is already split before verification, so it has no u16
    # representation here.
    codec = {
        token: int(value.strip(), 0)
        for token, value in raw_chars.items()
        if token != "\n" and value.strip()
    }
    menu_codec = dict(codec)
    for raw in (TEXT / "menu_glyph_map.txt").read_text(encoding="utf-8").splitlines():
        slot, char = raw.split("\t", 1)
        menu_codec[char] = int(slot)
    control_tokens = set(raw_controls)
    return (
        codec,
        menu_codec,
        control_tokens,
        make_decode_map(codec, glyphs),
        set(codec) - control_tokens,
        set(menu_codec) - control_tokens,
    )


def make_decode_map(codec: dict[str, int], glyphs: str) -> dict[int, str]:
    """Build a diagnostic decoder; ambiguous legacy aliases stay numeric."""
    inverse: dict[int, list[str]] = defaultdict(list)
    for token, word in codec.items():
        if token.startswith("[0x"):
            continue
        inverse[word].append(token)
    decoded: dict[int, str] = {}
    for word, tokens in inverse.items():
        if len(tokens) == 1:
            decoded[word] = tokens[0]
    for index, char in enumerate(glyphs):
        if char != " ":
            decoded[0x80 + index] = char
    return decoded


def source_words(source: str, codec: dict[str, int], control_tokens: set[str], marked_tokens: set[str] | None = None) -> tuple[list[int], list[tuple[int, int, str]], list[str]]:
    """Mirror parser.py's greedy token scan and retain source-control positions."""
    words: list[int] = []
    token_words: list[tuple[int, int, str]] = []
    unsupported: list[str] = []
    sample = ""
    for char in source:
        sample += char
        if sample in codec:
            word_index = len(words)
            word = codec[sample]
            if marked_tokens is not None and sample in marked_tokens:
                word |= KOREAN_RENDER_MARKER
            words.append(word)
            if sample in control_tokens:
                try:
                    raw_value = int(sample[1:-1], 0)
                except ValueError:
                    unsupported.append(sample)
                else:
                    token_words.append((word_index, raw_value, sample))
            sample = ""
    if sample:
        unsupported.append(sample)
    return words, token_words, unsupported


def parse_short_stream(path: Path) -> tuple[list[list[int]], list[str]]:
    streams: list[list[int]] = []
    errors: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\s*SHORT(?:\s+(.*))?$", raw)
        if not match:
            continue
        values = (match.group(1) or "").split()
        try:
            streams.append([int(value, 0) for value in values])
        except ValueError as exc:
            errors.append(f"{path.name}: invalid SHORT value ({exc})")
    return streams, errors


def pointer_to_offset(pointer: int, rom_size: int) -> int | None:
    if CPU_ROM_BASE <= pointer < CPU_ROM_BASE + rom_size:
        return pointer - CPU_ROM_BASE
    return None


def read_u32(rom: bytes, offset: int) -> int | None:
    if offset < 0 or offset + 4 > len(rom):
        return None
    return struct.unpack_from("<I", rom, offset)[0]


def read_words_to_terminator(rom: bytes, start: int, boundary: int) -> tuple[list[int], int | None]:
    words: list[int] = []
    pos = start
    while pos + 2 <= boundary:
        word = struct.unpack_from("<H", rom, pos)[0]
        words.append(word)
        pos += 2
        if word & 0x8000:
            return words, pos
    return words, None


def render_words(words: list[int], decode_map: dict[int, str]) -> str:
    rendered: list[str] = []
    for word in words:
        if word & 0x8000:
            rendered.append(f"[0x{word:04x}]")
        else:
            rendered.append(decode_map.get(word, f"<0x{word:04x}>"))
    return "".join(rendered)


def is_ignored_menu(path: Path) -> bool:
    # parser.py intends to omit exactly this sentinel; strip newline/CR only.
    return path.read_text(encoding="utf-8").rstrip("\r\n") == "j[0xea00]"


def fail_detail(entry: Entry, **detail: Any) -> dict[str, Any]:
    return {"entry": entry.id, "rom_offset": f"0x{entry.pointer_offset:X}", **detail}


def verify() -> dict[str, Any]:
    codec, menu_codec, control_tokens, decode_map, glyph_tokens, menu_glyph_tokens = build_codec()
    rom = ROM_PATH.read_bytes()
    gates = {name: FailureLog() for name in ("T1", "T2", "T3", "T4", "T5")}
    parsed_failures = FailureLog()
    table_summary: dict[str, Any] = {}
    entries: list[Entry] = []
    pointer_failures = gates["T3"]

    for spec in TABLES:
        translation_dir = TEXT / "Translation" / spec.name
        parsed_dir = TEXT / "Parsed" / spec.name
        files = sorted(translation_dir.glob("*.txt"), key=lambda p: int(p.stem))
        table_info: dict[str, Any] = {
            "expected_files": spec.count,
            "translation_files": len(files),
            "parsed_files": len(list(parsed_dir.glob("*.txt"))),
            "ignored": 0,
            "entries": 0,
        }
        table_summary[spec.name] = table_info
        if len(files) != spec.count:
            pointer_failures.add(table=spec.name, error="translation file count", expected=spec.count, actual=len(files))
        if spec.offset + spec.count * 4 > len(rom):
            pointer_failures.add(table=spec.name, error="fixed pointer table exceeds ROM", offset=spec.offset)
            continue

        for index, path in enumerate(files):
            if spec.name == "Menu" and is_ignored_menu(path):
                table_info["ignored"] += 1
                if (parsed_dir / path.name).exists():
                    parsed_failures.add(entry=f"Menu/{path.name}", error="ignored menu sentinel has Parsed output")
                continue

            source_lines = path.read_text(encoding="utf-8").splitlines()
            if not spec.nested and len(source_lines) != 1:
                pointer_failures.add(table=spec.name, file=path.name, error="direct table file must contain exactly one line", lines=len(source_lines))
                continue

            expected_lines: list[tuple[str, list[int], list[tuple[int, int, str]]]] = []
            for line_no, source in enumerate(source_lines, 1):
                if spec.name == "Menu":
                    active_codec = menu_codec
                    marked_tokens = menu_glyph_tokens
                else:
                    active_codec = codec
                    marked_tokens = glyph_tokens if spec.name in {"ItemGet", "NPC", "Plot", "Names"} else None
                expected, token_words, unsupported = source_words(source, active_codec, control_tokens, marked_tokens)
                expected_lines.append((source, expected, token_words))
                if unsupported:
                    gates["T2"].add(table=spec.name, file=path.name, line=line_no, error="unsupported source token", token="".join(unsupported))
                if not any(word & 0x8000 for word in expected):
                    gates["T1"].add(table=spec.name, file=path.name, line=line_no, error="Translation line lacks bit15 terminator")

            parsed_path = parsed_dir / path.name
            if not parsed_path.exists():
                parsed_failures.add(entry=f"{spec.name}/{path.name}", error="missing Parsed file")
            else:
                parsed_streams, parse_errors = parse_short_stream(parsed_path)
                for error in parse_errors:
                    parsed_failures.add(entry=f"{spec.name}/{path.name}", error=error)
                if len(parsed_streams) != len(expected_lines):
                    parsed_failures.add(entry=f"{spec.name}/{path.name}", error="Parsed SHORT line count", expected=len(expected_lines), actual=len(parsed_streams))
                for line_index, (_, expected, _) in enumerate(expected_lines):
                    if line_index >= len(parsed_streams) or parsed_streams[line_index] != expected:
                        parsed_failures.add(entry=f"{spec.name}/{path.name}:{line_index + 1}", error="Parsed stream differs from Translation encoding")
                if spec.nested:
                    parsed_text = parsed_path.read_text(encoding="utf-8")
                    label = f"{spec.name}{index}"
                    if len(re.findall(rf"^POIN\s+{re.escape(label)}_\d+\s*$", parsed_text, re.M)) != len(expected_lines):
                        parsed_failures.add(entry=f"{spec.name}/{path.name}", error="nested Parsed pointer count")
                    if not re.search(r"^WORD\s+0\s*$", parsed_text, re.M):
                        parsed_failures.add(entry=f"{spec.name}/{path.name}", error="nested Parsed missing WORD 0")

            fixed_slot = spec.offset + index * 4
            fixed_pointer = read_u32(rom, fixed_slot)
            if fixed_pointer is None:
                pointer_failures.add(table=spec.name, file=path.name, error="cannot read fixed pointer")
                continue
            if fixed_pointer & 3:
                pointer_failures.add(table=spec.name, file=path.name, error="fixed pointer is not 4-byte aligned", pointer=f"0x{fixed_pointer:08X}")
            fixed_offset = pointer_to_offset(fixed_pointer, len(rom))
            if fixed_offset is None:
                pointer_failures.add(table=spec.name, file=path.name, error="fixed pointer outside ROM", pointer=f"0x{fixed_pointer:08X}")
                continue

            line_pointers: list[int] = []
            if spec.nested:
                needed = (len(expected_lines) + 1) * 4
                if fixed_offset + needed > len(rom):
                    pointer_failures.add(table=spec.name, file=path.name, error="nested pointer table exceeds ROM")
                    continue
                for line_index in range(len(expected_lines)):
                    value = read_u32(rom, fixed_offset + line_index * 4)
                    assert value is not None
                    line_pointers.append(value)
                sentinel = read_u32(rom, fixed_offset + len(expected_lines) * 4)
                if sentinel != 0:
                    pointer_failures.add(table=spec.name, file=path.name, error="nested pointer table missing zero sentinel", actual=f"0x{(sentinel or 0):08X}")
            else:
                line_pointers = [fixed_pointer]

            for line_index, (source, expected, token_words) in enumerate(expected_lines):
                pointer = line_pointers[line_index] if line_index < len(line_pointers) else 0
                if pointer & 1:
                    pointer_failures.add(table=spec.name, file=path.name, line=line_index + 1, error="string pointer is not 2-byte aligned", pointer=f"0x{pointer:08X}")
                pointer_offset = pointer_to_offset(pointer, len(rom))
                if pointer_offset is None:
                    pointer_failures.add(table=spec.name, file=path.name, line=line_index + 1, error="string pointer outside ROM", pointer=f"0x{pointer:08X}")
                    continue
                entries.append(Entry(spec.name, path.name, line_index + 1, source, expected, token_words, pointer, pointer_offset))
                table_info["entries"] += 1

    # A string may only end before the next string start.  That gives T1 a
    # real boundary and catches a lost terminator that would merge neighbours.
    starts = sorted({entry.pointer_offset for entry in entries})
    next_start: dict[int, int] = {}
    for index, start in enumerate(starts):
        next_start[start] = starts[index + 1] if index + 1 < len(starts) else min(len(rom), start + MAX_LAST_STRING_BYTES)

    intervals: list[tuple[int, int, Entry]] = []
    for entry in entries:
        boundary = next_start[entry.pointer_offset]
        words, end = read_words_to_terminator(rom, entry.pointer_offset, boundary)
        if end is None:
            gates["T1"].add(**fail_detail(entry, error="ROM terminator absent before next string boundary", boundary=f"0x{boundary:X}"))
            continue
        intervals.append((entry.pointer_offset, end, entry))
        if words != entry.expected:
            gates["T2"].add(**fail_detail(
                entry,
                error="ROM word stream differs from Translation encoding",
                source=entry.source,
                expected_words=[f"0x{x:04X}" for x in entry.expected],
                actual_words=[f"0x{x:04X}" for x in words],
                decoded_rom=render_words(words, decode_map),
            ))
        for word_index, raw_value, token in entry.token_words:
            actual = words[word_index] if word_index < len(words) else None
            if actual != raw_value:
                detail = fail_detail(
                    entry,
                    error="control token value changed",
                    token=token,
                    expected=f"0x{raw_value:04X}",
                    actual=None if actual is None else f"0x{actual:04X}",
                )
                # T2 promises an exact Translation round-trip *including
                # control tokens*.  Parser aliases can make its numeric stream
                # look equal while still changing the source token, so record
                # the same concrete violation in both gates.
                gates["T2"].add(**detail)
                gates["T5"].add(**detail)

    intervals.sort(key=lambda item: (item[0], item[1], item[2].id))
    previous: tuple[int, int, Entry] | None = None
    for current in intervals:
        if previous is not None and current[0] < previous[1]:
            gates["T4"].add(
                first=previous[2].id,
                second=current[2].id,
                first_range=f"0x{previous[0]:X}-0x{previous[1]:X}",
                second_range=f"0x{current[0]:X}-0x{current[1]:X}",
                error="string ranges overlap or merged",
            )
        if previous is None or current[1] > previous[1]:
            previous = current

    # Parsed is a required input to this project even though the five gates
    # concern final ROM safety.  Make it visible and make its failures fail T3.
    if parsed_failures.count:
        gates["T3"].count += parsed_failures.count
        remaining = SAMPLE_LIMIT - len(gates["T3"].samples)
        gates["T3"].samples.extend(
            {"parsed_structure": item} for item in parsed_failures.samples[:max(0, remaining)]
        )

    gate_report = {
        gate: {"status": "pass" if log.count == 0 else "fail", "failures": log.count, "samples": log.samples}
        for gate, log in gates.items()
    }
    verdict = "pass" if all(log.count == 0 for log in gates.values()) else "fail"
    return {
        "tool": "krpatch-verify",
        "rom": str(ROM_PATH),
        "rom_size": len(rom),
        "rom_sha256": hashlib.sha256(rom).hexdigest(),
        "tables": table_summary,
        "entries_checked": len(entries),
        "parsed_validation": {"failures": parsed_failures.count, "samples": parsed_failures.samples},
        "gates": gate_report,
        "verdict": verdict,
    }


def main() -> int:
    try:
        report = verify()
    except Exception as exc:  # Always produce a machine-readable failure report.
        report = {"tool": "krpatch-verify", "verdict": "fail", "fatal": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"VERDICT: {str(report.get('verdict', 'fail')).upper()}")
    return 0 if report.get("verdict") == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
