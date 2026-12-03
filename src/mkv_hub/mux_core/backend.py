"""Subprocess mux backends (MkvmergeBackend and CI-safe FakeMuxBackend)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Callable
from uuid import uuid4

from mkv_hub.contracts import (
    AppSettings,
    DuplicatePolicy,
    EmbeddedTrack,
    EpisodePlan,
    MediaProbeResult,
    MuxResult,
    PlannedTrack,
    ToolStatus,
    TrackType,
)

WINDOWS_DEFAULT_MKVMERGE_PATHS: tuple[str, ...] = (
    r"C:\Program Files\MKVToolNix\mkvmerge.exe",
    r"C:\Program Files (x86)\MKVToolNix\mkvmerge.exe",
)

_PROGRESS_RE = re.compile(r"(?:Progress|进度|#GUI#progress)\s*[:：]?\s*(\d{1,3})\s*%")

_TRANSCODE_FALLBACK_ENCODINGS: tuple[str, ...] = (
    "utf-8-sig",
    "utf-16",
    "gb18030",
    "big5",
    "shift_jis",
    "cp932",
    "latin-1",
)


def _same_path(left: str | Path, right: str | Path) -> bool:
    try:
        return os.path.normcase(os.path.abspath(str(left))) == os.path.normcase(
            os.path.abspath(str(right))
        )
    except OSError:
        return str(left) == str(right)


def _resolve_executable(
    configured_path: str,
    binary_names: tuple[str, ...],
    fallback_paths: tuple[str, ...] = (),
) -> str:
    candidate = configured_path.strip()
    if candidate:
        p = Path(candidate)
        if p.is_file():
            return str(p)
        resolved = shutil.which(candidate)
        if resolved:
            return resolved

    for name in binary_names:
        resolved = shutil.which(name)
        if resolved:
            return resolved

    for fallback in fallback_paths:
        if Path(fallback).is_file():
            return fallback

    return ""


_UNSET = object()


@lru_cache(maxsize=16)
def _select_ui_language(mkvmerge_path: str) -> str | None:
    """Return supported English --ui-language code for mkvmerge, or None to use default."""
    candidate = mkvmerge_path.strip()
    if not candidate or not Path(candidate).is_file():
        return None
    try:
        proc = subprocess.run(
            [candidate, "--ui-language", "list"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None

    output = proc.stdout or proc.stderr or ""
    codes: set[str] = set()
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped or stripped.endswith((":", "：")):
            continue
        code = stripped.split(None, 1)[0]
        if code:
            codes.add(code)

    for preferred in ("en", "en_US"):
        if preferred in codes:
            return preferred
    return None


def _read_mkvmerge_version(mkvmerge_path: str) -> str:
    try:
        proc = subprocess.run(
            [mkvmerge_path, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    output = (proc.stdout or proc.stderr or "").strip()
    return output.splitlines()[0].strip() if output else ""


def detect_tools(settings: AppSettings | None = None) -> ToolStatus:
    """Detect mkvmerge (required) and ffmpeg (optional)."""
    cfg = settings or AppSettings()
    mkvmerge_path = _resolve_executable(
        cfg.mkvmerge_path,
        ("mkvmerge", "mkvmerge.exe"),
        WINDOWS_DEFAULT_MKVMERGE_PATHS,
    )
    mkvmerge_version = _read_mkvmerge_version(mkvmerge_path) if mkvmerge_path else ""
    mkvmerge_available = bool(mkvmerge_path and mkvmerge_version)

    ffmpeg_path = _resolve_executable(
        cfg.ffmpeg_path,
        ("ffmpeg", "ffmpeg.exe"),
    )
    ffmpeg_available = bool(ffmpeg_path)

    return ToolStatus(
        mkvmerge_available=mkvmerge_available,
        mkvmerge_path=mkvmerge_path,
        mkvmerge_version=mkvmerge_version,
        ffmpeg_available=ffmpeg_available,
        ffmpeg_path=ffmpeg_path,
    )


def map_language_label(
    language: str,
    language_ietf: str = "",
    track_name: str = "",
) -> str:
    """Map container language tags and track name hints to minimalist UI labels."""
    name_low = track_name.lower()
    if "简日" in track_name or ("简" in track_name and "日" in track_name):
        return "简日"
    if "繁日" in track_name or ("繁" in track_name and "日" in track_name):
        return "繁日"
    if "简英" in track_name or ("简" in track_name and "英" in track_name):
        return "简英"
    if "繁英" in track_name or ("繁" in track_name and "英" in track_name):
        return "繁英"
    if "双语" in track_name or "bilingual" in name_low:
        return "双语"
    if any(k in track_name for k in ("特效", "歌词")) or any(
        k in name_low for k in ("signs", "songs", "oped", "effects")
    ):
        return "特效"
    if any(k in track_name for k in ("简体", "简中")) or any(
        token in name_low for token in ("chs", "gb", "sc")
    ):
        return "简体"
    if any(k in track_name for k in ("繁体", "繁中")) or any(
        token in name_low for token in ("cht", "big5", "tc")
    ):
        return "繁体"

    for raw in (language_ietf, language):
        code = (raw or "").strip().lower().replace("_", "-")
        if not code or code == "und":
            continue
        if code in {"zh-hans", "zh-cn", "zh-sg", "chs", "sc"} or code.startswith(
            "zh-hans-"
        ):
            return "简体"
        if code in {"zh-hant", "zh-tw", "zh-hk", "zh-mo", "cht", "tc"} or code.startswith(
            "zh-hant-"
        ):
            return "繁体"
        if code in {"chi", "zho", "zh"}:
            return "简体"
        if code in {"ja", "jpn"} or code.startswith("ja-"):
            return "日语"
        if code in {"en", "eng"} or code.startswith("en-"):
            return "英语"
        if code in {"ko", "kor"} or code.startswith("ko-"):
            return "韩语"

    return "未知"


def parse_mkvmerge_progress(line: str) -> int | None:
    """Extract 0-100 progress percentage from an mkvmerge output line."""
    match = _PROGRESS_RE.search(line)
    if not match:
        return None
    value = int(match.group(1))
    return max(0, min(100, value))


def transcode_to_utf8(
    source_path: str,
    source_encoding: str | None,
    dest_dir: Path,
    index: int,
) -> str:
    """Transcode a non-UTF-8 text subtitle into a temporary UTF-8 file."""
    src = Path(source_path)
    raw = src.read_bytes()

    candidates: list[str] = []
    if source_encoding:
        candidates.append(source_encoding)
    for enc in _TRANSCODE_FALLBACK_ENCODINGS:
        if enc.lower() not in {c.lower() for c in candidates}:
            candidates.append(enc)

    text: str | None = None
    last_error: UnicodeDecodeError | None = None
    for enc in candidates:
        try:
            text = raw.decode(enc)
            break
        except (LookupError, UnicodeDecodeError) as exc:
            if isinstance(exc, UnicodeDecodeError):
                last_error = exc
            continue

    if text is None:
        if last_error is not None:
            raise last_error
        text = raw.decode("utf-8", errors="replace")

    dest_dir.mkdir(parents=True, exist_ok=True)
    suffix = src.suffix or ".ass"
    target = dest_dir / f"sub_{index}{suffix}"
    target.write_text(text, encoding="utf-8")
    return str(target)


def resolve_output_target(
    output_path: str,
    source_paths: list[str],
    duplicate_policy: DuplicatePolicy,
) -> tuple[Path, bool]:
    """Resolve final output path and whether muxing should be skipped."""
    target = Path(output_path)
    if not target.suffix:
        target = target.with_suffix(".mkv")

    conflicts_source = any(_same_path(target, src) for src in source_paths if src)
    exists_or_conflicts = target.exists() or conflicts_source

    if duplicate_policy == "skip" and target.exists():
        return target, True

    if duplicate_policy == "rename" and exists_or_conflicts:
        stem = target.stem
        suffix = target.suffix or ".mkv"
        parent = target.parent
        counter = 1
        while True:
            candidate = parent / f"{stem} ({counter}){suffix}"
            if not candidate.exists() and not any(
                _same_path(candidate, src) for src in source_paths if src
            ):
                return candidate, False
            counter += 1

    return target, False


def _embedded_track_selection_args(
    embedded_tracks: list[PlannedTrack],
    track_type: TrackType,
    enable_flag: str,
    disable_flag: str,
) -> list[str]:
    typed = [
        t
        for t in embedded_tracks
        if t.track_type == track_type and t.source_track_id is not None
    ]
    if not typed:
        return []
    enabled_ids = [str(t.source_track_id) for t in typed if t.enabled]
    if not enabled_ids:
        return [disable_flag]
    if len(enabled_ids) < len(typed):
        return [enable_flag, ",".join(enabled_ids)]
    return []


def _track_flag_args(track_id: int, track: PlannedTrack) -> list[str]:
    lang = (track.bcp47 or track.iso639_2 or "und").strip() or "und"
    return [
        "--track-name",
        f"{track_id}:{track.track_name}",
        "--language",
        f"{track_id}:{lang}",
        "--default-track-flag",
        f"{track_id}:{'yes' if track.is_default else 'no'}",
        "--forced-display-flag",
        f"{track_id}:{'yes' if track.is_forced else 'no'}",
    ]


def build_mkvmerge_command(
    plan: EpisodePlan,
    *,
    mkvmerge_bin: str = "mkvmerge",
    output_path: str | None = None,
    external_path_overrides: dict[str, str] | None = None,
    include_ui_language: bool = True,
    ui_language: str | None | object = _UNSET,
) -> list[str]:
    """Construct an mkvmerge CLI argument vector for an EpisodePlan."""
    cmd: list[str] = [mkvmerge_bin]
    if include_ui_language:
        resolved_lang = (
            _select_ui_language(mkvmerge_bin)
            if ui_language is _UNSET
            else ui_language
        )
        if isinstance(resolved_lang, str) and resolved_lang:
            cmd.extend(["--ui-language", resolved_lang])
    cmd.extend(["--output", output_path or plan.output_path])

    embedded = [t for t in plan.tracks if t.source == "embedded"]
    cmd.extend(
        _embedded_track_selection_args(
            embedded, "video", "--video-tracks", "--no-video"
        )
    )
    cmd.extend(
        _embedded_track_selection_args(
            embedded, "audio", "--audio-tracks", "--no-audio"
        )
    )
    cmd.extend(
        _embedded_track_selection_args(
            embedded, "subtitle", "--subtitle-tracks", "--no-subtitles"
        )
    )

    for track in embedded:
        if track.enabled and track.source_track_id is not None:
            cmd.extend(_track_flag_args(track.source_track_id, track))

    cmd.append(plan.video.path)

    overrides = external_path_overrides or {}
    for track in plan.tracks:
        if track.source != "external" or not track.enabled:
            continue
        effective_path = overrides.get(track.track_key, track.source_path)
        cmd.extend(_track_flag_args(0, track))
        cmd.append(effective_path)

    for font_path in plan.attached_fonts:
        cmd.extend(["--attachment-name", Path(font_path).name, "--attach-file", font_path])

    return cmd


def _parse_probe_json(video_path: str, raw_json: str) -> MediaProbeResult:
    data = json.loads(raw_json)
    container_info = data.get("container") or {}
    container_type = str(container_info.get("type") or "")
    container_props = container_info.get("properties") or {}
    raw_duration = container_props.get("duration")
    duration_ms = (
        int(raw_duration) // 1_000_000
        if isinstance(raw_duration, (int, float))
        else None
    )

    tracks: list[EmbeddedTrack] = []
    for raw_track in data.get("tracks") or []:
        if not isinstance(raw_track, dict):
            continue
        raw_type = str(raw_track.get("type") or "")
        if raw_type == "subtitles":
            track_type: TrackType = "subtitle"
        elif raw_type in ("video", "audio"):
            track_type = raw_type  # type: ignore[assignment]
        else:
            continue

        props = raw_track.get("properties") or {}
        language = str(props.get("language") or "und")
        language_ietf = str(props.get("language_ietf") or "")
        track_name = str(props.get("track_name") or "")
        effective_lang = (
            language_ietf
            if language_ietf and language_ietf.lower() != "und"
            else language
        )
        tracks.append(
            EmbeddedTrack(
                track_id=int(raw_track["id"]),
                track_type=track_type,
                codec=str(raw_track.get("codec") or ""),
                language=effective_lang or "und",
                language_label=map_language_label(language, language_ietf, track_name),
                track_name=track_name,
                is_default=bool(props.get("default_track", False)),
                is_forced=bool(props.get("forced_track", False)),
            )
        )

    return MediaProbeResult(
        path=video_path,
        container=container_type,
        duration_ms=duration_ms,
        tracks=tracks,
    )


def _prepare_transcoded_externals(
    plan: EpisodePlan,
    temp_dir: Path,
) -> tuple[dict[str, str], list[tuple[str, str, str]]]:
    overrides: dict[str, str] = {}
    records: list[tuple[str, str, str]] = []
    for idx, track in enumerate(plan.tracks):
        if (
            track.source == "external"
            and track.enabled
            and track.needs_transcode
        ):
            ext = Path(track.source_path).suffix.lower()
            if ext in {".sup", ".idx"}:
                continue
            temp_path = transcode_to_utf8(
                track.source_path,
                track.source_encoding,
                temp_dir,
                idx,
            )
            overrides[track.track_key] = temp_path
            records.append(
                (track.source_path, temp_path, track.source_encoding or "")
            )
    return overrides, records


class MkvmergeBackend:
    """Real mkvmerge CLI implementation of contracts.MuxBackend."""

    def __init__(self, settings: AppSettings | None = None) -> None:
        self._settings = settings or AppSettings()

    def update_settings(self, settings: AppSettings) -> None:
        self._settings = settings

    def detect_tools(self, settings: AppSettings | None = None) -> ToolStatus:
        return detect_tools(settings or self._settings)

    def probe(self, video_path: str) -> MediaProbeResult:
        if not Path(video_path).is_file():
            raise FileNotFoundError(f"文件不存在: {video_path}")

        status = self.detect_tools()
        if not status.mkvmerge_available or not status.mkvmerge_path:
            raise FileNotFoundError("缺少 mkvmerge")

        probe_cmd = [status.mkvmerge_path]
        ui_lang = _select_ui_language(status.mkvmerge_path)
        if ui_lang:
            probe_cmd.extend(["--ui-language", ui_lang])
        probe_cmd.extend(["-J", video_path])

        proc = subprocess.run(
            probe_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(detail or f"mkvmerge -J 执行失败 ({proc.returncode})")

        return _parse_probe_json(video_path, proc.stdout)

    def mux(
        self,
        plan: EpisodePlan,
        *,
        duplicate_policy: DuplicatePolicy = "rename",
        on_progress: Callable[[int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> MuxResult:
        if cancel_check and cancel_check():
            return MuxResult(
                success=False,
                output_path=plan.output_path,
                error_message="已取消",
            )

        status = self.detect_tools()
        if not status.mkvmerge_available or not status.mkvmerge_path:
            return MuxResult(
                success=False,
                output_path=plan.output_path,
                error_message="缺少 mkvmerge",
            )

        target_path, should_skip = resolve_output_target(
            plan.output_path,
            [plan.video.path],
            duplicate_policy,
        )
        if should_skip:
            return MuxResult(
                success=True,
                output_path=str(target_path),
                skipped=True,
            )

        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_output = target_path.with_name(
            f"{target_path.name}.{uuid4().hex[:8]}.tmp"
        )

        command: list[str] = []
        try:
            with tempfile.TemporaryDirectory(prefix="mkv_hub_sub_") as tmp_dir:
                ext_overrides, _ = _prepare_transcoded_externals(plan, Path(tmp_dir))
                ui_lang = _select_ui_language(status.mkvmerge_path)
                command = build_mkvmerge_command(
                    plan,
                    mkvmerge_bin=status.mkvmerge_path,
                    output_path=str(tmp_output),
                    external_path_overrides=ext_overrides,
                    ui_language=ui_lang,
                )

                proc = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    bufsize=0,
                )

                output_lines: list[str] = []
                last_progress = -1

                def _drain_output() -> None:
                    nonlocal last_progress
                    assert proc.stdout is not None
                    buf = bytearray()
                    while True:
                        chunk = proc.stdout.read(256)
                        if not chunk:
                            break
                        for byte in chunk:
                            if byte in (10, 13):  # \n or \r
                                if buf:
                                    line = buf.decode("utf-8", errors="replace").strip()
                                    buf.clear()
                                    if line:
                                        output_lines.append(line)
                                        pct = parse_mkvmerge_progress(line)
                                        if pct is not None and pct != last_progress:
                                            last_progress = pct
                                            if on_progress:
                                                on_progress(pct)
                            else:
                                buf.append(byte)
                    if buf:
                        line = buf.decode("utf-8", errors="replace").strip()
                        if line:
                            output_lines.append(line)
                            pct = parse_mkvmerge_progress(line)
                            if pct is not None and pct != last_progress:
                                last_progress = pct
                                if on_progress:
                                    on_progress(pct)

                reader = threading.Thread(target=_drain_output, daemon=True)
                reader.start()

                cancelled = False
                try:
                    while proc.poll() is None:
                        if cancel_check and cancel_check():
                            cancelled = True
                            proc.terminate()
                            try:
                                proc.wait(timeout=3.0)
                            except subprocess.TimeoutExpired:
                                proc.kill()
                                proc.wait(timeout=3.0)
                            break
                        time.sleep(0.05)

                    reader.join(timeout=2.0)
                finally:
                    if proc.stdout is not None:
                        try:
                            proc.stdout.close()
                        except OSError:
                            pass
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=2.0)

                if cancelled or (cancel_check and cancel_check()):
                    return MuxResult(
                        success=False,
                        output_path=str(target_path),
                        error_message="已取消",
                        command=command,
                    )

                returncode = proc.returncode if proc.returncode is not None else 2
                if returncode not in (0, 1) or not tmp_output.exists():
                    tail = "\n".join(output_lines[-5:]).strip()
                    return MuxResult(
                        success=False,
                        output_path=str(target_path),
                        error_message=tail or f"mkvmerge 退出码 {returncode}",
                        command=command,
                    )

                os.replace(tmp_output, target_path)
                if on_progress and last_progress < 100:
                    on_progress(100)

                return MuxResult(
                    success=True,
                    output_path=str(target_path),
                    command=command,
                )
        except Exception as exc:  # noqa: BLE001
            return MuxResult(
                success=False,
                output_path=str(target_path),
                error_message=str(exc) or "混流失败",
                command=command,
            )
        finally:
            if tmp_output.exists():
                try:
                    tmp_output.unlink()
                except OSError:
                    pass


class FakeMuxBackend:
    """In-memory / filesystem CI mock implementing contracts.MuxBackend."""

    def __init__(
        self,
        *,
        tool_status: ToolStatus | None = None,
        probe_map: dict[str, MediaProbeResult] | None = None,
        probe_fn: Callable[[str], MediaProbeResult] | None = None,
        progress_steps: list[int] | None = None,
        step_delay: float = 0.0,
        fail_paths: set[str] | None = None,
        error_message: str = "混流失败",
        write_output: bool = True,
    ) -> None:
        self._tool_status = tool_status or ToolStatus(
            mkvmerge_available=True,
            mkvmerge_path="fake-mkvmerge",
            mkvmerge_version="mkvmerge v103.0 (Fake)",
            ffmpeg_available=False,
            ffmpeg_path="",
        )
        self._probe_map = dict(probe_map or {})
        self._probe_fn = probe_fn
        self._progress_steps = list(progress_steps if progress_steps is not None else [25, 60, 100])
        self._step_delay = step_delay
        self._fail_paths = set(fail_paths or set())
        self._error_message = error_message
        self._write_output = write_output

        self.commands: list[list[str]] = []
        self.transcoded_files: list[tuple[str, str, str]] = []
        self.transcoded_contents: dict[str, str] = {}
        self.mux_calls: list[EpisodePlan] = []
        self._lock = threading.Lock()

    def set_probe(self, video_path: str, result: MediaProbeResult) -> None:
        with self._lock:
            self._probe_map[video_path] = result

    def set_fail_paths(self, fail_paths: set[str]) -> None:
        with self._lock:
            self._fail_paths = set(fail_paths)

    def detect_tools(self, settings: AppSettings | None = None) -> ToolStatus:
        if settings and settings.mkvmerge_path == "__missing__":
            return ToolStatus(mkvmerge_available=False)
        return self._tool_status

    def probe(self, video_path: str) -> MediaProbeResult:
        if self._probe_fn is not None:
            return self._probe_fn(video_path)
        with self._lock:
            if video_path in self._probe_map:
                return self._probe_map[video_path]
        return MediaProbeResult(
            path=video_path,
            container="Matroska",
            duration_ms=1_440_000,
            tracks=[
                EmbeddedTrack(
                    track_id=0,
                    track_type="video",
                    codec="HEVC",
                    language="und",
                    language_label="未知",
                    is_default=True,
                ),
                EmbeddedTrack(
                    track_id=1,
                    track_type="audio",
                    codec="AAC",
                    language="jpn",
                    language_label="日语",
                    is_default=True,
                ),
            ],
        )

    def mux(
        self,
        plan: EpisodePlan,
        *,
        duplicate_policy: DuplicatePolicy = "rename",
        on_progress: Callable[[int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> MuxResult:
        with self._lock:
            self.mux_calls.append(plan)

        if cancel_check and cancel_check():
            return MuxResult(
                success=False,
                output_path=plan.output_path,
                error_message="已取消",
            )

        if not self._tool_status.mkvmerge_available:
            return MuxResult(
                success=False,
                output_path=plan.output_path,
                error_message="缺少 mkvmerge",
            )

        target_path, should_skip = resolve_output_target(
            plan.output_path,
            [plan.video.path],
            duplicate_policy,
        )
        if should_skip:
            return MuxResult(
                success=True,
                output_path=str(target_path),
                skipped=True,
            )

        tmp_output = target_path.with_name(
            f"{target_path.name}.{uuid4().hex[:8]}.tmp"
        )
        command: list[str] = []

        try:
            with tempfile.TemporaryDirectory(prefix="mkv_hub_fake_") as tmp_dir:
                ext_overrides, records = _prepare_transcoded_externals(
                    plan, Path(tmp_dir)
                )
                transcoded_snapshot = {
                    src: Path(tmp_p).read_text(encoding="utf-8")
                    for src, tmp_p, _ in records
                }
                command = build_mkvmerge_command(
                    plan,
                    mkvmerge_bin=self._tool_status.mkvmerge_path or "fake-mkvmerge",
                    output_path=str(tmp_output),
                    external_path_overrides=ext_overrides,
                )
                with self._lock:
                    self.commands.append(command)
                    self.transcoded_files.extend(records)
                    self.transcoded_contents.update(transcoded_snapshot)

                if self._write_output:
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    payload = {
                        "video": plan.video.path,
                        "command": command,
                        "tracks": [t.track_key for t in plan.tracks if t.enabled],
                        "fonts": list(plan.attached_fonts),
                    }
                    tmp_output.write_text(
                        json.dumps(payload, ensure_ascii=False),
                        encoding="utf-8",
                    )

                for step in self._progress_steps:
                    if self._step_delay > 0:
                        time.sleep(self._step_delay)
                    if cancel_check and cancel_check():
                        return MuxResult(
                            success=False,
                            output_path=str(target_path),
                            error_message="已取消",
                            command=command,
                        )
                    if on_progress:
                        on_progress(step)

                with self._lock:
                    should_fail = (
                        plan.video.path in self._fail_paths
                        or plan.output_path in self._fail_paths
                        or str(target_path) in self._fail_paths
                    )
                if should_fail:
                    return MuxResult(
                        success=False,
                        output_path=str(target_path),
                        error_message=self._error_message,
                        command=command,
                    )

                if self._write_output and tmp_output.exists():
                    os.replace(tmp_output, target_path)

                return MuxResult(
                    success=True,
                    output_path=str(target_path),
                    command=command,
                )
        finally:
            if tmp_output.exists():
                try:
                    tmp_output.unlink()
                except OSError:
                    pass
