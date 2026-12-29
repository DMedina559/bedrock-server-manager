"""Enforce modular subsystem dependency boundaries across bedrock_server_manager."""

from __future__ import annotations

import argparse
import ast
import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "bedrock_server_manager"
PACKAGE_ROOT = ROOT / "src" / PACKAGE_NAME

# Pure leaf modules with zero or leaf-only internal dependencies.
PURE_LEAF_ALLOWLIST: tuple[str, ...] = (
    f"{PACKAGE_NAME}.foundation",
    f"{PACKAGE_NAME}.error",
    f"{PACKAGE_NAME}.permissions",
    f"{PACKAGE_NAME}.filesystem.operations",
    f"{PACKAGE_NAME}.credentials.storage",
    f"{PACKAGE_NAME}.credentials.generators",
)

# Application composition / host layers that subsystem cores must never import.
HOST_LAYERS: tuple[str, ...] = (
    f"{PACKAGE_NAME}.context",
    f"{PACKAGE_NAME}.api",
    f"{PACKAGE_NAME}.web",
    f"{PACKAGE_NAME}.cli",
    f"{PACKAGE_NAME}.services",
)


@dataclass(frozen=True)
class BoundaryRule:
    """Declarative import boundary for a module or subpackage."""

    module: str
    layer: str
    allowed_prefixes: tuple[str, ...] = ()
    allow_type_checking_prefixes: tuple[str, ...] = ()
    forbid_prefixes: tuple[str, ...] = ()
    check_submodules: bool = False


@dataclass(frozen=True)
class ImportRef:
    """Resolved internal import statement inside a source file."""

    source_file: Path
    source_module: str
    target_module: str
    lineno: int
    in_type_checking: bool


@dataclass(frozen=True)
class Violation:
    """Architecture boundary violation."""

    rule: BoundaryRule
    ref: ImportRef
    reason: str

    def format(self) -> str:
        rel = self.ref.source_file.relative_to(ROOT)
        kind = " (TYPE_CHECKING)" if self.ref.in_type_checking else ""
        return (
            f"{rel}:{self.ref.lineno}: [{self.rule.layer}] {self.ref.source_module} "
            f"imports {self.ref.target_module}{kind} — {self.reason}"
        )


