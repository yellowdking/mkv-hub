"""Blu-ray ISO filesystem readers (libudfread, ISO9660/Joliet/RockRidge, native OS mount) and staging."""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator
from uuid import uuid4

ISO_REF_PREFIX = "iso://"
ISO_REF_SEP = "::"

_SECTOR_SIZE = 2048
_M2TS_PACKET_SIZE = 192
_PROBE_FIRST_CLIP_MAX_BYTES = (16 * 1024 * 1024 // _M2TS_PACKET_SIZE) * _M2TS_PACKET_SIZE
_PROBE_EXTRA_CLIP_MAX_BYTES = (512 * 1024 // _M2TS_PACKET_SIZE) * _M2TS_PACKET_SIZE
_SCRAMBLE_SAMPLE_BYTES = (256 * 1024 // _M2TS_PACKET_SIZE) * _M2TS_PACKET_SIZE

_UDF_DT_DIR = 1
_UDF_DT_REG = 2
_UDF_SEEK_SET = 0

_LIBUDFREAD_CACHE: tuple[bool, object | None, str] | None = None


def is_iso_ref(path: str | None) -> bool:
    """Return True if path is an iso://<iso_path>::<inner_path> virtual reference."""
    return isinstance(path, str) and path.startswith(ISO_REF_PREFIX) and ISO_REF_SEP in path


def make_iso_ref(iso_path: str | Path, inner_path: str) -> str:
    """Construct a normalized iso://<abs_iso_path>::<posix_inner_path> reference."""
    abs_iso = os.path.abspath(str(iso_path))
    rel = inner_path.replace("\\", "/").lstrip("/")
    return f"{ISO_REF_PREFIX}{abs_iso}{ISO_REF_SEP}{rel}"


def parse_iso_ref(ref: str) -> tuple[str, str] | None:
    """Split iso://<iso_path>::<inner_path> into (iso_path, inner_path), or None."""
    if not is_iso_ref(ref):
        return None
    body = ref[len(ISO_REF_PREFIX) :]
    iso_path, sep, inner_path = body.rpartition(ISO_REF_SEP)
    if not sep or not iso_path or not inner_path:
        return None
    return iso_path, inner_path.replace("\\", "/").lstrip("/")


def has_udf_signature(iso_path: str | Path) -> bool:
    """Return True if the image has ECMA-167/UDF volume recognition descriptors."""
    try:
        with open(iso_path, "rb") as fh:
            fh.seek(16 * _SECTOR_SIZE)
            buf = fh.read(32 * _SECTOR_SIZE)
    except OSError:
        return False
    if b"BEA01" not in buf:
        return False
    return b"NSR02" in buf or b"NSR03" in buf


def detect_m2ts_scrambling(sample: bytes) -> bool:
    """Return True if a BDAV 192-byte M2TS sample has transport scrambling bits set."""
    if len(sample) < _M2TS_PACKET_SIZE:
        return False
    sync_offset = -1
    max_probe = min(len(sample) - _M2TS_PACKET_SIZE * 2, _M2TS_PACKET_SIZE)
    for off in range(max(1, max_probe)):
        if (
            sample[off + 4] == 0x47
            and sample[off + _M2TS_PACKET_SIZE + 4] == 0x47
        ):
            sync_offset = off
            break
    if sync_offset < 0:
        return False

    scrambled_packets = 0
    pos = sync_offset
    while pos + _M2TS_PACKET_SIZE <= len(sample):
        if sample[pos + 4] == 0x47:
            pid = ((sample[pos + 5] & 0x1F) << 8) | sample[pos + 6]
            if pid not in (0x0000, 0x0100, 0x1FFF):
                tsc = (sample[pos + 7] >> 6) & 0x03
                if tsc != 0:
                    scrambled_packets += 1
                    if scrambled_packets >= 10:
                        return True
        pos += _M2TS_PACKET_SIZE
    return False


def extract_mpls_clip_names(data: bytes) -> list[str]:
    """Extract unique 5-character clip names from an MPLS binary payload."""
    if len(data) < 16 or data[:4] != b"MPLS":
        return []
    playlist_start = struct.unpack_from(">I", data, 8)[0]
    if playlist_start == 0 or playlist_start + 10 > len(data):
        return []
    num_items = struct.unpack_from(">H", data, playlist_start + 6)[0]
    cursor = playlist_start + 10
    clips: list[str] = []
    seen: set[str] = set()
    for _ in range(num_items):
        if cursor + 2 > len(data):
            break
        item_len = struct.unpack_from(">H", data, cursor)[0]
        item_start = cursor + 2
        if item_start + 5 > len(data):
            break
        clip_name = (
            data[item_start : item_start + 5]
            .decode("ascii", errors="ignore")
            .strip("\x00 ")
            .strip()
        )
        if clip_name:
            low = clip_name.casefold()
            if low not in seen:
                seen.add(low)
                clips.append(clip_name)
        if item_len == 0:
            break
        cursor = item_start + item_len
    return clips


class IsoFileSystem:
    """Abstract read-only interface over an ISO disc image or mounted disc tree."""

    mount_root: Path | None = None

    def volume_id(self) -> str:
        raise NotImplementedError

    def list_dir(self, rel_path: str) -> list[tuple[str, bool]]:
        raise NotImplementedError

    def resolve_path(self, parts: tuple[str, ...]) -> str | None:
        """Resolve path components case-insensitively from ISO root, returning rel_path."""
        current = ""
        resolved_parts: list[str] = []
        for idx, wanted in enumerate(parts):
            wanted_low = wanted.casefold()
            want_dir = idx < len(parts) - 1
            match_name: str | None = None
            for name, is_dir in self.list_dir(current):
                if name.casefold() == wanted_low and (not want_dir or is_dir):
                    match_name = name
                    break
            if match_name is None:
                return None
            resolved_parts.append(match_name)
            current = "/".join(resolved_parts)
        return current

    def file_size(self, rel_path: str) -> int:
        raise NotImplementedError

    def read_bytes(self, rel_path: str, max_bytes: int | None = None) -> bytes:
        raise NotImplementedError

    def extract_file(
        self,
        rel_path: str,
        dest: Path,
        *,
        max_bytes: int | None = None,
        chunk_size: int = 4 * 1024 * 1024,
        on_bytes: Callable[[int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> int:
        raise NotImplementedError

    def close(self) -> None:
        return None

    def __enter__(self) -> IsoFileSystem:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


class _UdfDirent(ctypes.Structure):
    _fields_ = [
        ("d_type", ctypes.c_uint),
        ("d_name", ctypes.c_char_p),
    ]


def _load_libudfread() -> object | None:
    global _LIBUDFREAD_CACHE
    if _LIBUDFREAD_CACHE is not None:
        return _LIBUDFREAD_CACHE[1]

    candidates: list[str] = []
    env_lib = os.environ.get("MKV_HUB_UDFREAD_LIB", "").strip()
    if env_lib:
        candidates.append(env_lib)
    found = ctypes.util.find_library("udfread")
    if found:
        candidates.append(found)
    candidates.extend(
        [
            "libudfread.so.0",
            "libudfread.so",
            "/usr/lib/x86_64-linux-gnu/libudfread.so.0",
            "/usr/lib/aarch64-linux-gnu/libudfread.so.0",
            "/lib/x86_64-linux-gnu/libudfread.so.0",
            "/lib/aarch64-linux-gnu/libudfread.so.0",
            "libudfread.0.dylib",
            "udfread.dll",
            "libudfread-0.dll",
        ]
    )

    loaded = None
    loaded_path = ""
    for cand in candidates:
        try:
            lib = ctypes.CDLL(cand)
        except OSError:
            continue
        try:
            lib.udfread_init.argtypes = []
            lib.udfread_init.restype = ctypes.c_void_p

            lib.udfread_open.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.udfread_open.restype = ctypes.c_int

            lib.udfread_close.argtypes = [ctypes.c_void_p]
            lib.udfread_close.restype = None

            lib.udfread_get_volume_id.argtypes = [ctypes.c_void_p]
            lib.udfread_get_volume_id.restype = ctypes.c_char_p

            lib.udfread_opendir.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.udfread_opendir.restype = ctypes.c_void_p

            lib.udfread_readdir.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(_UdfDirent),
            ]
            lib.udfread_readdir.restype = ctypes.POINTER(_UdfDirent)

            lib.udfread_closedir.argtypes = [ctypes.c_void_p]
            lib.udfread_closedir.restype = None

            lib.udfread_file_open.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.udfread_file_open.restype = ctypes.c_void_p

            lib.udfread_file_close.argtypes = [ctypes.c_void_p]
            lib.udfread_file_close.restype = None

            lib.udfread_file_size.argtypes = [ctypes.c_void_p]
            lib.udfread_file_size.restype = ctypes.c_int64

            lib.udfread_file_read.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_size_t,
            ]
            lib.udfread_file_read.restype = ctypes.c_ssize_t

            loaded = lib
            loaded_path = cand
            break
        except AttributeError:
            continue

    _LIBUDFREAD_CACHE = (loaded is not None, loaded, loaded_path)
    return loaded


def is_libudfread_available() -> bool:
    """Return True if VideoLAN libudfread shared library is loadable."""
    return _load_libudfread() is not None


def get_libudfread_path() -> str:
    """Return resolved libudfread library path/name if available, else ''."""
    _load_libudfread()
    if _LIBUDFREAD_CACHE and _LIBUDFREAD_CACHE[0] and len(_LIBUDFREAD_CACHE) >= 3:
        return _LIBUDFREAD_CACHE[2]
    return ""


def reset_libudfread_cache() -> None:
    """Clear the cached libudfread lookup so env/library changes can be re-evaluated."""
    global _LIBUDFREAD_CACHE
    _LIBUDFREAD_CACHE = None


def _decode_mutf8(raw: bytes | None) -> str:
    if not raw:
        return ""
    return raw.replace(b"\xc0\x80", b"\x00").decode("utf-8", errors="replace")


def _encode_mutf8(text: str) -> bytes:
    return text.encode("utf-8").replace(b"\x00", b"\xc0\x80")


class LibUdfReadFS(IsoFileSystem):
    """Read-only UDF ISO reader backed by VideoLAN libudfread via ctypes."""

    def __init__(self, iso_path: str | Path, lib: object | None = None) -> None:
        self._lib = lib if lib is not None else _load_libudfread()
        if self._lib is None:
            raise RuntimeError("缺少 libudfread")
        self._iso_path = str(iso_path)
        self._ctx = self._lib.udfread_init()
        if not self._ctx:
            raise RuntimeError("无法初始化 libudfread")
        encoded_path = os.fsencode(self._iso_path)
        if self._lib.udfread_open(self._ctx, encoded_path) < 0:
            self._lib.udfread_close(self._ctx)
            self._ctx = None
            raise OSError(f"无法打开 UDF 镜像: {self._iso_path}")

    def _require_ctx(self) -> object:
        if not self._ctx:
            raise RuntimeError("UDF 上下文已关闭")
        return self._ctx

    def volume_id(self) -> str:
        ctx = self._require_ctx()
        raw = self._lib.udfread_get_volume_id(ctx)
        return _decode_mutf8(raw).strip()

    def list_dir(self, rel_path: str) -> list[tuple[str, bool]]:
        ctx = self._require_ctx()
        clean = rel_path.replace("\\", "/").strip("/")
        udf_dir_path = "/" + clean if clean else "/"
        d_handle = self._lib.udfread_opendir(ctx, _encode_mutf8(udf_dir_path))
        if not d_handle:
            return []
        entries: list[tuple[str, bool]] = []
        try:
            dirent = _UdfDirent()
            while True:
                res = self._lib.udfread_readdir(d_handle, ctypes.byref(dirent))
                if not res:
                    break
                name = _decode_mutf8(dirent.d_name)
                if not name or name in (".", ".."):
                    continue
                is_dir = int(dirent.d_type) == _UDF_DT_DIR
                entries.append((name, is_dir))
        finally:
            self._lib.udfread_closedir(d_handle)
        return entries

    def file_size(self, rel_path: str) -> int:
        ctx = self._require_ctx()
        clean = "/" + rel_path.replace("\\", "/").lstrip("/")
        f_handle = self._lib.udfread_file_open(ctx, _encode_mutf8(clean))
        if not f_handle:
            raise FileNotFoundError(rel_path)
        try:
            size = int(self._lib.udfread_file_size(f_handle))
            if size < 0:
                raise OSError(f"无法读取文件大小: {rel_path}")
            return size
        finally:
            self._lib.udfread_file_close(f_handle)

    def read_bytes(self, rel_path: str, max_bytes: int | None = None) -> bytes:
        ctx = self._require_ctx()
        clean = "/" + rel_path.replace("\\", "/").lstrip("/")
        f_handle = self._lib.udfread_file_open(ctx, _encode_mutf8(clean))
        if not f_handle:
            raise FileNotFoundError(rel_path)
        try:
            total = int(self._lib.udfread_file_size(f_handle))
            if total < 0:
                raise OSError(f"无法读取文件大小: {rel_path}")
            target = total if max_bytes is None else min(total, max(0, int(max_bytes)))
            if target == 0:
                return b""
            out = bytearray()
            chunk_cap = min(target, 1024 * 1024)
            buf = ctypes.create_string_buffer(chunk_cap)
            while len(out) < target:
                to_read = min(chunk_cap, target - len(out))
                n = int(self._lib.udfread_file_read(f_handle, buf, to_read))
                if n < 0:
                    raise OSError(f"读取 UDF 文件失败: {rel_path}")
                if n == 0:
                    break
                out.extend(memoryview(buf)[:n])
            return bytes(out)
        finally:
            self._lib.udfread_file_close(f_handle)

    def extract_file(
        self,
        rel_path: str,
        dest: Path,
        *,
        max_bytes: int | None = None,
        chunk_size: int = 4 * 1024 * 1024,
        on_bytes: Callable[[int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> int:
        ctx = self._require_ctx()
        clean = "/" + rel_path.replace("\\", "/").lstrip("/")
        f_handle = self._lib.udfread_file_open(ctx, _encode_mutf8(clean))
        if not f_handle:
            raise FileNotFoundError(rel_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        copied = 0
        try:
            total = int(self._lib.udfread_file_size(f_handle))
            if total < 0:
                raise OSError(f"无法读取文件大小: {rel_path}")
            limit = total if max_bytes is None else min(total, max(0, int(max_bytes)))
            buf_size = max(4096, min(chunk_size, limit or chunk_size))
            buf = ctypes.create_string_buffer(buf_size)
            mv = memoryview(buf)
            with open(dest, "wb") as out_f:
                while copied < limit:
                    if cancel_check and cancel_check():
                        raise InterruptedError("已取消")
                    to_read = min(buf_size, limit - copied)
                    n = int(self._lib.udfread_file_read(f_handle, buf, to_read))
                    if n < 0:
                        raise OSError(f"读取 UDF 文件失败: {rel_path}")
                    if n == 0:
                        break
                    out_f.write(mv[:n])
                    copied += n
                    if on_bytes:
                        on_bytes(n)
            return copied
        finally:
            self._lib.udfread_file_close(f_handle)

    def close(self) -> None:
        if self._ctx:
            self._lib.udfread_close(self._ctx)
            self._ctx = None


def _parse_rock_ridge_nm(su_bytes: bytes) -> str | None:
    pos = 0
    chunks: list[bytes] = []
    collecting = False
    while pos + 4 <= len(su_bytes):
        sig = su_bytes[pos : pos + 2]
        entry_len = su_bytes[pos + 2]
        if entry_len < 4 or pos + entry_len > len(su_bytes):
            break
        if sig == b"NM" and entry_len >= 5:
            nm_flags = su_bytes[pos + 4]
            if nm_flags & 0x06:
                return None
            chunks.append(su_bytes[pos + 5 : pos + entry_len])
            collecting = True
            if not (nm_flags & 0x01):
                break
        elif collecting:
            break
        pos += entry_len
    if not chunks:
        return None
    return b"".join(chunks).decode("utf-8", errors="replace")


def _clean_iso9660_name(raw_name: bytes, su_bytes: bytes, *, is_dir: bool, joliet: bool) -> str:
    rr_name = _parse_rock_ridge_nm(su_bytes)
    if rr_name:
        return rr_name
    if joliet:
        text = raw_name.decode("utf-16-be", errors="replace").rstrip("\x00")
    else:
        text = raw_name.decode("latin-1", errors="replace").rstrip("\x00")
    if ";" in text:
        base, _, ver = text.rpartition(";")
        if ver.isdigit():
            text = base
    if not is_dir and text.endswith("."):
        text = text[:-1]
    return text


class Iso9660FS(IsoFileSystem):
    """Pure-Python ISO 9660 / Joliet / Rock Ridge reader supporting multi-extent files."""

    def __init__(self, iso_path: str | Path) -> None:
        self._iso_path = str(iso_path)
        self._fh = open(self._iso_path, "rb")
        self._joliet = False
        self._volume_id = ""
        self._root_lba = 0
        self._root_len = 0
        self._dir_cache: dict[str, dict[str, tuple[str, bool, list[tuple[int, int]]]]] = {}
        try:
            self._load_volume_descriptors()
        except Exception:
            self._fh.close()
            raise

    def _load_volume_descriptors(self) -> None:
        pvd: tuple[str, int, int] | None = None
        svd: tuple[str, int, int] | None = None
        sector = 16
        for _ in range(64):
            self._fh.seek(sector * _SECTOR_SIZE)
            vd = self._fh.read(_SECTOR_SIZE)
            if len(vd) < _SECTOR_SIZE or vd[1:6] != b"CD001":
                break
            vd_type = vd[0]
            if vd_type == 255:
                break
            root_rec_len = vd[156]
            if root_rec_len >= 34 and 156 + root_rec_len <= len(vd):
                root_lba = struct.unpack_from("<I", vd, 158)[0]
                root_len = struct.unpack_from("<I", vd, 166)[0]
                if vd_type == 1 and pvd is None:
                    vol_id = vd[40:72].decode("ascii", errors="replace").strip()
                    pvd = (vol_id, root_lba, root_len)
                elif vd_type == 2 and vd[88:91] in (b"%/@", b"%/C", b"%/E"):
                    vol_id = (
                        vd[40:72]
                        .decode("utf-16-be", errors="replace")
                        .strip("\x00 ")
                    )
                    svd = (vol_id, root_lba, root_len)
            sector += 1

        chosen = svd if svd is not None else pvd
        if chosen is None:
            raise ValueError("无效的 ISO9660 卷描述符")
        self._joliet = svd is not None
        self._volume_id, self._root_lba, self._root_len = chosen

    def volume_id(self) -> str:
        return self._volume_id

    def _read_dir_table(
        self, lba: int, length: int
    ) -> dict[str, tuple[str, bool, list[tuple[int, int]]]]:
        self._fh.seek(lba * _SECTOR_SIZE)
        data = self._fh.read(length)
        entries: dict[str, tuple[str, bool, list[tuple[int, int]]]] = {}
        pos = 0
        total = len(data)
        while pos < total:
            rec_len = data[pos]
            if rec_len == 0:
                next_sector = ((pos // _SECTOR_SIZE) + 1) * _SECTOR_SIZE
                if next_sector <= pos or next_sector >= total:
                    break
                pos = next_sector
                continue
            if pos + rec_len > total or rec_len < 34:
                break

            extent_lba = struct.unpack_from("<I", data, pos + 2)[0]
            data_len = struct.unpack_from("<I", data, pos + 10)[0]
            flags = data[pos + 25]
            is_dir = bool(flags & 0x02)
            name_len = data[pos + 32]
            name_end = pos + 33 + name_len
            if name_end > pos + rec_len:
                pos += rec_len
                continue

            raw_name = data[pos + 33 : name_end]
            if raw_name in (b"\x00", b"\x01"):
                pos += rec_len
                continue

            pad = 1 if (name_len % 2 == 0) else 0
            su_start = min(pos + rec_len, name_end + pad)
            su_bytes = data[su_start : pos + rec_len]
            name = _clean_iso9660_name(
                raw_name, su_bytes, is_dir=is_dir, joliet=self._joliet
            )
            if name and name not in (".", ".."):
                key = name.casefold()
                if key in entries and not is_dir and not entries[key][1]:
                    entries[key][2].append((extent_lba, data_len))
                else:
                    entries[key] = (name, is_dir, [(extent_lba, data_len)])
            pos += rec_len
        return entries

    def _get_dir_entries(
        self, rel_path: str
    ) -> dict[str, tuple[str, bool, list[tuple[int, int]]]]:
        clean = rel_path.replace("\\", "/").strip("/")
        norm = clean.casefold()
        if norm in self._dir_cache:
            return self._dir_cache[norm]
        if not clean:
            parsed = self._read_dir_table(self._root_lba, self._root_len)
            self._dir_cache[""] = parsed
            return parsed

        curr_entries = self._get_dir_entries("")
        curr_parts: list[str] = []
        for part in clean.split("/"):
            curr_parts.append(part)
            part_key = part.casefold()
            hit = curr_entries.get(part_key)
            if hit is None or not hit[1]:
                return {}
            sub_path = "/".join(curr_parts)
            sub_norm = sub_path.casefold()
            if sub_norm not in self._dir_cache:
                lba, length = hit[2][0]
                self._dir_cache[sub_norm] = self._read_dir_table(lba, length)
            curr_entries = self._dir_cache[sub_norm]
        return curr_entries

    def list_dir(self, rel_path: str) -> list[tuple[str, bool]]:
        entries = self._get_dir_entries(rel_path)
        return [(name, is_dir) for name, is_dir, _extents in entries.values()]

    def _lookup_file_extents(self, rel_path: str) -> list[tuple[int, int]]:
        clean = rel_path.replace("\\", "/").strip("/")
        if not clean:
            raise FileNotFoundError(rel_path)
        if "/" in clean:
            parent_rel, _, name = clean.rpartition("/")
        else:
            parent_rel, name = "", clean
        entries = self._get_dir_entries(parent_rel)
        hit = entries.get(name.casefold())
        if hit is None or hit[1]:
            raise FileNotFoundError(rel_path)
        return hit[2]

    def file_size(self, rel_path: str) -> int:
        extents = self._lookup_file_extents(rel_path)
        return sum(length for _lba, length in extents)

    def read_bytes(self, rel_path: str, max_bytes: int | None = None) -> bytes:
        extents = self._lookup_file_extents(rel_path)
        total = sum(length for _lba, length in extents)
        target = total if max_bytes is None else min(total, max(0, int(max_bytes)))
        if target == 0:
            return b""
        chunks: list[bytes] = []
        remaining = target
        for lba, ext_len in extents:
            if remaining <= 0:
                break
            to_read = min(ext_len, remaining)
            self._fh.seek(lba * _SECTOR_SIZE)
            buf = self._fh.read(to_read)
            chunks.append(buf)
            remaining -= len(buf)
        return b"".join(chunks)

    def extract_file(
        self,
        rel_path: str,
        dest: Path,
        *,
        max_bytes: int | None = None,
        chunk_size: int = 4 * 1024 * 1024,
        on_bytes: Callable[[int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> int:
        extents = self._lookup_file_extents(rel_path)
        total = sum(length for _lba, length in extents)
        limit = total if max_bytes is None else min(total, max(0, int(max_bytes)))
        dest.parent.mkdir(parents=True, exist_ok=True)
        copied = 0
        with open(dest, "wb") as out_f:
            for lba, ext_len in extents:
                if copied >= limit:
                    break
                self._fh.seek(lba * _SECTOR_SIZE)
                ext_rem = min(ext_len, limit - copied)
                while ext_rem > 0:
                    if cancel_check and cancel_check():
                        raise InterruptedError("已取消")
                    data = self._fh.read(min(chunk_size, ext_rem))
                    if not data:
                        break
                    out_f.write(data)
                    n = len(data)
                    copied += n
                    ext_rem -= n
                    if on_bytes:
                        on_bytes(n)
        return copied

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.close()


class MountedDirFS(IsoFileSystem):
    """IsoFileSystem backed by a mounted OS directory tree (zero-copy probe & mux)."""

    def __init__(
        self,
        root_dir: Path,
        *,
        volume_name: str = "",
        cleanup: Callable[[], None] | None = None,
    ) -> None:
        self.mount_root = root_dir
        self._volume_name = volume_name or root_dir.name
        self._cleanup = cleanup

    def volume_id(self) -> str:
        return self._volume_name

    def _abs(self, rel_path: str) -> Path:
        assert self.mount_root is not None
        clean = rel_path.replace("\\", "/").strip("/")
        return self.mount_root / clean if clean else self.mount_root

    def list_dir(self, rel_path: str) -> list[tuple[str, bool]]:
        target = self._abs(rel_path)
        if not target.is_dir():
            return []
        out: list[tuple[str, bool]] = []
        try:
            for entry in sorted(target.iterdir(), key=lambda p: p.name.casefold()):
                out.append((entry.name, entry.is_dir()))
        except OSError:
            return []
        return out

    def file_size(self, rel_path: str) -> int:
        target = self._abs(rel_path)
        if not target.is_file():
            raise FileNotFoundError(rel_path)
        return target.stat().st_size

    def read_bytes(self, rel_path: str, max_bytes: int | None = None) -> bytes:
        target = self._abs(rel_path)
        if not target.is_file():
            raise FileNotFoundError(rel_path)
        with open(target, "rb") as fh:
            return fh.read() if max_bytes is None else fh.read(max(0, int(max_bytes)))

    def extract_file(
        self,
        rel_path: str,
        dest: Path,
        *,
        max_bytes: int | None = None,
        chunk_size: int = 4 * 1024 * 1024,
        on_bytes: Callable[[int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> int:
        target = self._abs(rel_path)
        if not target.is_file():
            raise FileNotFoundError(rel_path)
        total = target.stat().st_size
        limit = total if max_bytes is None else min(total, max(0, int(max_bytes)))
        dest.parent.mkdir(parents=True, exist_ok=True)
        copied = 0
        with open(target, "rb") as src_f, open(dest, "wb") as out_f:
            while copied < limit:
                if cancel_check and cancel_check():
                    raise InterruptedError("已取消")
                buf = src_f.read(min(chunk_size, limit - copied))
                if not buf:
                    break
                out_f.write(buf)
                n = len(buf)
                copied += n
                if on_bytes:
                    on_bytes(n)
        return copied

    def close(self) -> None:
        if self._cleanup is not None:
            fn = self._cleanup
            self._cleanup = None
            fn()


def _run_ps_mount_cmd(script: str, iso_path: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["MKV_HUB_ISO_PATH"] = iso_path
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )


def mount_iso_windows(iso_path: str | Path) -> MountedDirFS:
    """Mount an ISO read-only via Windows Storage PowerShell cmdlets."""
    abs_iso = os.path.abspath(str(iso_path))
    check_script = (
        "$img = Get-DiskImage -ImagePath $env:MKV_HUB_ISO_PATH -ErrorAction SilentlyContinue; "
        "if ($img -and $img.Attached) { "
        "$vol = $img | Get-Volume -ErrorAction SilentlyContinue | Select-Object -First 1; "
        "if ($vol -and $vol.DriveLetter) { "
        "Write-Output ('EXISTING:' + $vol.DriveLetter + ':' + ([string]$vol.FileSystemLabel)) "
        "} }"
    )
    proc = _run_ps_mount_cmd(check_script, abs_iso)
    out_line = (proc.stdout or "").strip().splitlines()
    if proc.returncode == 0 and out_line and out_line[-1].startswith("EXISTING:"):
        payload = out_line[-1][len("EXISTING:") :]
        drive, _, label = payload.partition(":")
        root = Path(f"{drive}:\\")
        if root.is_dir():
            return MountedDirFS(root, volume_name=label, cleanup=None)

    mount_script = (
        "$img = Mount-DiskImage -ImagePath $env:MKV_HUB_ISO_PATH -Access ReadOnly -PassThru -ErrorAction Stop; "
        "if ($img) { "
        "$vol = $img | Get-Volume -ErrorAction SilentlyContinue | Select-Object -First 1; "
        "if ($vol -and $vol.DriveLetter) { "
        "Write-Output ($vol.DriveLetter + ':' + ([string]$vol.FileSystemLabel)) "
        "} }"
    )
    m_proc = _run_ps_mount_cmd(mount_script, abs_iso)
    if m_proc.returncode != 0:
        detail = (m_proc.stderr or m_proc.stdout or "").strip()
        raise RuntimeError(detail or f"挂载 ISO 失败: {abs_iso}")

    drive_letter = ""
    vol_label = ""
    m_lines = (m_proc.stdout or "").strip().splitlines()
    if m_lines and ":" in m_lines[-1]:
        drive_letter, _, vol_label = m_lines[-1].partition(":")

    if not drive_letter:
        poll_script = (
            "$img = Get-DiskImage -ImagePath $env:MKV_HUB_ISO_PATH -ErrorAction SilentlyContinue; "
            "if ($img) { "
            "$vol = $img | Get-Volume -ErrorAction SilentlyContinue | Select-Object -First 1; "
            "if ($vol -and $vol.DriveLetter) { "
            "Write-Output ($vol.DriveLetter + ':' + ([string]$vol.FileSystemLabel)) "
            "} }"
        )
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            p_proc = _run_ps_mount_cmd(poll_script, abs_iso)
            p_lines = (p_proc.stdout or "").strip().splitlines()
            if p_proc.returncode == 0 and p_lines and ":" in p_lines[-1]:
                drive_letter, _, vol_label = p_lines[-1].partition(":")
                if drive_letter:
                    break
            time.sleep(0.15)

    def _dismount() -> None:
        dismount_script = (
            "Dismount-DiskImage -ImagePath $env:MKV_HUB_ISO_PATH "
            "-ErrorAction SilentlyContinue | Out-Null"
        )
        try:
            _run_ps_mount_cmd(dismount_script, abs_iso)
        except (OSError, subprocess.SubprocessError):
            pass

    if not drive_letter:
        _dismount()
        raise RuntimeError(f"无法获取 ISO 挂载盘符: {abs_iso}")

    root = Path(f"{drive_letter}:\\")
    if not root.is_dir():
        _dismount()
        raise RuntimeError(f"ISO 挂载目录不可访问: {root}")

    return MountedDirFS(root, volume_name=vol_label, cleanup=_dismount)


def mount_iso_macos(iso_path: str | Path) -> MountedDirFS:
    """Mount an ISO read-only via macOS hdiutil into a private temporary directory."""
    abs_iso = os.path.abspath(str(iso_path))
    mount_dir = Path(tempfile.mkdtemp(prefix="mkv_hub_iso_mnt_"))
    proc = subprocess.run(
        [
            "hdiutil",
            "attach",
            "-readonly",
            "-nobrowse",
            "-mountpoint",
            str(mount_dir),
            abs_iso,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )
    if proc.returncode != 0:
        shutil.rmtree(mount_dir, ignore_errors=True)
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(detail or f"hdiutil 挂载失败: {abs_iso}")

    def _detach() -> None:
        try:
            subprocess.run(
                ["hdiutil", "detach", str(mount_dir), "-force"],
                capture_output=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        shutil.rmtree(mount_dir, ignore_errors=True)

    return MountedDirFS(mount_dir, volume_name=Path(abs_iso).stem, cleanup=_detach)


@dataclass(frozen=True, slots=True)
class IsoBackendProvider:
    """Registered ISO filesystem reader backend with UDF/ISO9660 priority ordering."""

    name: str
    udf_priority: int
    iso9660_priority: int
    is_available: Callable[[], bool]
    opener: Callable[[Path], IsoFileSystem]
    require_bdmv_on_udf: bool = False


_ISO_BACKENDS: dict[str, IsoBackendProvider] = {}


def register_iso_backend(provider: IsoBackendProvider) -> None:
    """Register or replace an ISO filesystem reader backend."""
    _ISO_BACKENDS[provider.name] = provider


def unregister_iso_backend(name: str) -> bool:
    """Remove a registered ISO backend by name, returning True if it existed."""
    return _ISO_BACKENDS.pop(name, None) is not None


def list_iso_backends() -> list[dict[str, Any]]:
    """Return registered ISO backends with current availability ordered by UDF priority."""
    ordered = sorted(
        _ISO_BACKENDS.values(),
        key=lambda b: (b.udf_priority, b.name),
    )
    out: list[dict[str, Any]] = []
    for backend in ordered:
        try:
            avail = bool(backend.is_available())
        except Exception:
            avail = False
        out.append(
            {
                "name": backend.name,
                "available": avail,
                "udf_priority": backend.udf_priority,
                "iso9660_priority": backend.iso9660_priority,
            }
        )
    return out


def _register_builtin_iso_backends() -> None:
    register_iso_backend(
        IsoBackendProvider(
            name="libudfread",
            udf_priority=10,
            iso9660_priority=20,
            is_available=lambda: is_libudfread_available(),
            opener=lambda p: LibUdfReadFS(p),
        )
    )
    register_iso_backend(
        IsoBackendProvider(
            name="windows_mount",
            udf_priority=20,
            iso9660_priority=30,
            is_available=lambda: sys.platform.startswith("win"),
            opener=lambda p: mount_iso_windows(p),
        )
    )
    register_iso_backend(
        IsoBackendProvider(
            name="macos_mount",
            udf_priority=20,
            iso9660_priority=30,
            is_available=lambda: sys.platform == "darwin",
            opener=lambda p: mount_iso_macos(p),
        )
    )
    register_iso_backend(
        IsoBackendProvider(
            name="iso9660",
            udf_priority=30,
            iso9660_priority=10,
            is_available=lambda: True,
            opener=lambda p: Iso9660FS(p),
            require_bdmv_on_udf=True,
        )
    )


_register_builtin_iso_backends()


def open_iso_fs(iso_path: str | Path) -> IsoFileSystem:
    """Open an ISO image using registered backends ordered by format priority."""
    target = Path(iso_path)
    if not target.is_file():
        raise FileNotFoundError(f"文件不存在: {iso_path}")

    is_udf = has_udf_signature(target)
    ordered = sorted(
        _ISO_BACKENDS.values(),
        key=lambda b: (b.udf_priority if is_udf else b.iso9660_priority, b.name),
    )
    for backend in ordered:
        try:
            if not backend.is_available():
                continue
            fs = backend.opener(target)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            continue
        if is_udf and backend.require_bdmv_on_udf:
            try:
                if fs.resolve_path(("BDMV",)) is not None:
                    return fs
                fs.close()
            except (OSError, RuntimeError, ValueError):
                try:
                    fs.close()
                except Exception:
                    pass
                continue
        else:
            return fs

    if is_udf and not is_libudfread_available() and not sys.platform.startswith(("win", "darwin")):
        raise RuntimeError("缺少 ISO 读取支持")
    raise RuntimeError("无法读取该 ISO 镜像")


def _resolve_bdmv_subpath(fs: IsoFileSystem, inner_path: str) -> str | None:
    parts = tuple(p for p in inner_path.replace("\\", "/").split("/") if p)
    if not parts:
        return None
    return fs.resolve_path(parts)


def check_iso_bdmv_encrypted(fs: IsoFileSystem, inner_mpls_path: str) -> bool:
    """Inspect referenced M2TS clip headers inside an ISO BDMV tree for AACS scrambling."""
    resolved_mpls = _resolve_bdmv_subpath(fs, inner_mpls_path)
    if resolved_mpls is None:
        return False
    mpls_data = fs.read_bytes(resolved_mpls)
    clips = extract_mpls_clip_names(mpls_data)
    for clip in clips:
        clip_rel = fs.resolve_path(("BDMV", "STREAM", f"{clip}.m2ts"))
        if clip_rel is None:
            continue
        sample = fs.read_bytes(clip_rel, max_bytes=_SCRAMBLE_SAMPLE_BYTES)
        if detect_m2ts_scrambling(sample):
            return True
        return False
    return False


def inspect_iso_error(iso_path: str | Path) -> str:
    """Return a user-facing diagnostic message explaining why a single ISO failed to import."""
    target = Path(iso_path)
    if not target.is_file():
        return "文件不存在"
    try:
        with open_iso_fs(target) as fs:
            bdmv_rel = fs.resolve_path(("BDMV",))
            pl_rel = fs.resolve_path(("BDMV", "PLAYLIST"))
            if bdmv_rel is None or pl_rel is None:
                return "该 ISO 未包含 BDMV 蓝光结构"
            mpls_entries = [
                name
                for name, is_dir in fs.list_dir(pl_rel)
                if not is_dir and name.casefold().endswith(".mpls")
            ]
            if not mpls_entries:
                return "该 ISO 未包含 BDMV 蓝光结构"
            for name in sorted(mpls_entries):
                if check_iso_bdmv_encrypted(fs, f"{pl_rel}/{name}"):
                    return "该 ISO 已加密，无法直接混流"
            return "该 ISO 未包含 BDMV 蓝光结构"
    except RuntimeError as exc:
        return str(exc) or "无法读取该 ISO 镜像"
    except OSError:
        return "无法读取该 ISO 镜像"


def _copy_optional_bdmv_meta(fs: IsoFileSystem, bdmv_dest: Path) -> None:
    for meta_name in ("index.bdmv", "MovieObject.bdmv"):
        rel = fs.resolve_path(("BDMV", meta_name))
        if rel is not None:
            fs.extract_file(rel, bdmv_dest / meta_name)


@contextmanager
def stage_iso_playlist_for_probe(
    iso_path: str | Path,
    inner_mpls_path: str,
) -> Iterator[Path]:
    """Yield a local .mpls path suitable for `mkvmerge -J` without extracting full streams."""
    with open_iso_fs(iso_path) as fs:
        resolved_mpls = _resolve_bdmv_subpath(fs, inner_mpls_path)
        if resolved_mpls is None:
            raise FileNotFoundError(f"ISO 内未找到播放列表: {inner_mpls_path}")
        if check_iso_bdmv_encrypted(fs, resolved_mpls):
            raise RuntimeError("该 ISO 已加密，无法直接混流")

        if fs.mount_root is not None:
            yield fs.mount_root / resolved_mpls
            return

        with tempfile.TemporaryDirectory(prefix="mkv_hub_iso_probe_") as tmp_dir:
            bdmv_dest = Path(tmp_dir) / "BDMV"
            pl_dir = bdmv_dest / "PLAYLIST"
            clip_dir = bdmv_dest / "CLIPINF"
            stream_dir = bdmv_dest / "STREAM"
            pl_dir.mkdir(parents=True, exist_ok=True)
            clip_dir.mkdir(parents=True, exist_ok=True)
            stream_dir.mkdir(parents=True, exist_ok=True)

            _copy_optional_bdmv_meta(fs, bdmv_dest)

            mpls_data = fs.read_bytes(resolved_mpls)
            mpls_name = Path(resolved_mpls).name
            local_mpls = pl_dir / mpls_name
            local_mpls.write_bytes(mpls_data)

            clips = extract_mpls_clip_names(mpls_data)
            for idx, clip in enumerate(clips):
                clpi_rel = fs.resolve_path(("BDMV", "CLIPINF", f"{clip}.clpi"))
                if clpi_rel is not None:
                    fs.extract_file(clpi_rel, clip_dir / f"{clip}.clpi")
                m2ts_rel = fs.resolve_path(("BDMV", "STREAM", f"{clip}.m2ts"))
                if m2ts_rel is not None:
                    cap = (
                        _PROBE_FIRST_CLIP_MAX_BYTES
                        if idx == 0
                        else _PROBE_EXTRA_CLIP_MAX_BYTES
                    )
                    fs.extract_file(
                        m2ts_rel, stream_dir / f"{clip}.m2ts", max_bytes=cap
                    )

            yield local_mpls


@contextmanager
def stage_iso_playlist_for_mux(
    iso_path: str | Path,
    inner_mpls_path: str,
    *,
    work_parent: Path,
    on_progress: Callable[[int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> Iterator[tuple[Path, bool]]:
    """Yield (local_mpls_path, used_extraction) for full `mkvmerge` remuxing."""
    with open_iso_fs(iso_path) as fs:
        resolved_mpls = _resolve_bdmv_subpath(fs, inner_mpls_path)
        if resolved_mpls is None:
            raise FileNotFoundError(f"ISO 内未找到播放列表: {inner_mpls_path}")
        if check_iso_bdmv_encrypted(fs, resolved_mpls):
            raise RuntimeError("该 ISO 已加密，无法直接混流")

        if fs.mount_root is not None:
            yield (fs.mount_root / resolved_mpls, False)
            return

        work_parent.mkdir(parents=True, exist_ok=True)
        stage_dir = work_parent / f".mkv-hub-iso-{uuid4().hex[:8]}"
        stage_dir.mkdir(parents=True, exist_ok=True)
        try:
            bdmv_dest = stage_dir / "BDMV"
            pl_dir = bdmv_dest / "PLAYLIST"
            clip_dir = bdmv_dest / "CLIPINF"
            stream_dir = bdmv_dest / "STREAM"
            pl_dir.mkdir(parents=True, exist_ok=True)
            clip_dir.mkdir(parents=True, exist_ok=True)
            stream_dir.mkdir(parents=True, exist_ok=True)

            _copy_optional_bdmv_meta(fs, bdmv_dest)

            mpls_data = fs.read_bytes(resolved_mpls)
            mpls_name = Path(resolved_mpls).name
            local_mpls = pl_dir / mpls_name
            local_mpls.write_bytes(mpls_data)

            clips = extract_mpls_clip_names(mpls_data)
            stream_jobs: list[tuple[str, str]] = []
            for clip in clips:
                clpi_rel = fs.resolve_path(("BDMV", "CLIPINF", f"{clip}.clpi"))
                if clpi_rel is not None:
                    fs.extract_file(
                        clpi_rel,
                        clip_dir / f"{clip}.clpi",
                        cancel_check=cancel_check,
                    )
                m2ts_rel = fs.resolve_path(("BDMV", "STREAM", f"{clip}.m2ts"))
                if m2ts_rel is not None:
                    stream_jobs.append((clip, m2ts_rel))

            total_bytes = sum(fs.file_size(rel) for _clip, rel in stream_jobs)
            copied_bytes = 0
            last_pct = -1

            def _on_chunk(n: int) -> None:
                nonlocal copied_bytes, last_pct
                copied_bytes += n
                if on_progress and total_bytes > 0:
                    pct = min(45, int(copied_bytes * 45 / total_bytes))
                    if pct != last_pct:
                        last_pct = pct
                        on_progress(pct)

            for clip, m2ts_rel in stream_jobs:
                fs.extract_file(
                    m2ts_rel,
                    stream_dir / f"{clip}.m2ts",
                    on_bytes=_on_chunk,
                    cancel_check=cancel_check,
                )

            if on_progress and last_pct < 45 and stream_jobs:
                on_progress(45)

            yield (local_mpls, True)
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)
