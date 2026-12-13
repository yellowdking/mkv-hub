"""CLI and desktop entry point for mkv-hub."""

from __future__ import annotations

import argparse
import json
import os
import threading
import time
import webbrowser
from typing import Sequence

from mkv_hub.toolchain import collect_dependency_report
from mkv_hub.ui_app.desktop import launch_desktop
from mkv_hub.ui_app.server import DialogHandlers, create_http_server
from mkv_hub.ui_app.state import AppService


def _default_port() -> int:
    raw = os.environ.get("MKV_HUB_PORT", "0").strip()
    try:
        port = int(raw)
    except ValueError:
        return 0
    return port if 0 <= port <= 65535 else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mkv-hub")
    parser.add_argument(
        "--web",
        action="store_true",
        help="以本地网页模式启动",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("MKV_HUB_HOST", "127.0.0.1").strip() or "127.0.0.1",
        help="本地服务监听地址",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=_default_port(),
        help="本地服务端口",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="使用模拟后端",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="网页模式下不自动打开浏览器",
    )
    parser.add_argument(
        "--check-deps",
        action="store_true",
        help="输出外部运行依赖检测结果并退出",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.check_deps:
        report = collect_dependency_report()
        print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
        return 0 if report["mkvmerge"]["available"] else 1

    host = str(args.host).strip() or "127.0.0.1"
    service = AppService(use_mock=bool(args.mock))
    dialogs = DialogHandlers()
    server = create_http_server(
        service,
        host=host,
        port=int(args.port),
        dialogs=dialogs,
    )
    port = server.server_address[1]
    browser_host = "127.0.0.1" if host in ("0.0.0.0", "::", "[::]") else host
    if ":" in browser_host and not browser_host.startswith("["):
        browser_host = f"[{browser_host}]"
    url = f"http://{browser_host}:{port}/"

    server_thread = threading.Thread(
        target=server.serve_forever,
        name="mkv-hub-http",
        daemon=True,
    )
    server_thread.start()

    try:
        if args.web:
            print(url, flush=True)
            if not args.no_open:
                webbrowser.open(url)
            while True:
                time.sleep(0.5)
        else:
            opened = launch_desktop(url, service, dialogs)
            if not opened:
                print(url, flush=True)
                if not args.no_open:
                    webbrowser.open(url)
                while True:
                    time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        service.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
