"""Watch transport factory and exports."""

from __future__ import annotations

from bridge.config import BridgeSettings
from bridge.watch_transport.base import WatchTransport
from bridge.watch_transport.mock import MockWatchTransport
from bridge.watch_transport.wp2apps_cli import Wp2AppsCliTransport


def create_watch_transport(settings: BridgeSettings) -> WatchTransport:
    """Create the configured WatchTransport with strict hardware BLE safety checks."""
    if settings.watch_transport == "mock":
        return MockWatchTransport()
    if settings.watch_transport in ("wp2apps_emu", "wp2apps_ble"):
        return Wp2AppsCliTransport(
            mode=settings.watch_transport,
            sdk_dir=settings.resolved_sdk_dir(),
            hci_port=settings.wp2apps_hci_port,
            ble_address=settings.wp2apps_ble_address,
            allow_hardware_ble=settings.allow_hardware_ble,
        )
    raise ValueError(f"Unsupported WATCH_TRANSPORT: {settings.watch_transport!r}")


__all__ = [
    "MockWatchTransport",
    "WatchTransport",
    "Wp2AppsCliTransport",
    "create_watch_transport",
]
