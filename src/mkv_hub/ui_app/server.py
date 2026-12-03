"""Local HTTP API and static asset server for mkv-hub."""

from __future__ import annotations

import json
import mimetypes
import os
import socket
import subprocess
import sys
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from mkv_hub.contracts import SUBTITLE_EXTENSIONS, VIDEO_EXTENSIONS
from mkv_hub.ui_app.state import AppService, is_desktop_open_supported

STATIC_DIR = Path(__file__).resolve().parent / "static"
_MEDIA_EXTENSIONS: frozenset[str] = VIDEO_EXTENSIONS | SUBTITLE_EXTENSIONS
_POSIX_ROOT_SKIP: frozenset[str] = frozenset(
    {
        "proc",
        "sys",
        "dev",
        "run",
        "boot",
        "etc",
        "lib",
        "lib64",
        "bin",
        "sbin",
        "usr",
        "var",
    }
)


class DialogHandlers:
    """Optional desktop dialog callbacks injected by pywebview shell."""

    def __init__(
        self,
        *,
        pick_files: Callable[[], list[str]] | None = None,
        pick_folder: Callable[[], list[str]] | None = None,
        pick_output_dir: Callable[[], str | None] | None = None,
    ) -> None:
        self.pick_files = pick_files
        self.pick_folder = pick_folder
        self.pick_output_dir = pick_output_dir


def _open_directory(path_str: str) -> None:
    if not is_desktop_open_supported():
        raise RuntimeError("当前环境不支持打开目录")
    target = Path(path_str)
    if target.is_file():
        target = target.parent
    if not target.is_dir():
        raise FileNotFoundError("目录不存在")
    if sys.platform.startswith("win"):
        os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


def _default_browse_dir() -> Path:
    candidates: list[Path] = []
    env_media = os.environ.get("MKV_HUB_MEDIA_DIR", "").strip()
    if env_media:
        candidates.append(Path(env_media))
    if os.name != "nt":
        candidates.extend([Path("/media"), Path("/data")])
    candidates.append(Path.home())
    for cand in candidates:
        try:
            if cand.is_dir():
                return cand.resolve()
        except OSError:
            continue
    return Path.cwd().resolve()


def _browse_roots() -> list[dict[str, str]]:
    roots: list[dict[str, str]] = []
    seen: set[str] = set()

    def add_root(name: str, p: Path) -> None:
        try:
            if not p.is_dir():
                return
            resolved = str(p.resolve())
        except OSError:
            return
        if resolved in seen:
            return
        seen.add(resolved)
        roots.append({"name": name, "path": resolved})

    env_media = os.environ.get("MKV_HUB_MEDIA_DIR", "").strip()
    if env_media:
        p = Path(env_media)
        add_root(p.name or str(p), p)
    if os.name != "nt":
        add_root("media", Path("/media"))
        add_root("data", Path("/data"))
        home = Path.home()
        add_root(home.name or "home", home)
        add_root("/", Path("/"))
    else:
        home = Path.home()
        add_root(home.name or "home", home)
        listdrives = getattr(os, "listdrives", None)
        drives = (
            listdrives()
            if callable(listdrives)
            else [
                f"{c}:\\"
                for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                if os.path.exists(f"{c}:\\")
            ]
        )
        for drv in drives:
            add_root(drv.rstrip("\\"), Path(drv))
    return roots


def list_filesystem(
    path_str: str | None = None, *, include_files: bool = False
) -> dict[str, Any]:
    """List server directories and optional media/subtitle files for web file browsing."""
    if path_str and path_str.strip():
        target = Path(path_str.strip()).expanduser()
        if not target.is_dir():
            raise FileNotFoundError("目录不存在")
        target = target.resolve()
    else:
        target = _default_browse_dir()

    is_posix_root = os.name != "nt" and str(target) == "/"
    dirs: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []

    with os.scandir(target) as it:
        for entry in it:
            name = entry.name
            if name.startswith("."):
                continue
            if is_posix_root and name in _POSIX_ROOT_SKIP:
                continue
            try:
                if entry.is_dir():
                    dirs.append({"name": name, "path": entry.path, "is_dir": True})
                elif include_files and entry.is_file():
                    if Path(name).suffix.lower() in _MEDIA_EXTENSIONS:
                        files.append(
                            {"name": name, "path": entry.path, "is_dir": False}
                        )
            except OSError:
                continue

    dirs.sort(key=lambda item: (item["name"].lower(), item["name"]))
    files.sort(key=lambda item: (item["name"].lower(), item["name"]))

    parent_path = str(target.parent) if target.parent != target else None
    return {
        "current_path": str(target),
        "parent_path": parent_path,
        "roots": _browse_roots(),
        "entries": dirs + files,
    }


