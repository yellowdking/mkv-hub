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
from urllib.parse import parse_qs, urlparse

from mkv_hub.contracts import SUBTITLE_EXTENSIONS, VIDEO_EXTENSIONS
from mkv_hub.ui_app.auth import SESSION_COOKIE_NAME, AuthManager
from mkv_hub.ui_app.state import AppService, is_desktop_open_supported

STATIC_DIR = Path(__file__).resolve().parent / "static"
_MEDIA_EXTENSIONS: frozenset[str] = VIDEO_EXTENSIONS | SUBTITLE_EXTENSIONS | {".iso"}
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


def _default_browse_dir(
    preferred_dir: str | None = None, *, mode: str = "media"
) -> Path:
    candidates: list[Path] = []
    if preferred_dir and preferred_dir.strip():
        candidates.append(Path(preferred_dir.strip()))
    if mode in ("output", "output_dir"):
        out_env = os.environ.get("MKV_HUB_OUTPUT_DIR", "").strip()
        if out_env:
            candidates.append(Path(out_env))
        if os.name != "nt":
            candidates.extend([Path("/output"), Path("/media"), Path("/data")])
    else:
        for env_key in ("MKV_HUB_MEDIA_DIR", "MKV_HUB_INPUT_DIR"):
            val = os.environ.get(env_key, "").strip()
            if val:
                candidates.append(Path(val))
        if os.name != "nt":
            candidates.extend([Path("/media"), Path("/data"), Path("/output")])
    candidates.append(Path.home())
    for cand in candidates:
        try:
            if cand.is_dir():
                return cand.resolve()
        except OSError:
            continue
    return Path.cwd().resolve()


def _browse_roots(
    preferred_dir: str | None = None, *, mode: str = "media"
) -> list[dict[str, str]]:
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

    if preferred_dir and preferred_dir.strip():
        p = Path(preferred_dir.strip())
        add_root(p.name or str(p), p)
    if mode in ("output", "output_dir"):
        out_env = os.environ.get("MKV_HUB_OUTPUT_DIR", "").strip()
        if out_env:
            p = Path(out_env)
            add_root(p.name or str(p), p)
    else:
        for env_key in ("MKV_HUB_MEDIA_DIR", "MKV_HUB_INPUT_DIR"):
            val = os.environ.get(env_key, "").strip()
            if val:
                p = Path(val)
                add_root(p.name or str(p), p)
    if os.name != "nt":
        if mode in ("output", "output_dir"):
            add_root("output", Path("/output"))
            add_root("media", Path("/media"))
            add_root("data", Path("/data"))
        else:
            add_root("media", Path("/media"))
            add_root("data", Path("/data"))
            add_root("output", Path("/output"))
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
    path_str: str | None = None,
    *,
    include_files: bool = False,
    preferred_dir: str | None = None,
    mode: str = "media",
) -> dict[str, Any]:
    """List server directories and optional media/subtitle files for web file browsing."""
    if path_str and path_str.strip():
        target = Path(path_str.strip()).expanduser()
        if not target.is_dir():
            raise FileNotFoundError("目录不存在")
        target = target.resolve()
    else:
        target = _default_browse_dir(preferred_dir=preferred_dir, mode=mode)

    is_posix_root = os.name != "nt" and str(target) == "/"
    is_bdmv_dir = target.name.upper() == "BDMV"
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
                    if is_bdmv_dir and name.upper() == "BACKUP":
                        continue
                    dirs.append({"name": name, "path": entry.path, "is_dir": True})
                elif include_files and entry.is_file():
                    ext = Path(name).suffix.lower()
                    if ext in _MEDIA_EXTENSIONS and ext != ".mpls":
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
        "roots": _browse_roots(preferred_dir=preferred_dir, mode=mode),
        "entries": dirs + files,
    }


