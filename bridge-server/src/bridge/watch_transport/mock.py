"""In-memory mock watch transport for fast unit/integration testing without QEMU."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from bridge.models import encode_watch_message
from bridge.watch_transport.base import WatchTransport


class MockWatchTransport(WatchTransport):
    """Stores outgoing host->watch messages in memory and accepts injected watch->host actions."""

    def __init__(self) -> None:
        self.sent_messages: list[dict[str, Any]] = []
        self.sent_frames: list[bytes] = []
        self._incoming: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._closed = False

    @property
    def name(self) -> str:
        return "mock"

    async def send(self, payload: dict[str, Any]) -> None:
        frame = encode_watch_message(payload)
        self.sent_messages.append(dict(payload))
        self.sent_frames.append(frame)

    async def push_incoming(self, payload: dict[str, Any]) -> None:
        """Inject a simulated watch -> host message into the listen() stream."""
        if not self._closed:
            await self._incoming.put(dict(payload))

    async def listen(self) -> AsyncIterator[dict[str, Any]]:
        while not self._closed:
            item = await self._incoming.get()
            if item is None:
                break
            yield item

    async def close(self) -> None:
        if not self._closed:
            self._closed = True
            await self._incoming.put(None)
