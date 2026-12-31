"""Unit and repository tests for scripts/check_architecture.py."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[3] / "scripts" / "check_architecture.py"
_SPEC = importlib.util.spec_from_file_location("check_architecture", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
arch = importlib.util.module_from_spec(_SPEC)
sys.modules["check_architecture"] = arch
_SPEC.loader.exec_module(arch)


def test_repository_architecture_boundaries_pass() -> None:
    checked_files, violations = arch.check_architecture()
    assert checked_files > 0
    assert violations == [], "\n".join(v.format() for v in violations)


def test_leaf_rule_rejects_upward_runtime_and_type_checking_imports() -> None:
    source = """
from typing import TYPE_CHECKING
from ..context import AppContext
if TYPE_CHECKING:
    from ..web.main import create_app
"""
    rule = arch.BoundaryRule(
        module="bedrock_server_manager.foundation.concurrency",
        layer="leaf",
        allowed_prefixes=(),
    )
    refs = arch.extract_internal_imports(
        source,
        source_file=arch.PACKAGE_ROOT / "utils" / "threads.py",
        source_module="bedrock_server_manager.foundation.concurrency",
        is_package_init=False,
    )
    violations = arch.check_refs_against_rule(refs, rule)
    targets = {v.ref.target_module for v in violations}
    assert targets == {
        "bedrock_server_manager.context",
        "bedrock_server_manager.web.main",
    }


def test_type_checking_allowlist_permits_lazy_init_typing_only() -> None:
    source = """
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .server import validate_server
"""
    rule = arch.BoundaryRule(
        module="bedrock_server_manager.utils",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=("bedrock_server_manager.utils.server",),
    )
    refs = arch.extract_internal_imports(
        source,
        source_file=arch.PACKAGE_ROOT / "utils" / "__init__.py",
        source_module="bedrock_server_manager.utils",
        is_package_init=True,
    )
    assert arch.check_refs_against_rule(refs, rule) == []


def test_forbid_prefixes_blocks_host_layers() -> None:
    source = """
from ..error import UserInputError
from ..context import AppContext
"""
    rule = arch.BoundaryRule(
        module="bedrock_server_manager.marketplace.catalog",
        layer="engine",
        forbid_prefixes=arch.HOST_LAYERS,
    )
    refs = arch.extract_internal_imports(
        source,
        source_file=arch.PACKAGE_ROOT / "marketplace" / "catalog.py",
        source_module="bedrock_server_manager.marketplace.catalog",
        is_package_init=False,
    )
    violations = arch.check_refs_against_rule(refs, rule)
    assert len(violations) == 1
    assert violations[0].ref.target_module == "bedrock_server_manager.context"


def test_forbid_prefixes_catches_from_package_import_submodule_alias() -> None:
    source = """
from bedrock_server_manager import api
from .. import web
"""
    rule = arch.BoundaryRule(
        module="bedrock_server_manager.marketplace.catalog",
        layer="engine",
        forbid_prefixes=arch.HOST_LAYERS,
    )
    refs = arch.extract_internal_imports(
        source,
        source_file=arch.PACKAGE_ROOT / "marketplace" / "catalog.py",
        source_module="bedrock_server_manager.marketplace.catalog",
        is_package_init=False,
    )
    violations = arch.check_refs_against_rule(refs, rule)
    targets = {v.ref.target_module for v in violations}
    assert targets == {
        "bedrock_server_manager.api",
        "bedrock_server_manager.web",
    }


def test_literal_dynamic_imports_respect_architecture_boundaries() -> None:
    source = """
import importlib as il
from importlib import import_module as load
il.import_module("bedrock_server_manager.web.main")
load("..api", __package__)
__import__("bedrock_server_manager.context")
load(dynamic_name)
"""
    rule = arch.BoundaryRule(
        module="bedrock_server_manager.marketplace.catalog",
        layer="engine",
        forbid_prefixes=arch.HOST_LAYERS,
    )
    refs = arch.extract_internal_imports(
        source,
        source_file=arch.PACKAGE_ROOT / "marketplace" / "catalog.py",
        source_module="bedrock_server_manager.marketplace.catalog",
        is_package_init=False,
    )
    assert {v.ref.target_module for v in arch.check_refs_against_rule(refs, rule)} == {
        "bedrock_server_manager.web.main",
        "bedrock_server_manager.api",
        "bedrock_server_manager.context",
    }
