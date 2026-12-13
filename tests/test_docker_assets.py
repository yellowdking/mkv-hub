"""Validation tests for Docker and CI/CD workflow assets."""

from __future__ import annotations

import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read_text(rel_path: str) -> str:
    return (ROOT / rel_path).read_text(encoding="utf-8")


class DockerAssetsTest(unittest.TestCase):
    def test_dockerfile_contains_required_instructions(self) -> None:
        manifest = tomllib.loads(_read_text("dependencies.toml"))
        py_cfg = manifest["python"]
        ct_cfg = manifest["container"]

        text = _read_text("Dockerfile")
        self.assertIn(f'ARG PYTHON_IMAGE={py_cfg["base_image"]}', text)
        self.assertIn("FROM ${PYTHON_IMAGE}", text)
        for arg_name, default_val in (
            ("MKVTOOLNIX_PKG", ct_cfg["mkvtoolnix_pkg"]),
            ("LIBUDFREAD_PKG", ct_cfg["libudfread_pkg"]),
            ("TINI_PKG", ct_cfg["tini_pkg"]),
            ("GOSU_PKG", ct_cfg["gosu_pkg"]),
            ("CA_CERTIFICATES_PKG", ct_cfg["ca_certificates_pkg"]),
            ("EXTRA_APT_PACKAGES", ct_cfg["extra_apt_packages"]),
        ):
            self.assertIn(f"ARG {arg_name}={default_val!r}".replace("'", ""), text)
            self.assertIn(f"${{{arg_name}}}", text)
        self.assertIn("--no-install-recommends", text)
        self.assertIn("/var/lib/apt/lists/*", text)
        self.assertIn("pyproject.toml", text)
        self.assertIn("README.md", text)
        self.assertIn("pip install --no-cache-dir --no-deps .", text)
        self.assertIn("docker/entrypoint.sh", text)
        self.assertIn("/usr/local/bin/docker-entrypoint.sh", text)
        self.assertIn("sed -i 's/\\r$//'", text)
        self.assertIn("chmod 755", text)
        for env_pair in (
            "PYTHONUNBUFFERED=1",
            "LANG=C.UTF-8",
            "LC_ALL=C.UTF-8",
            "MKV_HUB_CONTAINER=1",
            "MKV_HUB_HOST=0.0.0.0",
            "MKV_HUB_PORT=8080",
            "MKV_HUB_CONFIG=/config/config.json",
            "MKV_HUB_MEDIA_DIR=/media",
            "MKV_HUB_INPUT_DIR=/media",
            "MKV_HUB_OUTPUT_DIR=/output",
        ):
            self.assertIn(env_pair, text)
        self.assertNotIn("MKV_HUB_INPUT_DIR=/output", text)
        self.assertNotIn("MKV_HUB_MEDIA_DIR=/output", text)
        self.assertIn('VOLUME ["/config", "/media", "/output"]', text)
        self.assertIn("EXPOSE 8080", text)
        self.assertIn("HEALTHCHECK", text)
        self.assertIn("http://127.0.0.1:8080/api/health", text)
        self.assertIn(
            'ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/docker-entrypoint.sh"]',
            text,
        )
        self.assertIn('CMD ["mkv-hub", "--web", "--no-open"]', text)

    def test_entrypoint_script_uses_lf_and_handles_puid_pgid(self) -> None:
        raw = (ROOT / "docker" / "entrypoint.sh").read_bytes()
        self.assertNotIn(b"\r", raw, "docker/entrypoint.sh must use LF line endings")
        text = raw.decode("utf-8")
        self.assertTrue(text.startswith("#!/bin/sh\n"))
        self.assertIn("mkdir -p /config /media /output", text)
        for token in (
            "python3 -m mkv_hub.mux_core.makemkv --bootstrap /config",
            "PUID",
            "PGID",
            'chown -R "${PUID}:${PGID}" /config',
            'exec gosu "${PUID}:${PGID}" "$@"',
            'exec "$@"',
        ):
            self.assertIn(token, text)

        makemkv_text = _read_text("src/mkv_hub/mux_core/makemkv.py")
        for token in (
            "nocore.mmcp.xml",
            "+sel:all,-sel:core",
            "settings.conf",
            'app_DataDir="/config/data"',
            'app_DefaultSelectionString="+sel:all,-sel:core"',
            'app_DestinationDir="/output"',
            'app_DestinationType="2"',
            'app_UpdateEnable="0"',
            ".MakeMKV",
            "MAKEMKV_KEY",
            "resolve_makemkv_key_input",
            "set_makemkv_key",
            "app_Key",
        ):
            self.assertIn(token, makemkv_text)

    def test_dockerignore_excludes_non_runtime_paths(self) -> None:
        lines = {
            line.strip()
            for line in _read_text(".dockerignore").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        expected = {
            ".git",
            ".github",
            "__pycache__",
            "*.py[cod]",
            "*.egg-info",
            "build",
            "dist",
            ".venv",
            "venv",
            "tests",
            "packaging",
        }
        self.assertTrue(expected.issubset(lines), f"Missing patterns: {expected - lines}")

    def test_docker_compose_configuration(self) -> None:
        text = _read_text("docker-compose.yml")
        self.assertNotIn("\t", text)
        self.assertIn("image: bbplin/mkv-hub:latest", text)
        self.assertIn("ghcr.io/yellowdking/mkv-hub:latest", text)
        self.assertIn("8080:8080", text)
        self.assertIn("./config:/config", text)
        self.assertIn("./media:/media", text)
        self.assertIn("./output:/output", text)
        self.assertIn("TZ=Asia/Shanghai", text)
        self.assertIn("PUID", text)
        self.assertIn("PGID", text)
        self.assertIn("APP_PASSWORD", text)
        self.assertIn("MAKEMKV_KEY", text)
        self.assertIn("restart: unless-stopped", text)

    def test_ci_workflow_has_test_and_docker_smoke_jobs(self) -> None:
        text = _read_text(".github/workflows/ci.yml")
        self.assertNotIn("\t", text)
        self.assertIn("test-and-build:", text)
        self.assertIn('"3.12"', text)
        self.assertIn('"3.13"', text)
        self.assertIn("docker-smoke:", text)
        self.assertIn("needs: test-and-build", text)
        self.assertIn("runs-on: ubuntu-latest", text)
        self.assertIn("docker build -t mkv-hub:ci .", text)
        self.assertIn("127.0.0.1:18080:8080", text)
        for token in (
            "$SMOKE_DIR/config:/config",
            "$SMOKE_DIR/media:/media",
            "$SMOKE_DIR/output:/output",
            "/api/health",
            "/api/auth/status",
            "/api/auth/setup",
            "/api/auth/login",
            "clear_password",
            "CookieJar",
            "401",
            "/api/state",
            "fixed_dirs",
            "priority_keys",
            "default_priority_key",
            "/api/makemkv/key",
            "unlock",
            "invalid-pass",
            "invalid-key",
            "T-SmokeKey1234567890123456",
            "M-SmokeCustomKey1234567890",
            "makemkv_key_configured",
            "makemkv_key_kind",
            "makemkv_key_source",
            "makemkv_key_masked",
            "双语优先",
            "原样保留",
            "keep_original_subs",
            "attach_fonts",
            "西班牙语",
            "index.bdmv",
            "input_dir",
            "output_dir",
            "/config/nocore.mmcp.xml",
            "/config/settings.conf",
            "mkvmerge_available",
            "就绪",
            "language_tag",
            "/api/fs/list",
            "/api/media/scan",
            "/media/Show",
            "Demo.01.chs.eng.ass",
            "/output/Demo.01.mkv",
            "Test.Movie.2026.1080p.Blu-ray.AVC-Group",
            "Test.ISO.2026.1080p.Blu-ray",
            "genisoimage",
            "is_libudfread_available",
            "BACKUP",
            "00001.mpls",
            "00000.mpls",
            "source_type",
            "bdmv",
            "/api/import",
            "/api/queue/start",
            "gb18030",
            "::error title=Docker smoke failure::",
        ):
            self.assertIn(token, text)
        self.assertIn('"--check-deps"', text)
        self.assertRegex(text, r"actions/checkout@v\d+")
        self.assertRegex(text, r"actions/setup-python@v\d+")
        self.assertNotIn("active_preset_id", text)

    def test_docker_publish_workflow_configuration(self) -> None:
        text = _read_text(".github/workflows/docker-publish.yml")
        self.assertNotIn("\t", text)
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("python_image:", text)
        self.assertIn("mkvtoolnix_pkg:", text)
        self.assertIn("libudfread_pkg:", text)
        self.assertIn("extra_apt_packages:", text)
        self.assertIn("build-args:", text)
        self.assertIn("paths-ignore:", text)
        self.assertIn('"**/*.md"', text)
        self.assertIn('"v*"', text)
        self.assertIn("contents: read", text)
        self.assertIn("packages: write", text)
        for action_name in (
            "actions/checkout",
            "docker/setup-qemu-action",
            "docker/setup-buildx-action",
            "docker/login-action",
            "docker/build-push-action",
        ):
            self.assertRegex(text, rf"{re.escape(action_name)}@v\d+")
        self.assertIn(
            "secrets.DOCKERHUB_USERNAME || vars.DOCKERHUB_USERNAME || "
            "secrets.DOCKER_HUB_USERNAME || vars.DOCKER_HUB_USERNAME || "
            "secrets.DOCKER_USERNAME || vars.DOCKER_USERNAME",
            text,
        )
        self.assertIn(
            "secrets.DOCKERHUB_TOKEN || secrets.DOCKER_HUB_TOKEN || "
            "secrets.DOCKER_TOKEN || secrets.DOCKER_PASSWORD",
            text,
        )
        self.assertIn("::error::", text)
        self.assertIn("ghcr.io/yellowdking/mkv-hub", text)
        self.assertIn("linux/amd64,linux/arm64", text)
        self.assertIn("cache-from: type=gha", text)
        self.assertIn("cache-to: type=gha,mode=max", text)
        for tag_suffix in (":latest", ":v${SEMVER}", ":${SEMVER}", ":${MAJOR_MINOR}"):
            self.assertIn(tag_suffix, text)

        pyproject = tomllib.loads(_read_text("pyproject.toml"))
        semver = pyproject["project"]["version"]
        self.assertIn("pyproject.toml", text)
        self.assertIn("refs/tags/v*", text)
        self.assertRegex(semver, r"^\d+\.\d+\.\d+")
        extracted = re.search(
            r'^version\s*=\s*"([^"]+)"',
            _read_text("pyproject.toml"),
            re.M,
        )
        self.assertIsNotNone(extracted)
        self.assertEqual(extracted.group(1), semver)

    def test_readme_documents_docker_usage(self) -> None:
        text = _read_text("README.md")
        for token in (
            "docker run",
            "docker compose",
            "8080",
            "/config",
            "/media",
            "/output",
            "APP_PASSWORD",
            "MAKEMKV_KEY",
            "双语优先",
            "保留原字幕",
            "挂载字体",
            "BDInfo",
            "MakeMKV",
        ):
            self.assertIn(token, text)
        for forbidden in ("简日", "简英", "繁日", "繁英", "过滤兼容音轨"):
            self.assertNotIn(forbidden, text)

    def test_dependabot_configuration(self) -> None:
        text = _read_text(".github/dependabot.yml")
        self.assertNotIn("\t", text)
        for eco in ("github-actions", "docker", "pip"):
            self.assertIn(f'package-ecosystem: "{eco}"', text)
        self.assertIn('interval: "monthly"', text)


if __name__ == "__main__":
    unittest.main()