class MkvHubRequestHandler(BaseHTTPRequestHandler):
    """HTTP request handler for static assets and JSON API endpoints."""

    def __init__(
        self,
        *args: Any,
        service: AppService,
        dialogs: DialogHandlers | None = None,
        static_dir: Path = STATIC_DIR,
        **kwargs: Any,
    ) -> None:
        self._service = service
        self._dialogs = dialogs or DialogHandlers()
        self._static_dir = static_dir
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length_hdr = self.headers.get("Content-Length", "0")
        try:
            length = int(length_hdr)
        except ValueError as exc:
            raise ValueError("请求体无效") from exc
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("请求格式错误") from exc
        if not isinstance(data, dict):
            raise ValueError("请求体格式错误")
        return data

    def _serve_static(self, rel_path: str) -> None:
        clean = "index.html" if rel_path in ("", "/") else rel_path.lstrip("/")
        if clean == "favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.end_headers()
            return
        candidate = (self._static_dir / clean).resolve()
        if not candidate.is_relative_to(self._static_dir.resolve()) or not candidate.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "资源不存在"})
            return
        mime, _ = mimetypes.guess_type(str(candidate))
        content_type = mime or "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript",
            "text/javascript",
        ):
            content_type = f"{content_type}; charset=utf-8"
        data = candidate.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        try:
            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"ok": True})
            elif path == "/api/state":
                self._send_json(HTTPStatus.OK, self._service.get_state())
            elif path == "/api/queue":
                self._send_json(HTTPStatus.OK, {"queue": self._service.get_queue()})
            elif path == "/api/presets":
                state = self._service.get_state()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "presets": state["presets"],
                        "active_preset_id": state["active_preset_id"],
                    },
                )
            elif path == "/api/settings":
                state = self._service.get_state()
                self._send_json(
                    HTTPStatus.OK,
                    {"settings": state["settings"], "tools": state["tools"]},
                )
            elif path == "/api/episode/preview":
                qs = parse_qs(parsed.query)
                video_id = (qs.get("video_id") or [""])[0]
                if not video_id:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "缺少视频标识"})
                    return
                preview = self._service.get_episode_preview(video_id)
                self._send_json(HTTPStatus.OK, preview)
            elif path == "/api/fs/list":
                qs = parse_qs(parsed.query)
                req_path = (qs.get("path") or [""])[0]
                include_files_raw = (qs.get("include_files") or ["0"])[0].strip().lower()
                include_files = include_files_raw in ("1", "true", "yes")
                self._send_json(
                    HTTPStatus.OK,
                    list_filesystem(req_path or None, include_files=include_files),
                )
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "接口不存在"})
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except PermissionError:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "无权访问该目录"})
        except KeyError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc.args[0])})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if not path.startswith("/api/"):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "接口不存在"})
            return

        try:
            body = self._read_json_body()
            if path == "/api/import":
                raw_paths = body.get("paths", [])
                if not isinstance(raw_paths, list):
                    raise ValueError("路径列表无效")
                state = self._service.import_paths([str(p) for p in raw_paths])
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/rematch":
                self._send_json(HTTPStatus.OK, self._service.rematch())
            elif path == "/api/clear":
                self._send_json(HTTPStatus.OK, self._service.clear_workbench())
            elif path == "/api/dialog/files":
                if self._dialogs.pick_files is None:
                    self._send_json(HTTPStatus.OK, {"supported": False, "paths": []})
                    return
                picked = self._dialogs.pick_files()
                if picked:
                    state = self._service.import_paths(picked)
                    self._send_json(
                        HTTPStatus.OK, {"supported": True, "paths": picked, "state": state}
                    )
                else:
                    self._send_json(HTTPStatus.OK, {"supported": True, "paths": []})
            elif path == "/api/dialog/folder":
                if self._dialogs.pick_folder is None:
                    self._send_json(HTTPStatus.OK, {"supported": False, "paths": []})
                    return
                picked = self._dialogs.pick_folder()
                if picked:
                    state = self._service.import_paths(picked)
                    self._send_json(
                        HTTPStatus.OK, {"supported": True, "paths": picked, "state": state}
                    )
                else:
                    self._send_json(HTTPStatus.OK, {"supported": True, "paths": []})
            elif path == "/api/dialog/output_dir":
                if self._dialogs.pick_output_dir is None:
                    self._send_json(HTTPStatus.OK, {"supported": False, "path": ""})
                    return
                picked_dir = self._dialogs.pick_output_dir()
                self._send_json(
                    HTTPStatus.OK, {"supported": True, "path": picked_dir or ""}
                )
            elif path == "/api/pending/assign":
                sub_id = str(body.get("subtitle_id", ""))
                vid = body.get("video_id")
                confirm = bool(body.get("confirm", True))
                state = self._service.assign_pending_subtitle(
                    sub_id, str(vid) if vid else None, confirm=confirm
                )
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/episode/override":
                vid = str(body.get("video_id", ""))
                if not vid:
                    raise ValueError("缺少视频标识")
                state = self._service.update_episode_override(vid, body)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/episode/reset":
                vid = str(body.get("video_id", ""))
                if not vid:
                    raise ValueError("缺少视频标识")
                state = self._service.reset_episode_override(vid)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/group/sync":
                gkey = str(body.get("group_key", ""))
                svid = str(body.get("source_video_id", ""))
                if not gkey or not svid:
                    raise ValueError("缺少分组或视频标识")
                state = self._service.sync_group_policy(gkey, svid)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/queue/start":
                vids = body.get("video_ids")
                confirmed = bool(body.get("confirmed_overwrite", False))
                result = self._service.start_queue(
                    [str(v) for v in vids] if isinstance(vids, list) else None,
                    confirmed_overwrite=confirmed,
                )
                status = (
                    HTTPStatus.CONFLICT
                    if result.get("needs_confirm")
                    else HTTPStatus.OK
                )
                self._send_json(status, result)
            elif path == "/api/queue/cancel":
                jid = body.get("job_id")
                state = self._service.cancel_queue(str(jid) if jid else None)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/queue/retry":
                jid = body.get("job_id")
                failed_only = bool(body.get("failed_only", False))
                state = self._service.retry_queue(
                    str(jid) if jid else None, failed_only=failed_only
                )
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/queue/clear_done":
                self._send_json(HTTPStatus.OK, self._service.clear_done_queue())
            elif path == "/api/queue/open_dir":
                dir_path = str(body.get("path", ""))
                if not dir_path:
                    raise ValueError("缺少目录路径")
                _open_directory(dir_path)
                self._send_json(HTTPStatus.OK, {"ok": True})
            elif path == "/api/presets":
                self._send_json(HTTPStatus.OK, self._service.save_preset(body))
            elif path == "/api/presets/select":
                pid = str(body.get("preset_id", ""))
                if not pid:
                    raise ValueError("缺少预设标识")
                self._send_json(HTTPStatus.OK, self._service.select_preset(pid))
            elif path == "/api/settings":
                self._send_json(HTTPStatus.OK, self._service.update_settings(body))
            elif path == "/api/tools/detect":
                self._send_json(HTTPStatus.OK, {"tools": self._service.detect_tools()})
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "接口不存在"})
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except KeyError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc.args[0])})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except RuntimeError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/presets/"):
            preset_id = unquote(path[len("/api/presets/") :]).strip()
            try:
                state = self._service.delete_preset(preset_id)
                self._send_json(HTTPStatus.OK, state)
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc.args[0])})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "接口不存在"})


class _IPv6ThreadingHTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6


def create_http_server(
    service: AppService,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    dialogs: DialogHandlers | None = None,
    static_dir: Path = STATIC_DIR,
) -> ThreadingHTTPServer:
    """Create a local ThreadingHTTPServer bound to host:port."""
    handler_cls = partial(
        MkvHubRequestHandler,
        service=service,
        dialogs=dialogs,
        static_dir=static_dir,
    )
    server_cls = _IPv6ThreadingHTTPServer if ":" in host else ThreadingHTTPServer
    return server_cls((host, port), handler_cls)
