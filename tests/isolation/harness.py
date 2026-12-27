"""Harness for drag-and-drop subsystem extraction tests.

Copies only explicitly declared source files from ``src/bedrock_server_manager``
into a temporary directory under an unrelated top-level package name
(``vendored_app``) and executes verification code in a fresh Python subprocess
that actively blocks any import of ``bedrock_server_manager``.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src" / "bedrock_server_manager"


def vendor_files(
    tmp_path: Path,
    *,
    files: Sequence[str] = (),
    directories: Sequence[str] = (),
    package_name: str = "vendored_app",
) -> Path:
    """Copy selected source files and/or full package directories verbatim."""
    pkg_root = tmp_path / package_name
    pkg_root.mkdir(parents=True, exist_ok=True)
    (pkg_root / "__init__.py").write_text("", encoding="utf-8")

    for rel_dir in directories:
        src_dir = SRC_ROOT / rel_dir
        if not src_dir.is_dir():
            raise FileNotFoundError(f"Subsystem directory not found: {src_dir}")
        dst_dir = pkg_root / rel_dir
        shutil.copytree(
            src_dir,
            dst_dir,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            dirs_exist_ok=True,
        )

    for rel in files:
        src = SRC_ROOT / rel
        if not src.is_file():
            raise FileNotFoundError(f"Subsystem source file not found: {src}")
        dst = pkg_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        # Ensure every intermediate directory is a valid Python package unless
        # an explicit __init__.py was also listed in ``files``.
        cursor = dst.parent
        while cursor != pkg_root:
            init_file = cursor / "__init__.py"
            if not init_file.exists():
                init_file.write_text("", encoding="utf-8")
            cursor = cursor.parent
        shutil.copy2(src, dst)

    return pkg_root


def run_vendored(
    tmp_path: Path,
    *,
    files: Sequence[str] = (),
    directories: Sequence[str] = (),
    script: str,
    package_name: str = "vendored_app",
    timeout: float = 30.0,
) -> subprocess.CompletedProcess[str]:
    """Vendor ``files``/``directories`` into an isolated package and execute ``script`` in a subprocess.

    Raises ``AssertionError`` with captured stdout/stderr if the subprocess exits
    non-zero or attempts to import ``bedrock_server_manager``.
    """
    vendor_files(
        tmp_path, files=files, directories=directories, package_name=package_name
    )

    repo_src = str((REPO_ROOT / "src").resolve())
    bootstrap = textwrap.dedent(f"""
        import importlib.abc
        import sys
        from pathlib import Path

        class _BlockBSM(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path, target=None):
                if fullname == "bedrock_server_manager" or fullname.startswith(
                    "bedrock_server_manager."
                ):
                    raise ImportError(
                        f"Forbidden import of host package: {{fullname}}"
                    )
                return None

        # Strip repo src and cwd entries, install import blocker, prepend vendored root.
        sys.path = [
            entry
            for entry in sys.path
            if entry not in ("", {repo_src!r})
        ]
        sys.path.insert(0, {str(tmp_path.resolve())!r})
        sys.meta_path.insert(0, _BlockBSM())
        TMP_DIR = Path({str(tmp_path.resolve())!r})
        """)

    full_script = bootstrap + "\n" + textwrap.dedent(script)
    result = subprocess.run(
        [sys.executable, "-c", full_script],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"Vendored subsystem script failed (exit {result.returncode}).\n"
            f"--- STDOUT ---\n{result.stdout}\n"
            f"--- STDERR ---\n{result.stderr}"
        )
    return result