def _mark_authenticated_payload(payload: Any) -> None:
    if isinstance(payload, dict):
        auth = payload.get("auth")
        if isinstance(auth, dict):
            auth["authenticated"] = True
        nested = payload.get("state")
        if isinstance(nested, dict):
            _mark_authenticated_payload(nested)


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

    def _send_json(
        self,
        status: int,
        payload: Any,
        *,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for hdr_name, hdr_val in extra_headers:
                self.send_header(hdr_name, hdr_val)
        self.end_headers()
        self.wfile.write(body)

    def _get_session_token(self) -> str | None:
        cookie_header = self.headers.get("Cookie", "")
        if not cookie_header:
            return None
        for part in cookie_header.split(";"):
            key, sep, val = part.strip().partition("=")
            if sep and key == SESSION_COOKIE_NAME:
                return val.strip()
        return None

    def _require_auth(self) -> bool:
        if not self._service.is_auth_required():
            return True
        if self._service.verify_session_token(self._get_session_token()):
            return True
        self._send_json(
            HTTPStatus.UNAUTHORIZED,
            {"error": "请先登录", "auth_required": True},
        )
        return False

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
                return
            if path == "/api/auth/status":
                status_payload = self._service.get_auth_status(
                    self._get_session_token()
                )
                self._send_json(HTTPStatus.OK, status_payload)
                return

            if not self._require_auth():
                return

            if path == "/api/state":
                self._send_json(
                    HTTPStatus.OK, self._service.get_state(authenticated=True)
                )
            elif path == "/api/media/sources":
                sources = self._service.list_media_sources()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "media_sources": sources,
                        "input_dir": self._service.get_input_dir(),
                    },
                )
            elif path == "/api/queue":
                self._send_json(HTTPStatus.OK, {"queue": self._service.get_queue()})
            elif path == "/api/settings":
                state = self._service.get_state(authenticated=True)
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
                mode = (qs.get("mode") or ["media"])[0].strip().lower() or "media"
                preferred_dir = (
                    self._service.get_output_dir()
                    if mode in ("output", "output_dir")
                    else self._service.get_input_dir()
                )
                self._send_json(
                    HTTPStatus.OK,
                    list_filesystem(
                        req_path or None,
                        include_files=include_files,
                        preferred_dir=preferred_dir,
                        mode=mode,
                    ),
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
            if path == "/api/auth/login":
                password = str(body.get("password") or "")
                if not self._service.is_auth_required():
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "auth": self._service.get_auth_status(authenticated=True),
                        },
                    )
                    return
                if not self._service.verify_login(password):
                    self._send_json(
                        HTTPStatus.UNAUTHORIZED,
                        {"error": "密码错误", "auth_required": True},
                    )
                    return
                cookie_hdr = self._service.build_set_cookie_header()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "auth": self._service.get_auth_status(authenticated=True),
                    },
                    extra_headers=[("Set-Cookie", cookie_hdr)],
                )
                return

            if path == "/api/auth/logout":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True},
                    extra_headers=[
                        ("Set-Cookie", AuthManager.build_clear_cookie_header())
                    ],
                )
                return

            if path == "/api/auth/setup":
                if not self._require_auth():
                    return
                skip = bool(body.get("skip", False))
                password = str(body.get("password") or "")
                auth_status = self._service.setup_auth(password, skip=skip)
                if skip:
                    extra_headers = [
                        ("Set-Cookie", AuthManager.build_clear_cookie_header())
                    ]
                else:
                    extra_headers = [
                        ("Set-Cookie", self._service.build_set_cookie_header())
                    ]
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "auth": auth_status},
                    extra_headers=extra_headers,
                )
                return

            if not self._require_auth():
                return

            if path == "/api/media/scan":
                state = self._service.scan_media_sources()
                _mark_authenticated_payload(state)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/import":
                raw_paths = body.get("paths", [])
                if not isinstance(raw_paths, list):
                    raise ValueError("路径列表无效")
                replace = bool(body.get("replace", True))
                state = self._service.import_paths(
                    [str(p) for p in raw_paths], replace=replace
                )
                _mark_authenticated_payload(state)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/rematch":
                state = self._service.rematch()
                _mark_authenticated_payload(state)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/clear":
                state = self._service.clear_workbench()
                _mark_authenticated_payload(state)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/dialog/files":
                if self._dialogs.pick_files is None:
                    self._send_json(HTTPStatus.OK, {"supported": False, "paths": []})
                    return
                picked = self._dialogs.pick_files()
                if picked:
                    replace = bool(body.get("replace", False))
                    state = self._service.import_paths(picked, replace=replace)
                    _mark_authenticated_payload(state)
                    self._send_json(
                        HTTPStatus.OK,
                        {"supported": True, "paths": picked, "state": state},
                    )
                else:
                    self._send_json(HTTPStatus.OK, {"supported": True, "paths": []})
            elif path == "/api/dialog/folder":
                if self._dialogs.pick_folder is None:
                    self._send_json(HTTPStatus.OK, {"supported": False, "paths": []})
                    return
                picked = self._dialogs.pick_folder()
                if picked:
                    replace = bool(body.get("replace", True))
                    state = self._service.import_paths(picked, replace=replace)
                    _mark_authenticated_payload(state)
                    self._send_json(
                        HTTPStatus.OK,
                        {"supported": True, "paths": picked, "state": state},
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
                _mark_authenticated_payload(state)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/episode/override":
                vid = str(body.get("video_id", ""))
                if not vid:
                    raise ValueError("缺少视频标识")
                state = self._service.update_episode_override(vid, body)
                _mark_authenticated_payload(state)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/episode/bdinfo":
                vid = str(body.get("video_id", ""))
                raw_text = str(body.get("raw_text", ""))
                if not vid:
                    raise ValueError("缺少视频标识")
                state = self._service.apply_bdinfo(vid, raw_text)
                _mark_authenticated_payload(state)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/episode/reset":
                vid = str(body.get("video_id", ""))
                if not vid:
                    raise ValueError("缺少视频标识")
                state = self._service.reset_episode_override(vid)
                _mark_authenticated_payload(state)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/group/sync":
                gkey = str(body.get("group_key", ""))
                svid = str(body.get("source_video_id", ""))
                if not gkey or not svid:
                    raise ValueError("缺少分组或视频标识")
                state = self._service.sync_group_policy(gkey, svid)
                _mark_authenticated_payload(state)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/queue/start":
                vids = body.get("video_ids")
                confirmed = bool(body.get("confirmed_overwrite", False))
                result = self._service.start_queue(
                    [str(v) for v in vids] if isinstance(vids, list) else None,
                    confirmed_overwrite=confirmed,
                )
                _mark_authenticated_payload(result)
                status = (
                    HTTPStatus.CONFLICT
                    if result.get("needs_confirm")
                    else HTTPStatus.OK
                )
                self._send_json(status, result)
            elif path == "/api/queue/cancel":
                jid = body.get("job_id")
                state = self._service.cancel_queue(str(jid) if jid else None)
                _mark_authenticated_payload(state)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/queue/retry":
                jid = body.get("job_id")
                failed_only = bool(body.get("failed_only", False))
                state = self._service.retry_queue(
                    str(jid) if jid else None, failed_only=failed_only
                )
                _mark_authenticated_payload(state)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/queue/clear_done":
                state = self._service.clear_done_queue()
                _mark_authenticated_payload(state)
                self._send_json(HTTPStatus.OK, state)
            elif path == "/api/queue/open_dir":
                dir_path = str(body.get("path", ""))
                if not dir_path:
                    raise ValueError("缺少目录路径")
                _open_directory(dir_path)
                self._send_json(HTTPStatus.OK, {"ok": True})
            elif path == "/api/settings":
                had_clear = bool(body.get("clear_password"))
                had_new_pw = (
                    not had_clear
                    and isinstance(body.get("password"), str)
                    and bool(str(body.get("password") or "").strip())
                )
                state = self._service.update_settings(body)
                _mark_authenticated_payload(state)
                extra_headers: list[tuple[str, str]] = []
                if had_clear:
                    extra_headers.append(
                        ("Set-Cookie", AuthManager.build_clear_cookie_header())
                    )
                elif had_new_pw:
                    extra_headers.append(
                        ("Set-Cookie", self._service.build_set_cookie_header())
                    )
                self._send_json(
                    HTTPStatus.OK,
                    state,
                    extra_headers=extra_headers or None,
                )
            elif path == "/api/makemkv/key":
                action = body.get("action")
                key = body.get("key")
                passcode = body.get("passcode")
                res = self._service.update_makemkv_key(
                    action=str(action) if action else None,
                    key=str(key) if key is not None else None,
                    passcode=str(passcode) if passcode is not None else None,
                )
                _mark_authenticated_payload(res)
                self._send_json(HTTPStatus.OK, res)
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
        if parsed.path.startswith("/api/") and not self._require_auth():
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
