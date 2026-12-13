"""Tests for Blu-ray ISO reading, scanning, matching, probing, muxing, and HTTP API."""

from __future__ import annotations

import ctypes
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from mkv_hub.contracts import AppSettings, EmbeddedTrack, MediaProbeResult, MuxPreset
from mkv_hub.iso_reader import (
    Iso9660FS,
    LibUdfReadFS,
    MountedDirFS,
    detect_m2ts_scrambling,
    extract_mpls_clip_names,
    has_udf_signature,
    inspect_iso_error,
    is_iso_ref,
    make_iso_ref,
    mount_iso_windows,
    open_iso_fs,
    parse_iso_ref,
    stage_iso_playlist_for_mux,
    stage_iso_playlist_for_probe,
)
from mkv_hub.mux_core import FakeMuxBackend, MkvmergeBackend, MuxCore, detect_tools
from mkv_hub.sub_engine import SubtitleEngine
from mkv_hub.ui_app.server import create_http_server
from mkv_hub.ui_app.state import AppService

_SECTOR = 2048


def _crc32_mpeg(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b << 24
        for _ in range(8):
            crc = (
                ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
                if (crc & 0x80000000)
                else ((crc << 1) & 0xFFFFFFFF)
            )
    return crc


def _ts_pkt(pid: int, payload: bytes, pusi: bool = True, cc: int = 0) -> bytes:
    hdr = bytes(
        [
            0x47,
            (0x40 if pusi else 0x00) | ((pid >> 8) & 0x1F),
            pid & 0xFF,
            0x10 | (cc & 0x0F),
        ]
    )
    return (
        struct.pack(">I", 0)
        + hdr
        + payload
        + (bytes([0xFF]) * max(0, 184 - len(payload)))
    )


def _pes_pkt(
    pid: int,
    stream_id: int,
    pts: int,
    data: bytes,
    cc: int,
    *,
    scrambling: int = 0,
) -> bytes:
    pts_bytes = bytes(
        [
            0x21 | (((pts >> 30) & 0x07) << 1),
            (pts >> 22) & 0xFF,
            0x01 | (((pts >> 15) & 0x7F) << 1),
            (pts >> 7) & 0xFF,
            0x01 | ((pts & 0x7F) << 1),
        ]
    )
    plen = 0 if (0xE0 <= stream_id <= 0xEF) else (len(data) + 8)
    full = (
        bytes([0x00, 0x00, 0x01, stream_id])
        + struct.pack(">H", plen)
        + bytes([0x80, 0x80, 0x05])
        + pts_bytes
        + data
    )
    out = bytearray()
    pos = 0
    first = True
    while pos < len(full):
        chunk = full[pos : pos + 184]
        pos += len(chunk)
        stuff = 184 - len(chunk)
        af = (
            b""
            if stuff == 0
            else (
                bytes([0])
                if stuff == 1
                else bytes([stuff - 1, 0]) + (bytes([0xFF]) * (stuff - 2))
            )
        )
        adapt_bits = 0x10 if stuff == 0 else 0x30
        hdr = bytes(
            [
                0x47,
                (0x40 if first else 0x00) | ((pid >> 8) & 0x1F),
                pid & 0xFF,
                ((scrambling & 0x03) << 6) | adapt_bits | (cc & 0x0F),
            ]
        )
        out += struct.pack(">I", 0) + hdr + af + chunk
        first = False
        cc = (cc + 1) & 0x0F
    return bytes(out)


def _build_bdav_m2ts(*, scrambled: bool = False) -> bytes:
    lpcm_frame = struct.pack(">HBB", 960, 0x31, 0x40) + bytes(960)
    pat_body = bytes(
        [0x00, 0xB0, 0x0D, 0x00, 0x01, 0xC1, 0x00, 0x00, 0x00, 0x01, 0xE1, 0x00]
    )
    pat_full = bytes([0]) + pat_body + struct.pack(">I", _crc32_mpeg(pat_body))
    reg_hdmv = bytes([0x05, 0x04]) + b"HDMV"
    lang_desc = bytes([0x0A, 0x04]) + b"jpn" + bytes([0])
    pmt_rest = (
        bytes([0x00, 0x01, 0xC1, 0x00, 0x00, 0xF0, 0x11, 0xF0, len(reg_hdmv)])
        + reg_hdmv
        + bytes([0x02, 0xF0, 0x11, 0xF0, 0x00])
        + bytes([0x80, 0xF1, 0x00, 0xF0, len(lang_desc)])
        + lang_desc
    )
    pmt_body = bytes([0x02, 0xB0, len(pmt_rest) + 4]) + pmt_rest
    pmt_full = bytes([0]) + pmt_body + struct.pack(">I", _crc32_mpeg(pmt_body))
    mp2v = (
        bytes([0, 0, 1, 0xB3, 0x78, 0x04, 0x38, 0x31, 0xFF, 0xFF, 0xE0, 0x18])
        + bytes([0, 0, 1, 0xB5, 0x14, 0x8A, 0x00, 0x01, 0x00, 0x00])
        + bytes([0, 0, 1, 0xB8, 0x00, 0x08, 0x00, 0x00])
        + bytes([0, 0, 1, 0x00, 0x00, 0x0F, 0xFF, 0xF8])
        + bytes([0, 0, 1, 0x01, 0x0A])
        + bytes(32)
        + bytes([0, 0, 1, 0xB7])
    )
    scram = 2 if scrambled else 0
    buf = bytearray()
    for idx in range(15):
        buf += _ts_pkt(0x0000, pat_full, True, idx)
        buf += _ts_pkt(0x0100, pmt_full, True, idx)
        buf += _pes_pkt(
            0x1011, 0xE0, 90000 + idx * 3750, mp2v, (idx * 2) & 0x0F, scrambling=scram
        )
        buf += _pes_pkt(
            0x1100,
            0xBD,
            90000 + idx * 450,
            lpcm_frame,
            (idx * 6) & 0x0F,
            scrambling=scram,
        )
    return bytes(buf)


def _make_mpls(
    clips: list[str],
    duration_sec: int,
    chapters: int,
) -> bytes:
    in_t = 45000
    out_t = in_t + duration_sec * 45000
    stn_hdr = bytes([0, 0, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
    stn_body = (
        stn_hdr
        + bytes([9, 1, 0x10, 0x11, 0, 0, 0, 0, 0, 0, 5, 0x02, 0x61, 0, 0, 0])
        + bytes([9, 1, 0x11, 0x00, 0, 0, 0, 0, 0, 0, 5, 0x80, 0x31])
        + b"jpn"
    )
    stn_table = struct.pack(">H", len(stn_body)) + stn_body
    play_items = bytearray()
    for clip in clips:
        item_body = (
            clip.encode("ascii")[:5].ljust(5, b"0")
            + b"M2TS"
            + bytes([0x00, 0x01, 0x00])
            + struct.pack(">II", in_t, out_t)
            + bytes(12)
            + stn_table
        )
        play_items += struct.pack(">H", len(item_body)) + item_body
    pl_section = (
        struct.pack(">IHHH", 6 + len(play_items), 0, len(clips), 0)
        + bytes(play_items)
    )
    marks = (
        bytes([0x00, 0x01, 0x00, 0x00]) + struct.pack(">IHI", in_t, 0xFFFF, 0)
    ) * chapters
    pm_section = struct.pack(">IH", 2 + len(marks), chapters) + marks
    app_info = struct.pack(">I", 14) + bytes([0x00, 0x01]) + bytes(12)
    pl_start = 40 + len(app_info)
    pm_start = pl_start + len(pl_section)
    hdr = (
        b"MPLS0200"
        + struct.pack(">III", pl_start, pm_start, 0)
        + bytes(20)
        + app_info
    )
    return hdr + pl_section + pm_section


def _both32(val: int) -> bytes:
    return struct.pack("<II", val, val)


def _both16(val: int) -> bytes:
    return struct.pack("<HH", val, val)


def _dir_record(
    raw_name: bytes,
    lba: int,
    size: int,
    *,
    is_dir: bool,
    rr_name: str | None = None,
) -> bytes:
    name_len = len(raw_name)
    pad = 1 if (name_len % 2 == 0) else 0
    su = b""
    if rr_name is not None:
        nm_bytes = rr_name.encode("utf-8")
        su = b"NM" + bytes([5 + len(nm_bytes), 1, 0]) + nm_bytes
    rec_len = 33 + name_len + pad + len(su)
    if rec_len % 2 == 1:
        su += b"\x00"
        rec_len += 1
    rec = bytearray(rec_len)
    rec[0] = rec_len
    rec[2:10] = _both32(lba)
    rec[10:18] = _both32(size)
    rec[25] = 0x02 if is_dir else 0x00
    rec[28:32] = _both16(1)
    rec[32] = name_len
    rec[33 : 33 + name_len] = raw_name
    if su:
        su_off = 33 + name_len + pad
        rec[su_off : su_off + len(su)] = su
    return bytes(rec)


def _build_iso9660_image(files: dict[str, bytes], volume_id: str = "BLURAY_TEST") -> bytes:
    """Build a valid ISO 9660 + Rock Ridge disc image from {posix_path: bytes}."""
    tree: dict[str, dict[str, object]] = {}
    for rel_path, content in sorted(files.items()):
        parts = [p for p in rel_path.strip("/").split("/") if p]
        cur = tree
        for folder in parts[:-1]:
            nxt = cur.setdefault(folder, {})
            assert isinstance(nxt, dict)
            cur = nxt
        cur[parts[-1]] = content

    # Collect directories BFS so every dir gets an integer index
    dirs: list[tuple[int, int, dict[str, object]]] = []
    next_id = 0

    def _collect(node: dict[str, object], parent_idx: int) -> int:
        nonlocal next_id
        my_idx = next_id
        next_id += 1
        dirs.append((my_idx, parent_idx, node))
        for val in node.values():
            if isinstance(val, dict):
                _collect(val, my_idx)
        return my_idx

    _collect(tree, 0)

    # Place directory tables starting at sector 18, then file payloads after.
    dir_lbas: dict[int, int] = {}
    dir_sizes: dict[int, int] = {}
    cursor_lba = 18

    # First pass: estimate 1+ sectors per directory
    for idx, _p_idx, node in dirs:
        est = len(_dir_record(b"\x00", 0, 0, is_dir=True)) + len(
            _dir_record(b"\x01", 0, 0, is_dir=True)
        )
        for name, val in sorted(node.items()):
            short = name.upper().encode("ascii", errors="replace")[:12]
            if not isinstance(val, dict):
                short += b";1"
            est += len(_dir_record(short, 0, 0, is_dir=isinstance(val, dict), rr_name=name))
        sectors_needed = max(1, (est + _SECTOR - 1) // _SECTOR)
        # Keep worst-case sector alignment slack (+1)
        sectors_needed += 1
        dir_lbas[idx] = cursor_lba
        dir_sizes[idx] = sectors_needed * _SECTOR
        cursor_lba += sectors_needed

    file_lbas: dict[tuple[int, str], int] = {}
    file_blobs: list[tuple[int, bytes]] = []
    for idx, _p_idx, node in dirs:
        for name, val in sorted(node.items()):
            if isinstance(val, bytes):
                file_lbas[(idx, name)] = cursor_lba
                sectors_needed = max(1, (len(val) + _SECTOR - 1) // _SECTOR)
                file_blobs.append((cursor_lba, val))
                cursor_lba += sectors_needed

    child_dir_idx: dict[tuple[int, str], int] = {}
    for idx, _p_idx, node in dirs:
        for name, val in node.items():
            if isinstance(val, dict):
                for sub_idx, _sp, sub_node in dirs:
                    if sub_node is val:
                        child_dir_idx[(idx, name)] = sub_idx
                        break

    total_sectors = cursor_lba
    image = bytearray(total_sectors * _SECTOR)

    for idx, parent_idx, node in dirs:
        records = [
            _dir_record(b"\x00", dir_lbas[idx], dir_sizes[idx], is_dir=True),
            _dir_record(
                b"\x01", dir_lbas[parent_idx], dir_sizes[parent_idx], is_dir=True
            ),
        ]
        for name, val in sorted(node.items()):
            if isinstance(val, dict):
                c_idx = child_dir_idx[(idx, name)]
                short = name.upper().encode("ascii", errors="replace")[:12]
                records.append(
                    _dir_record(
                        short,
                        dir_lbas[c_idx],
                        dir_sizes[c_idx],
                        is_dir=True,
                        rr_name=name,
                    )
                )
            else:
                assert isinstance(val, bytes)
                short = name.upper().encode("ascii", errors="replace")[:12] + b";1"
                records.append(
                    _dir_record(
                        short,
                        file_lbas[(idx, name)],
                        len(val),
                        is_dir=False,
                        rr_name=name,
                    )
                )

        dir_buf = bytearray(dir_sizes[idx])
        pos = 0
        for rec in records:
            if (pos // _SECTOR) != ((pos + len(rec) - 1) // _SECTOR):
                pos = ((pos // _SECTOR) + 1) * _SECTOR
            dir_buf[pos : pos + len(rec)] = rec
            pos += len(rec)
        start_off = dir_lbas[idx] * _SECTOR
        image[start_off : start_off + len(dir_buf)] = dir_buf

    for f_lba, data in file_blobs:
        off = f_lba * _SECTOR
        image[off : off + len(data)] = data

    # Sector 16: Primary Volume Descriptor
    pvd = bytearray(_SECTOR)
    pvd[0] = 1
    pvd[1:6] = b"CD001"
    pvd[6] = 1
    vol_bytes = volume_id.encode("ascii", errors="replace")[:32].ljust(32, b" ")
    pvd[40:72] = vol_bytes
    pvd[80:88] = _both32(total_sectors)
    pvd[120:124] = _both16(1)
    pvd[124:128] = _both16(1)
    pvd[128:132] = _both16(_SECTOR)
    root_rec = _dir_record(b"\x00", dir_lbas[0], dir_sizes[0], is_dir=True)
    pvd[156 : 156 + len(root_rec)] = root_rec
    image[16 * _SECTOR : 17 * _SECTOR] = pvd

    # Sector 17: Terminator
    term = bytearray(_SECTOR)
    term[0] = 255
    term[1:6] = b"CD001"
    term[6] = 1
    image[17 * _SECTOR : 18 * _SECTOR] = term

    return bytes(image)


class IsoSupportTest(unittest.TestCase):
    def test_iso_ref_helpers_and_scrambling_detection(self) -> None:
        ref = make_iso_ref("/media/Movie.iso", "\\BDMV\\PLAYLIST\\00001.mpls")
        self.assertTrue(is_iso_ref(ref))
        parsed = parse_iso_ref(ref)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed[1], "BDMV/PLAYLIST/00001.mpls")
        self.assertFalse(is_iso_ref("/media/00001.mpls"))
        self.assertIsNone(parse_iso_ref("/media/00001.mpls"))

        clear_m2ts = _build_bdav_m2ts(scrambled=False)
        enc_m2ts = _build_bdav_m2ts(scrambled=True)
        self.assertFalse(detect_m2ts_scrambling(clear_m2ts))
        self.assertTrue(detect_m2ts_scrambling(enc_m2ts))

        mpls_bytes = _make_mpls(["00001", "00002"], 120, 4)
        self.assertEqual(extract_mpls_clip_names(mpls_bytes), ["00001", "00002"])

    def test_iso9660_reader_and_staging_with_cancellation(self) -> None:
        m2ts_main = _build_bdav_m2ts(scrambled=False)
        mpls_main = _make_mpls(["00001"], 5400, 12)
        iso_bytes = _build_iso9660_image(
            {
                "BDMV/index.bdmv": b"INDX0200" + b"\x00" * 32,
                "BDMV/PLAYLIST/00001.mpls": mpls_main,
                "BDMV/STREAM/00001.m2ts": m2ts_main,
            },
            volume_id="MY_BLURAY_DISC",
        )
        with tempfile.TemporaryDirectory() as tmp:
            iso_path = Path(tmp) / "media.iso"
            iso_path.write_bytes(iso_bytes)
            self.assertFalse(has_udf_signature(iso_path))

            with Iso9660FS(iso_path) as fs:
                self.assertEqual(fs.volume_id(), "MY_BLURAY_DISC")
                self.assertEqual(fs.resolve_path(("bdmv", "playlist")), "BDMV/PLAYLIST")
                self.assertEqual(fs.file_size("BDMV/STREAM/00001.m2ts"), len(m2ts_main))
                self.assertEqual(fs.read_bytes("BDMV/PLAYLIST/00001.mpls"), mpls_main)

            with stage_iso_playlist_for_probe(
                iso_path, "BDMV/PLAYLIST/00001.mpls"
            ) as staged_probe:
                self.assertTrue(staged_probe.is_file())
                self.assertTrue(
                    (staged_probe.parent.parent / "STREAM" / "00001.m2ts").is_file()
                )

            work_dir = Path(tmp) / "out"
            progress_vals: list[int] = []
            with stage_iso_playlist_for_mux(
                iso_path,
                "BDMV/PLAYLIST/00001.mpls",
                work_parent=work_dir,
                on_progress=progress_vals.append,
            ) as (staged_mux, used_extraction):
                self.assertTrue(used_extraction)
                self.assertTrue(staged_mux.is_file())
                self.assertEqual(
                    (staged_mux.parent.parent / "STREAM" / "00001.m2ts").read_bytes(),
                    m2ts_main,
                )
            self.assertIn(45, progress_vals)
            # Temp extraction directory is cleaned up after exit
            self.assertEqual(list(work_dir.glob(".mkv-hub-iso-*")), [])

            # Cancellation during staging raises InterruptedError and cleans temp dir
            with self.assertRaises(InterruptedError):
                with stage_iso_playlist_for_mux(
                    iso_path,
                    "BDMV/PLAYLIST/00001.mpls",
                    work_parent=work_dir,
                    cancel_check=lambda: True,
                ):
                    pass
            self.assertEqual(list(work_dir.glob(".mkv-hub-iso-*")), [])

    def test_libudfread_wrapper_mock_and_cleanup_on_open_error(self) -> None:
        closed_ctxs: list[int] = []
        fake_lib = mock.MagicMock()
        fake_lib.udfread_init.return_value = 101
        fake_lib.udfread_open.return_value = -1
        fake_lib.udfread_close.side_effect = lambda ctx: closed_ctxs.append(ctx)

        with self.assertRaises(OSError):
            LibUdfReadFS("dummy.iso", lib=fake_lib)
        self.assertEqual(closed_ctxs, [101])

        # Happy-path directory listing & file read via mocked libudfread
        fake_ok = mock.MagicMock()
        fake_ok.udfread_init.return_value = 202
        fake_ok.udfread_open.return_value = 0
        fake_ok.udfread_get_volume_id.return_value = b"UDF_VOL"
        fake_ok.udfread_opendir.return_value = 303

        dirent_seq = [
            (1, b"."),
            (1, b".."),
            (1, b"BDMV"),
            (2, b"README.txt"),
        ]
        idx_holder = {"i": 0}

        def _fake_readdir(_dh: int, ptr: object) -> int:
            i = idx_holder["i"]
            if i >= len(dirent_seq):
                return 0
            idx_holder["i"] += 1
            dt, dn = dirent_seq[i]
            dirent_obj = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_byte))
            # Populate struct fields directly via ctypes cast
            from mkv_hub.iso_reader import _UdfDirent

            d_ptr = ctypes.cast(dirent_obj, ctypes.POINTER(_UdfDirent))
            d_ptr.contents.d_type = dt
            d_ptr.contents.d_name = dn
            return 1

        fake_ok.udfread_readdir.side_effect = _fake_readdir
        fake_ok.udfread_file_open.return_value = 404
        fake_ok.udfread_file_size.return_value = 4

        def _fake_read(_fh: int, buf: object, _n: int) -> int:
            ctypes.memmove(buf, b"MPLS", 4)
            return 4

        fake_ok.udfread_file_read.side_effect = _fake_read

        with LibUdfReadFS("udf.iso", lib=fake_ok) as udf_fs:
            self.assertEqual(udf_fs.volume_id(), "UDF_VOL")
            self.assertEqual(udf_fs.list_dir(""), [("BDMV", True), ("README.txt", False)])
            self.assertEqual(udf_fs.read_bytes("BDMV/PLAYLIST/00001.mpls"), b"MPLS")
        fake_ok.udfread_closedir.assert_called_once_with(303)
        fake_ok.udfread_file_close.assert_called_once_with(404)
        fake_ok.udfread_close.assert_called_once_with(202)

    def test_windows_mount_wrapper_and_mounted_dir_fs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mnt = Path(tmp) / "FakeDrive"
            (mnt / "BDMV" / "PLAYLIST").mkdir(parents=True)
            (mnt / "BDMV" / "STREAM").mkdir(parents=True)
            (mnt / "BDMV" / "PLAYLIST" / "00001.mpls").write_bytes(
                _make_mpls(["00001"], 1200, 4)
            )
            (mnt / "BDMV" / "STREAM" / "00001.m2ts").write_bytes(
                _build_bdav_m2ts(scrambled=False)
            )

            with (
                mock.patch("mkv_hub.iso_reader.has_udf_signature", return_value=True),
                mock.patch(
                    "mkv_hub.iso_reader.is_libudfread_available", return_value=False
                ),
                mock.patch("mkv_hub.iso_reader.sys.platform", "win32"),
                mock.patch(
                    "mkv_hub.iso_reader.mount_iso_windows",
                    return_value=MountedDirFS(mnt, volume_name="WIN_BD"),
                ),
            ):
                iso_stub = Path(tmp) / "win.iso"
                iso_stub.write_bytes(b"UDF")
                with stage_iso_playlist_for_mux(
                    iso_stub, "BDMV/PLAYLIST/00001.mpls", work_parent=Path(tmp)
                ) as (local_mpls, used_extraction):
                    self.assertFalse(used_extraction)
                    self.assertEqual(
                        local_mpls, mnt / "BDMV" / "PLAYLIST" / "00001.mpls"
                    )

            # Verify mount_iso_windows does NOT dismount pre-existing user mount
            # and never uses PowerShell 7-only '??' syntax in powershell.exe scripts.
            captured_scripts: list[str] = []

            def _mock_ps(script: str, _iso: str) -> SimpleNamespace:
                captured_scripts.append(script)
                if len(captured_scripts) == 1:
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                if len(captured_scripts) == 2:
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                return SimpleNamespace(returncode=0, stdout="Z:LABEL\n", stderr="")

            with mock.patch(
                "mkv_hub.iso_reader._run_ps_mount_cmd", side_effect=_mock_ps
            ) as ps_mock, mock.patch("pathlib.Path.is_dir", return_value=True):
                fs = mount_iso_windows(r"C:\test\disc.iso")
                fs.close()
                self.assertEqual(ps_mock.call_count, 4)

            for sc in captured_scripts:
                self.assertNotIn("??", sc)

            if sys.platform.startswith("win"):
                for sc in captured_scripts:
                    parse_res = subprocess.run(
                        [
                            "powershell.exe",
                            "-NoProfile",
                            "-NonInteractive",
                            "-Command",
                            (
                                "$errs = $null; "
                                "[void][System.Management.Automation.Language.Parser]::ParseInput("
                                "$env:MKV_HUB_PS_SCRIPT, [ref]$null, [ref]$errs); "
                                "if ($errs.Count -gt 0) { $errs | ForEach-Object { $_.Message }; exit 1 }"
                            ),
                        ],
                        env={**os.environ, "MKV_HUB_PS_SCRIPT": sc},
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        check=False,
                    )
                    self.assertEqual(
                        parse_res.returncode,
                        0,
                        f"PowerShell 5.1 parse error: {parse_res.stdout} {parse_res.stderr}",
                    )

            existing_proc = SimpleNamespace(returncode=0, stdout="EXISTING:Z:LABEL\n", stderr="")
            with mock.patch(
                "mkv_hub.iso_reader._run_ps_mount_cmd", return_value=existing_proc
            ) as ps_mock, mock.patch("pathlib.Path.is_dir", return_value=True):
                fs = mount_iso_windows(r"C:\test\disc.iso")
                fs.close()
                self.assertEqual(ps_mock.call_count, 1)

    def test_scan_match_probe_mux_and_http_api_for_iso(self) -> None:
        m2ts_main = _build_bdav_m2ts(scrambled=False)
        m2ts_menu = bytes([0, 0, 0, 0, 0x47]) + bytes(191 * 4)
        mpls_main = _make_mpls(["00001"], 5400, 12)
        mpls_alt = _make_mpls(["00001"], 4800, 8)
        mpls_loop = _make_mpls(["00099"] * 12, 10, 1)

        iso_bytes = _build_iso9660_image(
            {
                "BDMV/index.bdmv": b"INDX0200" + b"\x00" * 32,
                "BDMV/META/DL/bdmt_eng.xml": (
                    b"<disclib><di:title><di:name>ISO Title Fallback</di:name>"
                    b"</di:title></di:discinfo></disclib>"
                ),
                "BDMV/PLAYLIST/00001.mpls": mpls_main,
                "BDMV/PLAYLIST/00002.mpls": mpls_alt,
                "BDMV/PLAYLIST/00099.mpls": mpls_loop,
                "BDMV/STREAM/00001.m2ts": m2ts_main,
                "BDMV/STREAM/00099.m2ts": m2ts_menu,
            }
        )
        encrypted_iso_bytes = _build_iso9660_image(
            {
                "BDMV/index.bdmv": b"INDX0200" + b"\x00" * 32,
                "BDMV/PLAYLIST/00001.mpls": _make_mpls(["00001"], 5400, 12),
                "BDMV/STREAM/00001.m2ts": _build_bdav_m2ts(scrambled=True),
            }
        )
        non_bdmv_iso = _build_iso9660_image({"README.TXT": b"hello"})

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media_dir = root / "Media"
            disc_dir = media_dir / "Test.ISO.2026"
            disc_dir.mkdir(parents=True)
            out_dir = root / "Out"
            out_dir.mkdir()

            iso_file = disc_dir / "Test.ISO.2026.1080p.Blu-ray.iso"
            iso_file.write_bytes(iso_bytes)

            enc_iso = media_dir / "Encrypted.iso"
            enc_iso.write_bytes(encrypted_iso_bytes)

            data_iso = media_dir / "DataOnly.iso"
            data_iso.write_bytes(non_bdmv_iso)

            # Matching subtitle & unrelated subtitle in same disc_dir
            ext_sub = disc_dir / "Test.ISO.2026.1080p.Blu-ray.chs.ass"
            ext_sub.write_text(
                "[Script Info]\nScriptType: v4.00+\nTitle: T\n\n"
                "[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
                "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
                "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
                "Alignment, MarginL, MarginR, MarginV, Encoding\n"
                "Style: Default,Arial,24,&H00FFFFFF,&H000000FF,&H00000000,"
                "&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1\n\n"
                "[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,中文字幕\n",
                encoding="utf-8",
            )

            engine = SubtitleEngine()
            inv = engine.scan_sources([str(disc_dir)])
            self.assertEqual(len(inv.videos), 1)
            vid = inv.videos[0]
            self.assertEqual(vid.source_type, "iso")
            self.assertEqual(vid.playlist_name, "00001.mpls")
            self.assertTrue(is_iso_ref(vid.path))
            self.assertEqual([p.playlist_name for p in vid.playlists], ["00001.mpls", "00002.mpls"])

            report = engine.match_episodes(inv)
            self.assertEqual(len(report.groups), 1)
            self.assertTrue(report.groups[0].group_key.startswith("iso::"))
            self.assertEqual(report.groups[0].matched_count, 1)
            self.assertEqual(report.groups[0].bindings_by_video[vid.id][0].status, "confirmed")

            # Encrypted & non-BDMV ISO diagnostic messages
            self.assertEqual(inspect_iso_error(enc_iso), "该 ISO 已加密，无法直接混流")
            self.assertEqual(inspect_iso_error(data_iso), "该 ISO 未包含 BDMV 蓝光结构")

            # Real mkvmerge probe + mux test when mkvmerge is installed locally
            tool_status = detect_tools()
            if tool_status.mkvmerge_available:
                real_backend = MkvmergeBackend()
                core = MuxCore(backend=real_backend)
                probe = core.probe_video(vid.path)
                self.assertEqual(probe.path, vid.path)
                self.assertTrue(any(t.track_type == "video" for t in probe.tracks))
                self.assertTrue(any(t.track_type == "audio" for t in probe.tracks))

                preset = MuxPreset(
                    id="iso",
                    name="ISO",
                    keep_original_audio=True,
                    keep_original_subs=True,
                    output_dir=str(out_dir),
                )
                plan = core.build_episode_plan(
                    vid,
                    probe,
                    report.groups[0].bindings_by_video[vid.id],
                    inv,
                    preset,
                    sub_engine=engine,
                )
                self.assertEqual(plan.output_filename, "Test.ISO.2026.1080p.Blu-ray.mkv")
                mux_res = real_backend.mux(plan, duplicate_policy="overwrite")
                self.assertTrue(mux_res.success, mux_res.error_message)
                self.assertTrue(Path(mux_res.output_path).is_file())
                # Also reject encrypted ISO during probe
                with self.assertRaisesRegex(RuntimeError, "加密"):
                    real_backend.probe(make_iso_ref(enc_iso, "BDMV/PLAYLIST/00001.mpls"))

            # Full AppService + HTTP API flow for ISO
            probe_1 = MediaProbeResult(
                path=make_iso_ref(iso_file, "BDMV/PLAYLIST/00001.mpls"),
                container="MPEG-TS",
                resolution="1080p",
                video_codec="MPEG-2",
                tracks=[
                    EmbeddedTrack(track_id=0, track_type="video", codec="MPEG-2"),
                    EmbeddedTrack(
                        track_id=1,
                        track_type="audio",
                        codec="LPCM",
                        codec_label="LPCM.2.0",
                        language="jpn",
                        language_label="日语",
                        is_default=True,
                    ),
                ],
            )
            probe_2 = MediaProbeResult(
                path=make_iso_ref(iso_file, "BDMV/PLAYLIST/00002.mpls"),
                container="MPEG-TS",
                resolution="1080p",
                video_codec="MPEG-2",
                tracks=[
                    EmbeddedTrack(track_id=0, track_type="video", codec="MPEG-2"),
                    EmbeddedTrack(
                        track_id=1,
                        track_type="audio",
                        codec="TrueHD",
                        codec_label="TrueHD.7.1",
                        language="eng",
                        language_label="英语",
                        is_default=True,
                    ),
                ],
            )
            fake_backend = FakeMuxBackend(
                probe_map={probe_1.path: probe_1, probe_2.path: probe_2},
                write_output=True,
            )
            svc = AppService(
                backend=fake_backend,
                use_mock=False,
                config_path=root / "config.json",
            )
            svc.update_settings(
                {"input_dir": str(media_dir), "output_dir": str(out_dir)}
            )
            sources = svc.list_media_sources()
            self.assertTrue(
                any(
                    s["name"] == "Test.ISO.2026.1080p.Blu-ray" and s["kind"] == "iso"
                    for s in sources
                )
            )

            # Single encrypted / invalid ISO import raises crisp ValueError
            with self.assertRaisesRegex(ValueError, "未包含 BDMV"):
                svc.import_paths([str(data_iso)], replace=True)
            fake_backend.set_probe(
                make_iso_ref(enc_iso, "BDMV/PLAYLIST/00001.mpls"),
                MediaProbeResult(path=make_iso_ref(enc_iso, "BDMV/PLAYLIST/00001.mpls")),
            )
            with self.assertRaisesRegex(ValueError, "已加密"):
                svc.import_paths([str(enc_iso)], replace=True)

            st = svc.import_paths([str(iso_file)], replace=True)
            self.assertEqual(len(st["videos"]), 1)
            iso_vid = st["videos"][0]["id"]
            self.assertEqual(st["plans_by_video"][iso_vid]["source_type"], "iso")
            self.assertEqual(st["plans_by_video"][iso_vid]["playlist_name"], "00001.mpls")

            # Switch playlist & reset
            st_sw = svc.update_episode_override(iso_vid, {"playlist_name": "00002.mpls"})
            self.assertEqual(
                st_sw["plans_by_video"][iso_vid]["playlist_name"], "00002.mpls"
            )
            st_rst = svc.reset_episode_override(iso_vid)
            self.assertEqual(
                st_rst["plans_by_video"][iso_vid]["playlist_name"], "00001.mpls"
            )

            # Enqueue ISO job and confirm clean title (not .mpls)
            start_res = svc.start_queue([iso_vid])
            job = start_res["state"]["queue"][0]
            self.assertEqual(job["source_type"], "iso")
            self.assertEqual(job["title"], "Test.ISO.2026.1080p.Blu-ray")
            svc.shutdown()


if __name__ == "__main__":
    unittest.main()
