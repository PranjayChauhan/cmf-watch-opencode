"""Abstract watch transport interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any


class WatchTransport(ABC):
    """Bidirectional JSON message transport between the bridge server and CMF Watch Pro 2."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable transport identifier reported by /health."""

    @abstractmethod
    async def send(self, payload: dict[str, Any]) -> None:
        """Send a compact JSON payload (<= 128 bytes UTF-8) to the watch."""

    @abstractmethod
    def listen(self) -> AsyncIterator[dict[str, Any]]:
        """Yield incoming JSON payloads sent from the watch."""

    async def close(self) -> None:
        """Release any subprocesses or open handles."""