# Declarative subsystem boundary rules.
# Ratcheted upward as each subsystem phase is decoupled.
RULES: tuple[BoundaryRule, ...] = (
    # --- Pure zero-dependency leaf primitives ---
    BoundaryRule(
        module=f"{PACKAGE_NAME}.foundation",
        layer="leaf",
        allowed_prefixes=(),
        check_submodules=True,
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.error",
        layer="leaf",
        allowed_prefixes=(f"{PACKAGE_NAME}.foundation.errors",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.permissions",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.credentials.generators",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.services.lifecycle",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.logs.reader",
        layer="leaf",
        allowed_prefixes=(),
    ),
    # utils/__init__.py must remain lazy (PEP 562 __getattr__) so importing
    # utils.threads never eagerly loads domain helpers at runtime.
    BoundaryRule(
        module=f"{PACKAGE_NAME}.utils",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(
            f"{PACKAGE_NAME}.utils.general",
            f"{PACKAGE_NAME}.utils.server",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.state",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(
            f"{PACKAGE_NAME}.state",
            f"{PACKAGE_NAME}.foundation.revision",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.scheduler",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(f"{PACKAGE_NAME}.scheduler",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.marketplace",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(f"{PACKAGE_NAME}.marketplace",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.credentials",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(f"{PACKAGE_NAME}.credentials",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.services",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(f"{PACKAGE_NAME}.services",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.web",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(f"{PACKAGE_NAME}.web",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.bedrock",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(f"{PACKAGE_NAME}.bedrock",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.models",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(f"{PACKAGE_NAME}.models",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.filesystem",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(f"{PACKAGE_NAME}.filesystem",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.processes",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(f"{PACKAGE_NAME}.processes",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.events",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(f"{PACKAGE_NAME}.events",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.logs",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(f"{PACKAGE_NAME}.logs",),
    ),
    # --- Composed leaf primitives ---
    BoundaryRule(
        module=f"{PACKAGE_NAME}.filesystem.operations",
        layer="leaf",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.error",
            f"{PACKAGE_NAME}.foundation",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.processes.spec",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.processes.manager",
        layer="foundation",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.processes.process",
            f"{PACKAGE_NAME}.processes.spec",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.processes.process",
        layer="foundation",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.error",
            f"{PACKAGE_NAME}.foundation",
            f"{PACKAGE_NAME}.processes.spec",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.credentials.storage",
        layer="leaf",
        allowed_prefixes=(f"{PACKAGE_NAME}.error",),
    ),
    # --- Foundation: events & operations ---
    BoundaryRule(
        module=f"{PACKAGE_NAME}.events",
        layer="foundation",
        allowed_prefixes=(f"{PACKAGE_NAME}.error",),
        check_submodules=True,
    ),
    # --- Foundation: state & persistence ---
    BoundaryRule(
        module=f"{PACKAGE_NAME}.state.primitives",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.db.protocols",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.db.database",
        layer="foundation",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.error",
            f"{PACKAGE_NAME}.db.protocols",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.db",
        layer="foundation",
        forbid_prefixes=(
            *HOST_LAYERS,
            f"{PACKAGE_NAME}.diagnostics",
            f"{PACKAGE_NAME}.scheduler",
            f"{PACKAGE_NAME}.plugins",
            f"{PACKAGE_NAME}.backups",
            f"{PACKAGE_NAME}.marketplace",
        ),
        check_submodules=True,
    ),
    # --- Engines: diagnostics, scheduler, marketplace, background tasks ---
    BoundaryRule(
        module=f"{PACKAGE_NAME}.diagnostics",
        layer="engine",
        forbid_prefixes=(
            f"{PACKAGE_NAME}.api",
            f"{PACKAGE_NAME}.web",
            f"{PACKAGE_NAME}.cli",
        ),
        check_submodules=True,
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.diagnostics.protocols",
        layer="engine",
        allowed_prefixes=(f"{PACKAGE_NAME}.diagnostics.models",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.diagnostics.service",
        layer="engine",
        forbid_prefixes=(
            *HOST_LAYERS,
            f"{PACKAGE_NAME}.db",
            f"{PACKAGE_NAME}.plugins",
            f"{PACKAGE_NAME}.backups",
            f"{PACKAGE_NAME}.marketplace",
            f"{PACKAGE_NAME}.scheduler",
            f"{PACKAGE_NAME}.diagnostics.history",
            f"{PACKAGE_NAME}.logging",
            f"{PACKAGE_NAME}.failures",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.scheduler.protocols",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.scheduler.engine",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.foundation.timezones",
            f"{PACKAGE_NAME}.backups.kernel.protocols",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.scheduler.tasks",
        layer="engine",
        forbid_prefixes=(
            f"{PACKAGE_NAME}.api",
            f"{PACKAGE_NAME}.plugins",
            f"{PACKAGE_NAME}.web",
            f"{PACKAGE_NAME}.services",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.scheduler.runner",
        layer="engine",
        forbid_prefixes=(
            *HOST_LAYERS,
            f"{PACKAGE_NAME}.db",
            f"{PACKAGE_NAME}.plugins",
            f"{PACKAGE_NAME}.backups",
            f"{PACKAGE_NAME}.marketplace",
            f"{PACKAGE_NAME}.diagnostics",
            f"{PACKAGE_NAME}.logging",
            f"{PACKAGE_NAME}.failures",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.marketplace.protocols",
        layer="leaf",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(f"{PACKAGE_NAME}.db.models",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.marketplace",
        layer="engine",
        forbid_prefixes=(
            f"{PACKAGE_NAME}.context",
            f"{PACKAGE_NAME}.api",
            f"{PACKAGE_NAME}.web",
            f"{PACKAGE_NAME}.cli",
            f"{PACKAGE_NAME}.services",
            f"{PACKAGE_NAME}.backups",
            f"{PACKAGE_NAME}.scheduler",
            f"{PACKAGE_NAME}.diagnostics",
        ),
        check_submodules=True,
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.marketplace.service",
        layer="engine",
        forbid_prefixes=(
            *HOST_LAYERS,
            f"{PACKAGE_NAME}.plugins",
            f"{PACKAGE_NAME}.backups",
            f"{PACKAGE_NAME}.scheduler",
            f"{PACKAGE_NAME}.diagnostics",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.marketplace.catalog",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.error",
            f"{PACKAGE_NAME}.marketplace.models",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.marketplace.models",
        layer="engine",
        allowed_prefixes=(f"{PACKAGE_NAME}.marketplace.security",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.marketplace.security",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.error",
            f"{PACKAGE_NAME}.foundation.concurrency",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.marketplace.http",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.error",
            f"{PACKAGE_NAME}.filesystem",
            f"{PACKAGE_NAME}.marketplace.security",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.marketplace.credentials",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.error",
            f"{PACKAGE_NAME}.credentials.storage",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.marketplace.providers.base",
        layer="engine",
        allowed_prefixes=(f"{PACKAGE_NAME}.marketplace.models",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.marketplace.providers.http_catalog",
        layer="engine",
        forbid_prefixes=(
            *HOST_LAYERS,
            f"{PACKAGE_NAME}.db",
            f"{PACKAGE_NAME}.plugins",
            f"{PACKAGE_NAME}.backups",
            f"{PACKAGE_NAME}.scheduler",
            f"{PACKAGE_NAME}.diagnostics",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.services.tasks.protocols",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.services.tasks.task_service",
        layer="engine",
        forbid_prefixes=(
            f"{PACKAGE_NAME}.context",
            f"{PACKAGE_NAME}.api",
            f"{PACKAGE_NAME}.web",
            f"{PACKAGE_NAME}.cli",
            f"{PACKAGE_NAME}.db",
            f"{PACKAGE_NAME}.plugins",
            f"{PACKAGE_NAME}.backups",
            f"{PACKAGE_NAME}.marketplace",
            f"{PACKAGE_NAME}.scheduler",
            f"{PACKAGE_NAME}.diagnostics.service",
            f"{PACKAGE_NAME}.logging",
            f"{PACKAGE_NAME}.failures",
        ),
    ),
    # --- Plugin runtime core ---
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins",
        layer="leaf-package-init",
        allowed_prefixes=(),
        allow_type_checking_prefixes=(
            f"{PACKAGE_NAME}.credentials.generators",
            f"{PACKAGE_NAME}.events",
            f"{PACKAGE_NAME}.plugins",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.host.protocols",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.host.discovery",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.sdk.generic",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.host.generic_host",
        layer="engine",
        allowed_prefixes=(f"{PACKAGE_NAME}.plugins.sdk.generic",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.sdk.decorators",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.host.lifespan",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.sdk.settings",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.sdk.subscription",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.sdk.task_loop",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.sdk.scopes",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.permissions",
            f"{PACKAGE_NAME}.plugins",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.sdk.app_event",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.events",
            f"{PACKAGE_NAME}.plugins",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.sdk.event_api",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.events",
            f"{PACKAGE_NAME}.plugins",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.sdk.operation_api",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.events",
            f"{PACKAGE_NAME}.plugins",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.host.runtime",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.state",
            f"{PACKAGE_NAME}.plugins",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.sdk",
        layer="engine",
        forbid_prefixes=(
            *HOST_LAYERS,
            f"{PACKAGE_NAME}.db",
            f"{PACKAGE_NAME}.backups",
            f"{PACKAGE_NAME}.scheduler",
            f"{PACKAGE_NAME}.marketplace",
            f"{PACKAGE_NAME}.diagnostics",
        ),
        check_submodules=True,
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.plugins.sdk.plugin_base",
        layer="engine",
        forbid_prefixes=(
            *HOST_LAYERS,
            f"{PACKAGE_NAME}.db",
            f"{PACKAGE_NAME}.backups",
            f"{PACKAGE_NAME}.scheduler",
            f"{PACKAGE_NAME}.marketplace",
            f"{PACKAGE_NAME}.diagnostics",
        ),
    ),
    # --- Backups archive/spool kernel ---
    BoundaryRule(
        module=f"{PACKAGE_NAME}.backups.kernel.protocols",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.backups.kernel.contents",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.backups.kernel.models",
        layer="leaf",
        allowed_prefixes=(f"{PACKAGE_NAME}.backups.kernel.contents",),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.backups.kernel",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.error",
            f"{PACKAGE_NAME}.foundation",
            f"{PACKAGE_NAME}.credentials",
            f"{PACKAGE_NAME}.backups.kernel",
        ),
        check_submodules=True,
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.backups",
        layer="engine",
        forbid_prefixes=(
            f"{PACKAGE_NAME}.api",
            f"{PACKAGE_NAME}.web",
            f"{PACKAGE_NAME}.cli",
            f"{PACKAGE_NAME}.scheduler",
        ),
        check_submodules=True,
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.backups.server.reports",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.foundation",
            f"{PACKAGE_NAME}.backups",
        ),
    ),
    # --- Credentials ---
    BoundaryRule(
        module=f"{PACKAGE_NAME}.credentials.protocols",
        layer="leaf",
        allowed_prefixes=(),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.credentials",
        layer="foundation",
        forbid_prefixes=(
            f"{PACKAGE_NAME}.plugins",
            f"{PACKAGE_NAME}.api",
            f"{PACKAGE_NAME}.web",
            f"{PACKAGE_NAME}.cli",
            f"{PACKAGE_NAME}.backups",
            f"{PACKAGE_NAME}.scheduler",
            f"{PACKAGE_NAME}.marketplace",
            f"{PACKAGE_NAME}.diagnostics",
        ),
        check_submodules=True,
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.credentials.backup",
        layer="foundation",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.error",
            f"{PACKAGE_NAME}.credentials",
        ),
    ),
    # --- WebSocket transport & web runtime primitives ---
    BoundaryRule(
        module=f"{PACKAGE_NAME}.web.realtime",
        layer="engine",
        forbid_prefixes=(
            f"{PACKAGE_NAME}.context",
            f"{PACKAGE_NAME}.api",
            f"{PACKAGE_NAME}.cli",
            f"{PACKAGE_NAME}.db",
            f"{PACKAGE_NAME}.plugins",
            f"{PACKAGE_NAME}.backups",
            f"{PACKAGE_NAME}.scheduler",
            f"{PACKAGE_NAME}.marketplace",
        ),
        check_submodules=True,
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.web.realtime.websocket_manager",
        layer="engine",
        forbid_prefixes=(
            f"{PACKAGE_NAME}.context",
            f"{PACKAGE_NAME}.api",
            f"{PACKAGE_NAME}.cli",
            f"{PACKAGE_NAME}.db",
            f"{PACKAGE_NAME}.services",
            f"{PACKAGE_NAME}.plugins",
            f"{PACKAGE_NAME}.backups",
            f"{PACKAGE_NAME}.scheduler",
            f"{PACKAGE_NAME}.marketplace",
            f"{PACKAGE_NAME}.models",
            f"{PACKAGE_NAME}.logging",
            f"{PACKAGE_NAME}.failures",
        ),
    ),
    BoundaryRule(
        module=f"{PACKAGE_NAME}.web.hosting.runtime",
        layer="engine",
        allowed_prefixes=(
            f"{PACKAGE_NAME}.error",
            f"{PACKAGE_NAME}.services.lifecycle",
            f"{PACKAGE_NAME}.web",
        ),
    ),
)


def _matches_prefix(target: str, prefix: str) -> bool:
    return target == prefix or target.startswith(prefix + ".")


def _is_type_checking_guard(test: ast.expr) -> bool:
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return False


def module_name_for_path(path: Path) -> str:
    """Convert a Python file path under src/bedrock_server_manager to its dotted name."""
    rel = path.relative_to(PACKAGE_ROOT)
    parts = list(rel.parts)
    if parts[-1] == "__init__.py":
        parts = parts[:-1]
    else:
        parts[-1] = rel.stem
    return ".".join([PACKAGE_NAME, *parts])


def path_for_module(module: str) -> Path | None:
    """Resolve a dotted module name to its source file."""
    if module == PACKAGE_NAME:
        candidate = PACKAGE_ROOT / "__init__.py"
        return candidate if candidate.is_file() else None
    if not module.startswith(PACKAGE_NAME + "."):
        return None
    rel_parts = module.split(".")[1:]
    file_candidate = PACKAGE_ROOT.joinpath(*rel_parts).with_suffix(".py")
    if file_candidate.is_file():
        return file_candidate
    pkg_candidate = PACKAGE_ROOT.joinpath(*rel_parts, "__init__.py")
    if pkg_candidate.is_file():
        return pkg_candidate
    return None


def _is_existing_module_or_dir(module: str) -> bool:
    if path_for_module(module) is not None:
        return True
    if module.startswith(PACKAGE_NAME + "."):
        rel_parts = module.split(".")[1:]
        return PACKAGE_ROOT.joinpath(*rel_parts).is_dir()
    return False


def _resolve_relative(
    source_module: str, is_package_init: bool, level: int, mod: str | None
) -> str | None:
    parts = source_module.split(".")
    pkg_parts = parts if is_package_init else parts[:-1]
    ascend = level - 1
    if ascend > len(pkg_parts):
        return None
    base = pkg_parts[: len(pkg_parts) - ascend] if ascend > 0 else pkg_parts
    if mod:
        return ".".join([*base, *mod.split(".")])
    return ".".join(base) if base else None


def extract_internal_imports(
    source: str,
    *,
    source_file: Path,
    source_module: str,
    is_package_init: bool,
) -> list[ImportRef]:
    """Return internal imports, including literal dynamic import calls.

    Computed module names remain the responsibility of extraction tests.
    """
    tree = ast.parse(source, filename=str(source_file))
    refs: list[ImportRef] = []
    importlib_names = {"importlib"}
    import_module_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "importlib":
                    importlib_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == "importlib":
            for alias in node.names:
                if alias.name == "import_module":
                    import_module_names.add(alias.asname or alias.name)

    def visit(node: ast.AST, in_tc: bool) -> None:
        if isinstance(node, ast.If):
            tc_branch = in_tc or _is_type_checking_guard(node.test)
            for child in node.body:
                visit(child, tc_branch)
            for child in node.orelse:
                visit(child, in_tc)
            return

        if isinstance(node, ast.Import):
            for alias in node.names:
                if _matches_prefix(alias.name, PACKAGE_NAME):
                    refs.append(
                        ImportRef(
                            source_file=source_file,
                            source_module=source_module,
                            target_module=alias.name,
                            lineno=node.lineno,
                            in_type_checking=in_tc,
                        )
                    )
            return

        if isinstance(node, ast.ImportFrom):
            base: str | None = None
            if node.level > 0:
                base = _resolve_relative(
                    source_module, is_package_init, node.level, node.module
                )
            elif node.module and _matches_prefix(node.module, PACKAGE_NAME):
                base = node.module

            if base and _matches_prefix(base, PACKAGE_NAME):
                if node.level > 0 and not node.module:
                    for alias in node.names:
                        refs.append(
                            ImportRef(
                                source_file=source_file,
                                source_module=source_module,
                                target_module=f"{base}.{alias.name}",
                                lineno=node.lineno,
                                in_type_checking=in_tc,
                            )
                        )
                else:
                    submod_targets: list[str] = []
                    for alias in node.names:
                        candidate = f"{base}.{alias.name}"
                        if _is_existing_module_or_dir(candidate):
                            submod_targets.append(candidate)
                    if submod_targets:
                        for target in submod_targets:
                            refs.append(
                                ImportRef(
                                    source_file=source_file,
                                    source_module=source_module,
                                    target_module=target,
                                    lineno=node.lineno,
                                    in_type_checking=in_tc,
                                )
                            )
                    else:
                        refs.append(
                            ImportRef(
                                source_file=source_file,
                                source_module=source_module,
                                target_module=base,
                                lineno=node.lineno,
                                in_type_checking=in_tc,
                            )
                        )
            return

        if isinstance(node, ast.Call) and node.args:
            func = node.func
            is_import_module = (
                isinstance(func, ast.Name) and func.id in import_module_names
            ) or (
                isinstance(func, ast.Attribute)
                and func.attr == "import_module"
                and isinstance(func.value, ast.Name)
                and func.value.id in importlib_names
            )
            is_builtin = isinstance(func, ast.Name) and func.id == "__import__"
            first = node.args[0]
            if (is_import_module or is_builtin) and isinstance(first, ast.Constant):
                dynamic_target = first.value
                if isinstance(dynamic_target, str):
                    if is_import_module and dynamic_target.startswith("."):
                        package_arg = (
                            node.args[1]
                            if len(node.args) > 1
                            else next(
                                (
                                    kw.value
                                    for kw in node.keywords
                                    if kw.arg == "package"
                                ),
                                None,
                            )
                        )
                        package = None
                        if isinstance(package_arg, ast.Constant) and isinstance(
                            package_arg.value, str
                        ):
                            package = package_arg.value
                        elif isinstance(package_arg, ast.Name):
                            if package_arg.id == "__package__":
                                package = (
                                    source_module
                                    if is_package_init
                                    else source_module.rpartition(".")[0]
                                )
                            elif package_arg.id == "__name__":
                                package = source_module
                        if package:
                            try:
                                dynamic_target = importlib.util.resolve_name(
                                    dynamic_target, package
                                )
                            except ImportError:
                                dynamic_target = ""
                    if _matches_prefix(dynamic_target, PACKAGE_NAME):
                        refs.append(
                            ImportRef(
                                source_file=source_file,
                                source_module=source_module,
                                target_module=dynamic_target,
                                lineno=node.lineno,
                                in_type_checking=in_tc,
                            )
                        )

        for subnode in ast.iter_child_nodes(node):
            visit(subnode, in_tc)

    visit(tree, False)
    return refs


def check_refs_against_rule(
    refs: list[ImportRef],
    rule: BoundaryRule,
) -> list[Violation]:
    """Validate extracted imports against a single BoundaryRule."""
    violations: list[Violation] = []
    for ref in refs:
        # Ignore self-imports.
        if ref.target_module == ref.source_module:
            continue

        if rule.forbid_prefixes:
            for forbidden in rule.forbid_prefixes:
                if _matches_prefix(ref.target_module, forbidden):
                    if ref.in_type_checking and any(
                        _matches_prefix(ref.target_module, allowed)
                        for allowed in rule.allow_type_checking_prefixes
                    ):
                        break
                    violations.append(
                        Violation(
                            rule=rule,
                            ref=ref,
                            reason=f"forbidden by rule for {rule.module} (disallows {forbidden})",
                        )
                    )
                    break
            continue

        allowed = list(rule.allowed_prefixes)
        if rule.check_submodules:
            allowed.append(rule.module)
        if ref.in_type_checking:
            allowed.extend(rule.allow_type_checking_prefixes)

        if not any(_matches_prefix(ref.target_module, prefix) for prefix in allowed):
            allowed_desc = ", ".join(allowed) if allowed else "no internal modules"
            violations.append(
                Violation(
                    rule=rule,
                    ref=ref,
                    reason=f"not in allowed dependencies ({allowed_desc})",
                )
            )
    return violations


def _target_files_for_rule(rule: BoundaryRule) -> list[Path]:
    resolved = path_for_module(rule.module)
    if resolved is not None:
        if not rule.check_submodules or resolved.name != "__init__.py":
            return [resolved]
        return sorted(resolved.parent.rglob("*.py"))
    if rule.check_submodules and rule.module.startswith(PACKAGE_NAME + "."):
        rel_parts = rule.module.split(".")[1:]
        dir_candidate = PACKAGE_ROOT.joinpath(*rel_parts)
        if dir_candidate.is_dir():
            return sorted(dir_candidate.rglob("*.py"))
    return []


def check_architecture(
    rules: tuple[BoundaryRule, ...] = RULES,
) -> tuple[int, list[Violation]]:
    """Run all configured boundary rules across the repository."""
    checked_files: set[Path] = set()
    violations: list[Violation] = []
    for rule in rules:
        files = _target_files_for_rule(rule)
        if not files:
            raise FileNotFoundError(
                f"Configured architecture rule target does not exist: {rule.module}"
            )
        for path in files:
            checked_files.add(path)
            source_module = module_name_for_path(path)
            refs = extract_internal_imports(
                path.read_text(encoding="utf-8"),
                source_file=path,
                source_module=source_module,
                is_package_init=path.name == "__init__.py",
            )
            violations.extend(check_refs_against_rule(refs, rule))
    return len(checked_files), violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify modular subsystem import boundaries."
    )
    parser.add_argument(
        "--list-rules",
        action="store_true",
        help="Print configured architecture boundary rules and exit.",
    )
    args = parser.parse_args(argv)

    if args.list_rules:
        for rule in RULES:
            mode = (
                f"forbids={list(rule.forbid_prefixes)}"
                if rule.forbid_prefixes
                else f"allows={list(rule.allowed_prefixes)}"
            )
            print(f"[{rule.layer:17s}] {rule.module} ({mode})")
        return 0

    checked_count, violations = check_architecture()
    if violations:
        print(
            f"Architecture check failed ({len(violations)} violation(s)):",
            file=sys.stderr,
        )
        for violation in violations:
            print(f"  {violation.format()}", file=sys.stderr)
        return 1

    print(
        f"Architecture boundaries OK ({len(RULES)} rules across {checked_count} files)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
