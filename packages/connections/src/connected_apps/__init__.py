"""Connected apps: a person's or a team's own accounts, sealed, stored per tenant, and a small typed tool set per app (specs/038).

A host calls `configure(...)` once; see README.md. This package imports nothing from any host (tests/test_boundary.py).
"""
from connected_apps.host import (
    ConnectionsNotConfiguredError,
    ConnectionSource,
    FlowStore,
    Identity,
    configure,
    unconfigure,
)

__all__ = ["ConnectionSource", "ConnectionsNotConfiguredError", "FlowStore", "Identity", "configure", "unconfigure"]
