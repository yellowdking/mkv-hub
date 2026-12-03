"""CLI and desktop entry point for mkv-hub."""

from __future__ import annotations

import argparse
import threading
import time
import webbrowser
from typing import Sequence

from mkv_hub.ui_app.desktop import launch_desktop
from mkv_hub.ui_app.server import DialogHandlers, create_http_server
from mkv_hub.ui_app.state import AppService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mkv-hub")
    parser.add_argument(
        "--web",
        action="store_true",
        help="以本地网页模式启动",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    service = AppService(use_mock=bool(args.mock))
    dialogs = DialogHandlers()
    server = create_http_server(
        service,
        host="127.0.0.1",
        port=int(args.port),
        dialogs=dialogs,
    )
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"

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