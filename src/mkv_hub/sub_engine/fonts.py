"""Pure-Python SFNT font name parser and ASS font dependency resolution."""

from __future__ import annotations

import os
from pathlib import Path
import re
import struct

from mkv_hub.contracts import FONT_EXTENSIONS, FontAsset, FontResolution
from mkv_hub.sub_engine.encoding import detect_encoding_bytes

_SFNT_TAGS = frozenset({b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1"})
_FN_TAG_RE = re.compile(r"\\fn([^\\}\r\n]+)")
_OVERRIDE_BLOCK_RE = re.compile(r"\{([^}]*)\}")


def _decode_name_record(platform_id: int, encoding_id: int, raw: bytes) -> str:
    if not raw:
        return ""
    if platform_id in (0, 3):
        try:
            text = raw.decode("utf-16-be", errors="ignore")
        except Exception:
            return ""
    elif platform_id == 1:
        enc_map = {
            0: "mac_roman",
            1: "shift_jis",
            2: "big5",
            3: "euc_kr",
            25: "gb18030",
        }
        enc = enc_map.get(encoding_id, "mac_roman")
        try:
            text = raw.decode(enc, errors="ignore")
        except Exception:
            text = raw.decode("latin-1", errors="ignore")
    else:
        text = raw.decode("utf-8", errors="ignore")

    return text.replace("\x00", "").strip()


def _parse_single_sfnt_names(data: bytes, sfnt_offset: int) -> tuple[list[str], list[str]]:
    """Return (family_names, full_names) from a single SFNT directory at `sfnt_offset`."""
    if sfnt_offset < 0 or sfnt_offset + 12 > len(data):
        return [], []
    tag = data[sfnt_offset : sfnt_offset + 4]
    if tag not in _SFNT_TAGS:
        return [], []

    num_tables = struct.unpack_from(">H", data, sfnt_offset + 4)[0]
    table_dir_end = sfnt_offset + 12 + num_tables * 16
    if table_dir_end > len(data):
        return [], []

    name_offset = None
    name_length = 0
    for i in range(num_tables):
        rec_pos = sfnt_offset + 12 + i * 16
        tbl_tag, _checksum, tbl_offset, tbl_length = struct.unpack_from(">4sIII", data, rec_pos)
        if tbl_tag == b"name":
            name_offset = tbl_offset
            name_length = tbl_length
            break

    if name_offset is None or name_offset + 6 > len(data):
        return [], []

    _fmt, count, string_offset = struct.unpack_from(">HHH", data, name_offset)
    storage_base = name_offset + string_offset
    records_end = name_offset + 6 + count * 12
    if records_end > len(data) or storage_base > len(data):
        return [], []
    if name_length and name_offset + name_length > len(data):
        # Clamp defensively rather than failing if header length slightly exceeds file
        pass

    family_names: list[str] = []
    full_names: list[str] = []
    seen_family: set[str] = set()
    seen_full: set[str] = set()

    for i in range(count):
        rec_pos = name_offset + 6 + i * 12
        platform_id, encoding_id, _lang_id, name_id, length, str_off = struct.unpack_from(
            ">HHHHHH", data, rec_pos
        )
        if name_id not in (1, 4, 16) or length == 0:
            continue
        start = storage_base + str_off
        end = start + length
        if end > len(data):
            continue
        decoded = _decode_name_record(platform_id, encoding_id, data[start:end])
        if not decoded:
            continue
        key = decoded.casefold()
        if name_id in (1, 16):
            if key not in seen_family:
                seen_family.add(key)
                family_names.append(decoded)
        elif name_id == 4:
            if key not in seen_full:
                seen_full.add(key)
                full_names.append(decoded)

    return family_names, full_names


def parse_sfnt_names(file_path: str) -> tuple[list[str], list[str]]:
    """Parse SFNT `name` table from .ttf/.otf/.ttc, returning (family_names, full_names)."""
    try:
        data = Path(file_path).read_bytes()
    except OSError:
        return [], []

    if len(data) < 12:
        return [], []

    offsets: list[int] = []
    header_tag = data[:4]
    if header_tag == b"ttcf":
        num_fonts = struct.unpack_from(">I", data, 8)[0]
        if 12 + num_fonts * 4 > len(data) or num_fonts > 512:
            return [], []
        offsets = list(struct.unpack_from(f">{num_fonts}I", data, 12))
    elif header_tag in _SFNT_TAGS:
        offsets = [0]
    else:
        return [], []

    all_family: list[str] = []
    all_full: list[str] = []
    seen_fam: set[str] = set()
    seen_full: set[str] = set()

    for off in offsets:
        fam, full = _parse_single_sfnt_names(data, off)
        for name in fam:
            k = name.casefold()
            if k not in seen_fam:
                seen_fam.add(k)
                all_family.append(name)
        for name in full:
            k = name.casefold()
            if k not in seen_full:
                seen_full.add(k)
                all_full.append(name)

    if not all_family and all_full:
        all_family = list(all_full)
    return all_family, all_full


def parse_sfnt_family_names(file_path: str) -> list[str]:
    """Return deduplicated SFNT family names (nameID 1 & 16, fallback 4) for a font file."""
    family_names, _ = parse_sfnt_names(file_path)
    return family_names


def _clean_font_name(name: str) -> str:
    cleaned = name.strip().strip('"').strip("'")
    if cleaned.startswith("@"):
        cleaned = cleaned[1:].strip()
    return cleaned


def extract_ass_referenced_fonts(text: str) -> list[str]:
    """Extract deduplicated font names used in [V4+ Styles] (referenced by Events) and \\fn tags."""
    section = ""
    style_fields: list[str] = []
    event_fields: list[str] = []
    styles_map: dict[str, str] = {}
    used_styles: set[str] = set()
    dialogue_count = 0

    referenced: list[str] = []
    seen: set[str] = set()

    def _add_font(raw_name: str) -> None:
        cleaned = _clean_font_name(raw_name)
        if not cleaned or cleaned == "0":
            return
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            referenced.append(cleaned)

    inline_fonts: list[str] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            continue

        if section in ("v4+ styles", "v4 styles"):
            if line.lower().startswith("format:"):
                style_fields = [f.strip().lower() for f in line[7:].split(",")]
            elif line.lower().startswith("style:"):
                parts = [p.strip() for p in line[6:].split(",")]
                name_idx = style_fields.index("name") if "name" in style_fields else 0
                font_idx = style_fields.index("fontname") if "fontname" in style_fields else 1
                if len(parts) > max(name_idx, font_idx):
                    styles_map[parts[name_idx].casefold()] = parts[font_idx]

        elif section == "events":
            if line.lower().startswith("format:"):
                event_fields = [f.strip().lower() for f in line[7:].split(",")]
            elif line.lower().startswith("dialogue:"):
                dialogue_count += 1
                payload = line[9:].lstrip()
                max_split = (len(event_fields) - 1) if event_fields else 9
                parts = payload.split(",", max_split)
                style_idx = event_fields.index("style") if "style" in event_fields else 3
                if len(parts) > style_idx:
                    used_styles.add(parts[style_idx].strip().casefold())
                if parts:
                    dialogue_text = parts[-1]
                    for blk in _OVERRIDE_BLOCK_RE.finditer(dialogue_text):
                        for m_fn in _FN_TAG_RE.finditer(blk.group(1)):
                            inline_fonts.append(m_fn.group(1))

    if dialogue_count > 0:
        for style_key in used_styles:
            font_name = styles_map.get(style_key)
            if font_name:
                _add_font(font_name)
    else:
        for font_name in styles_map.values():
            _add_font(font_name)

    for fn in inline_fonts:
        _add_font(fn)

    return referenced


def extract_ass_referenced_fonts_from_file(file_path: str) -> list[str]:
    """Read an ASS/SSA file with detected encoding and extract referenced font names."""
    path = Path(file_path)
    if path.suffix.lower() not in (".ass", ".ssa"):
        return []
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    enc = detect_encoding_bytes(raw, ext=path.suffix).encoding
    text = raw.decode(enc, errors="replace")
    return extract_ass_referenced_fonts(text)


def scan_font_directories(font_dirs: list[str]) -> tuple[list[FontAsset], dict[str, list[str]]]:
    """Scan font directories and build FontAsset list + lookup index (lowercased name -> paths)."""
    fonts: list[FontAsset] = []
    name_to_paths: dict[str, list[str]] = {}
    seen_files: set[str] = set()

    for dir_str in font_dirs:
        root_path = Path(dir_str)
        if not root_path.is_dir():
            continue
        for current_root, _dirs, files in os.walk(root_path):
            for fname in sorted(files):
                fpath = Path(current_root) / fname
                if fpath.suffix.lower() not in FONT_EXTENSIONS:
                    continue
                norm_key = os.path.normcase(os.path.abspath(fpath))
                if norm_key in seen_files:
                    continue
                seen_files.add(norm_key)

                abs_path = str(fpath.resolve())
                family_names, full_names = parse_sfnt_names(abs_path)
                asset = FontAsset(
                    path=abs_path,
                    filename=fpath.name,
                    family_names=family_names,
                )
                fonts.append(asset)

                for alias in (*family_names, *full_names):
                    alias_key = " ".join(alias.casefold().split())
                    if alias_key:
                        name_to_paths.setdefault(alias_key, []).append(abs_path)

    return fonts, name_to_paths


def resolve_font_dependencies(
    sub_paths: list[str], font_dirs: list[str]
) -> FontResolution:
    """Resolve attached and missing fonts for currently retained ASS/SSA files."""
    needed_fonts: list[str] = []
    seen_needed: set[str] = set()

    for sub_path in sub_paths:
        if Path(sub_path).suffix.lower() not in (".ass", ".ssa"):
            continue
        for font_name in extract_ass_referenced_fonts_from_file(sub_path):
            key = " ".join(font_name.casefold().split())
            if key not in seen_needed:
                seen_needed.add(key)
                needed_fonts.append(font_name)

    if not needed_fonts:
        return FontResolution(attached_fonts=[], missing_fonts=[])

    _fonts, name_to_paths = scan_font_directories(font_dirs)

    attached_fonts: list[str] = []
    seen_attached: set[str] = set()
    missing_fonts: list[str] = []

    for font_name in needed_fonts:
        norm_key = " ".join(font_name.casefold().split())
        matched_paths = name_to_paths.get(norm_key, [])
        if matched_paths:
            for fp in matched_paths:
                fp_key = os.path.normcase(fp)
                if fp_key not in seen_attached:
                    seen_attached.add(fp_key)
                    attached_fonts.append(fp)
        else:
            missing_fonts.append(font_name)

    return FontResolution(
        attached_fonts=attached_fonts,
        missing_fonts=missing_fonts,
    )