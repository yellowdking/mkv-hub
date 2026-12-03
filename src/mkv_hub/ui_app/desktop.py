"""Desktop pywebview shell with native file dialogs and DOM drag-and-drop path bridging."""

from __future__ import annotations

from typing import Any

from mkv_hub.ui_app.server import DialogHandlers
from mkv_hub.ui_app.state import AppService


def extract_drop_paths(event: dict[str, Any]) -> list[str]:
    """Extract real filesystem paths from a pywebview DOM drop event."""
    if not isinstance(event, dict):
        return []
    transfer = event.get("dataTransfer")
    if not isinstance(transfer, dict):
        return []
    files = transfer.get("files")
    if not isinstance(files, list):
        return []
    paths: list[str] = []
    for item in files:
        if not isinstance(item, dict):
            continue
        full_path = item.get("pywebviewFullPath") or item.get("path")
        if isinstance(full_path, str) and full_path.strip():
            paths.append(full_path.strip())
    return paths


def launch_desktop(url: str, service: AppService, dialogs: DialogHandlers) -> bool:
    """Launch pywebview desktop window. Returns False if pywebview is unavailable."""
    try:
        import webview
        from webview.dom import DOMEventHandler
    except Exception:  # noqa: BLE001
        return False

    window_holder: list[Any] = []

    def pick_files() -> list[str]:
        if not window_holder:
            return []
        result = window_holder[0].create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=True,
        )
        return list(result) if result else []

    def pick_folder() -> list[str]:
        if not window_holder:
            return []
        result = window_holder[0].create_file_dialog(
            webview.FileDialog.FOLDER,
            allow_multiple=True,
        )
        return list(result) if result else []

    def pick_output_dir() -> str | None:
        if not window_holder:
            return None
        result = window_holder[0].create_file_dialog(
            webview.FileDialog.FOLDER,
            allow_multiple=False,
        )
        if not result:
            return None
        return str(result[0])

    dialogs.pick_files = pick_files
    dialogs.pick_folder = pick_folder
    dialogs.pick_output_dir = pick_output_dir

    def bind_dnd(window: Any) -> None:
        def on_drag_over(event: dict[str, Any]) -> None:  # noqa: ARG001
            return

        def on_drop(event: dict[str, Any]) -> None:
            paths = extract_drop_paths(event)
            if not paths:
                return
            try:
                service.import_paths(paths)
            except ValueError:
                return
            try:
                window.evaluate_js(
                    "window.__mkvHubRefresh && window.__mkvHubRefresh()"
                )
            except Exception:  # noqa: BLE001
                return

        try:
            doc = window.dom.document
            doc.events.dragenter += DOMEventHandler(on_drag_over, True, False)
            doc.events.dragover += DOMEventHandler(on_drag_over, True, False)
            doc.events.drop += DOMEventHandler(on_drop, True, False)
        except Exception:  # noqa: BLE001
            return

    window = webview.create_window(
        title="mkv-hub",
        url=url,
        width=1240,
        height=820,
        min_size=(960, 640),
    )
    window_holder.append(window)
    try:
        webview.start(bind_dnd, window)
    except Exception:  # noqa: BLE001
        return False
    return True