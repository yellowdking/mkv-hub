"""Automated compliance checks for minimalist UI copy rules."""

from __future__ import annotations

import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

UI_STATIC_DIR = (
    Path(__file__).resolve().parents[2] / "src" / "mkv_hub" / "ui_app" / "static"
)

FORBIDDEN_UI_TERMS: tuple[str, ...] = (
    "BCP-47",
    "ISO-639",
    "UTF-8",
    "GB18030",
    "Shift_JIS",
    "SFNT",
    "pywebview",
    "WebView",
    "REST",
    "HTTP",
    "JSON",
    "DOM",
    "原子替换",
    "转码",
    "协议",
    "算法",
    "引擎",
    "基于",
    "永久码",
    "自动采用",
    "高准确率",
    "硬件级",
    "推荐",
    "说明：",
    "提示：",
    "过滤兼容音轨",
    "简英",
    "简日",
    "繁英",
    "繁日",
)

REQUIRED_CORE_LABELS: tuple[str, ...] = (
    "mkv-hub",
    "工作台",
    "队列",
    "设置",
    "片源",
    "刷新片源",
    "选择目录",
    "添加字幕",
    "清空",
    "预览",
    "开始",
    "重置",
    "保存",
    "覆盖已有文件？",
    "登录",
    "退出",
    "访问密码",
    "BDInfo",
    "MakeMKV 密钥",
    "保存应用",
    "更新免费码",
    "启用内置码",
    "输入口令",
)


class _VisibleTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip = True
        for key, val in attrs:
            if key in ("placeholder", "title", "aria-label") and val:
                self.parts.append(val)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = False

    def handle_data(self, data: str) -> None:
        if not self._skip:
            stripped = data.strip()
            if stripped:
                self.parts.append(stripped)


def _extract_js_string_literals(js_text: str) -> list[str]:
    literals = re.findall(
        r'"([^"\\]*(?:\\.[^"\\]*)*)"|\'([^\'\\]*(?:\\.[^\'\\]*)*)\'|`([^`\\]*(?:\\.[^`\\]*)*)`',
        js_text,
    )
    out: list[str] = []
    for groups in literals:
        val = next((g for g in groups if g), "")
        if not val:
            continue
        # Skip API routes, CSS/HTML fragments, browser event names, and property/id keys.
        if val == "DOMContentLoaded" or val.startswith(
            ("/api/", "<", "<tr>", "btn-", "tab-", "chk-", "set-", "sum-")
        ):
            continue
        out.append(val)
    return out


class MinimalistCopyComplianceTest(unittest.TestCase):
    def test_no_forbidden_technical_or_promotional_copy(self) -> None:
        html_text = (UI_STATIC_DIR / "index.html").read_text(encoding="utf-8")
        js_text = (UI_STATIC_DIR / "app.js").read_text(encoding="utf-8")

        extractor = _VisibleTextExtractor()
        extractor.feed(html_text)
        visible_html = "\n".join(extractor.parts)
        js_strings = "\n".join(_extract_js_string_literals(js_text))
        combined = f"{visible_html}\n{js_strings}"

        for term in FORBIDDEN_UI_TERMS:
            self.assertNotIn(
                term,
                combined,
                f"Forbidden term found in UI visible copy: {term}",
            )

        # Presets UI was removed in v0.4.0; fixed dirs & default-priority UI removed in v0.5.2.
        self.assertNotIn("预设", visible_html)
        for hidden_label in ("检索目录", "输出目录", "默认轨"):
            self.assertNotIn(hidden_label, visible_html)

        # Disallow version advertising like v0.1.0 or v103.0 in visible UI copy.
        version_hits = re.findall(r"\bv\d+\.\d+(?:\.\d+)?\b", combined, re.IGNORECASE)
        self.assertEqual(
            version_hits,
            [],
            f"Version strings should not appear in UI copy: {version_hits}",
        )

    def test_required_minimalist_labels_present(self) -> None:
        html_text = (UI_STATIC_DIR / "index.html").read_text(encoding="utf-8")
        css_text = (UI_STATIC_DIR / "styles.css").read_text(encoding="utf-8")
        js_text = (UI_STATIC_DIR / "app.js").read_text(encoding="utf-8")
        for label in REQUIRED_CORE_LABELS:
            self.assertIn(label, html_text, f"Missing required label: {label}")
        self.assertNotIn("chk-drop-compat", html_text)
        self.assertNotIn("set-drop-compat", html_text)
        for removed_id in (
            "set-input-dir",
            "set-output-dir",
            "select-priority",
            "set-priority",
            "set-mkvmerge-path",
            "btn-detect-tools",
            "ep-output-dir-hint",
        ):
            self.assertNotIn(removed_id, html_text)
        self.assertIn('id="splitter-main"', html_text)
        self.assertIn('id="splitter-left"', html_text)
        self.assertIn('id="btn-collapse-sidebar"', html_text)
        self.assertIn('id="btn-expand-sidebar"', html_text)
        self.assertEqual(html_text.count('class="section-resizer"'), 3)
        self.assertIn("flex-shrink: 0;", css_text)
        self.assertIn("table-layout: fixed;", css_text)
        self.assertIn(".btn.small.order-btn", css_text)
        self.assertIn("width: 96px;", css_text)
        self.assertIn("viewport-fit=cover", html_text)
        self.assertIn("@media (max-width: 768px)", css_text)
        self.assertIn("100dvh", css_text)
        self.assertIn("function stripMkvExt", js_text)
        self.assertRegex(
            js_text,
            r'\$\("input-ep-output-name"\)\.value\s*=\s*stripMkvExt\(\s*ov\.output_name\s*\?\?\s*plan\.output_filename\s*\)',
        )


if __name__ == "__main__":
    unittest.main()
