# Reusable Subsystems Guide

Bedrock Server Manager's backend subsystems are designed so that each domain engine can be reused or vendored into an unrelated Python application without installing `bedrock-server-manager` or constructing `AppContext`.

Every example below mirrors the automated drag-and-drop extraction suite in `tests/subsystems/isolation/`, which runs in CI on Linux and Windows without installing BSM.

## Verification commands

```sh
# Enforce declared architectural layer boundaries
python scripts/check_architecture.py

# Run all 16 drag-and-drop extraction tests without BSM fixtures
pytest tests/subsystems/isolation --confcutdir=tests/subsystems/isolation -v
```

## Events & Operations

`events/` provides a typed, asynchronous event bus and operation sequence tracker with injectable conflict policies.

```python
import asyncio
from bedrock_server_manager.events.bus import EventBus


async def main() -> None:
    bus = EventBus()
    received: list[str] = []

    async def on_created(asset_id: str) -> None:
        received.append(asset_id)

    bus.subscribe("asset.created", on_created, owner="demo")
    await bus.emit("asset.created", {"asset_id": "a-1"})
    assert received == ["a-1"]


asyncio.run(main())
```

## Lifecycle Manager

`services/lifecycle.py` provides dependency-ordered startup and reverse-order shutdown with serialized transitions and ownership retention on failed teardown.

```python
import asyncio
from bedrock_server_manager.services.lifecycle import LifecycleManager


async def main() -> None:
    order: list[str] = []
    manager = LifecycleManager()
    manager.register(
        "db",
        start=lambda: order.append("start:db"),
        stop=lambda: order.append("stop:db"),
    )
    manager.register(
        "worker",
        start=lambda: order.append("start:worker"),
        stop=lambda: order.append("stop:worker"),
        depends_on=["db"],
    )
    await manager.start()
    await manager.stop()
    assert order == ["start:db", "start:worker", "stop:worker", "stop:db"]


asyncio.run(main())
```

## Process Manager

`processes/` provides `ProcessSpec` and `ProcessManager` with per-generation `ProcessRuntime` ownership, bounded 64 KiB chunk draining, transactional PID-file rollback, and deterministic pipe/transport cleanup.

```python
import asyncio
import sys
from pathlib import Path
from bedrock_server_manager.processes import ProcessManager, ProcessSpec


async def main() -> None:
    output: list[bytes] = []
    spec = ProcessSpec(
        name="worker",
        executable=sys.executable,
        args=("-c", "print('hello from worker')"),
        working_directory=Path.cwd(),
    )
    manager = ProcessManager(spec)
    await manager.start(on_stdout=lambda chunk: output.append(chunk))
    code = await manager.wait(timeout=5.0)
    assert code == 0
    assert b"hello from worker" in b"".join(output)


asyncio.run(main())
```

## Generic Plugin Host & SDK

`plugins/sdk/generic.py` and `plugins/host/generic_host.py` provide standalone plugin discovery (`.py` and package plugins), topological dependency ordering, exclusive `sys.modules` namespace isolation, transactional startup rollback, retained ownership on cancelled/failed unload, and `.pyc` bytecode cache invalidation.

```python
import asyncio
from pathlib import Path
from bedrock_server_manager.plugins.host.generic_host import GenericPluginHost


async def main(plugin_dirs: list[Path]) -> None:
    host = GenericPluginHost(api_factory=lambda name: {"plugin": name})
    loaded = await host.load_all(plugin_dirs)
    print("Loaded plugins:", loaded)
    await host.unload_all()
    host.close()
```

## Standalone Scheduler

`scheduler/` can run its complete background worker loop outside BSM by injecting `target_resolver`, `target_enumerator`, `readiness_check`, `lock_provider`, `contention_check`, `runtime_observer`, and a `ScheduleRepositoryProtocol` implementation. Use `TaskRegistry.register()` for standalone tasks. Hosts that expose named APIs can supply an `api_task_binder` when constructing a registry; BSM installs its own contract and capability adapter when registering built-in tasks. See `tests/isolation/test_scheduler_extraction.py` for a full end-to-end runnable example.

## Marketplace with Custom Artifact Handlers

`marketplace/` supports registering arbitrary artifact kinds via `MarketplaceService.register_handler(kind, handler)`, normalizing custom catalog sections through `extract_manifest_items(...)` / `parse_catalog_manifest(...)`, and dispatching installs through `install_artifact(...)` and `install_from_source(...)`. The default credential store uses a private write-ahead journal and database revision marker to recover interrupted source creation, token changes, or deletion before marketplace sources are used. SQLite credential transactions use FULL synchronous mode without changing the normal connection policy. Injected credential stores retain in-process compensation and are responsible for their own durable persistence. Application backups containing credentials must be treated as sensitive, including any pending recovery journals. See `tests/isolation/test_marketplace_extraction.py` for a full standalone example.

## Encrypted Backup Archive Kernel

`backups/kernel/` provides encrypted SecureTar v3 archive creation (`write_archive`), header inspection (`header`), integrity verification (`unpack(..., materialize=False)`), and restoration (`unpack(..., materialize=True)`), along with host-agnostic `ArchiveFile`, `ArchiveManifest`, and `GenericArchiveManifest` models. See `tests/isolation/test_backups_extraction.py` for a complete round-trip example.
