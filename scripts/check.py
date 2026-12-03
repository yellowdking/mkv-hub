"""Local quality check runner for mkv-hub."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent.parent


def _run(cmd: list[str], *, env: dict[str, str] | None = None) -> None:
    print(f"> {' '.join(cmd)}", flush=True)
    result = subprocess.run(cmd, cwd=ROOT, env=env)
    if result.returncode != 0:
        raise SystemExit(result.returncode)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run local checks for mkv-hub.")
    parser.add_argument(
        "--build",
        action="store_true",
        help="Also run PyInstaller packaging check using packaging/mkv-hub.spec.",
    )
    args = parser.parse_args(argv)

    env = os.environ.copy()
    src_path = str(ROOT / "src")
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{src_path}{os.pathsep}{existing_pythonpath}"
        if existing_pythonpath
        else src_path
    )

    _run([sys.executable, "-m", "compileall", "-q", "src", "tests"], env=env)
    _run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        env=env,
    )

    if args.build:
        _run(
            [
                sys.executable,
                "-m",
                "PyInstaller",
                "--clean",
                "--noconfirm",
                "packaging/mkv-hub.spec",
            ],
            env=env,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())