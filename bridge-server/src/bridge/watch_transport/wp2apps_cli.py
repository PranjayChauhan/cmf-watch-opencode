"""Watch transport wrapping `cmf-watch-sdk`'s `wp2apps` CLI (emulator H4 or opted-in BLE)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal

from bridge.models import encode_watch_message
from bridge.watch_transport.base import WatchTransport

logger = logging.getLogger(__name__)

# Single-connection persistent Channel bridge executed inside WP2APPS_SDK_DIR via `uv run --locked python`.
# Uses Channel Key K (`open_channel`) for popup-free, reboot-resilient, unsolicited `wp2_kick` delivery,
# gentle 2.0s keepalive PINGs, serialized GATT writes, and binary audio frame pass-through.
_CHANNEL_WORKER_CODE = r"""
import asyncio, json, sys
from wp2apps import blegatt, channel, h4, link

async def connect_session(mode: str, target_val: str):
    transport = blegatt.gatt_over_ble(target_val) if mode == "ble" else h4.gatt_over_h4(int(target_val))
    gatt = await transport.__aenter__()
    session = link.Session()
    try:
        try:
            await session.open_channel(gatt)
        except Exception:
            await session.handshake(gatt)
        await channel.ping(session, timeout=6.0)
        return transport, gatt, session
    except Exception:
        await transport.__aexit__(None, None, None)
        raise

async def main(mode: str, target_val: str) -> None:
    send_q: asyncio.Queue[bytes] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def read_stdin() -> None:
        while True:
            line = sys.stdin.readline()
            if not line:
                break
            line = line.strip()
            if line:
                loop.call_soon_threadsafe(send_q.put_nowait, line.encode("utf-8"))

    async def session_loop() -> None:
        backoff = 1.0
        while True:
            transport = None
            try:
                transport, gatt, session = await connect_session(mode, target_val)
                backoff = 1.0
                io_lock = asyncio.Lock()
                stop = asyncio.Event()

                def is_alive() -> bool:
                    client = getattr(gatt, "client", None)
                    return True if client is None else bool(client.is_connected)

                async def sender() -> None:
                    while not stop.is_set():
                        data = await send_q.get()
                        if not is_alive():
                            send_q.put_nowait(data)
                            stop.set()
                            return
                        try:
                            async with io_lock:
                                await channel.send(session, data, wait=8.0)
                        except channel.NoApp:
                            print(json.dumps({"_err": "send: no ABI 1.1 app runs"}), flush=True)
                        except Exception as exc:
                            print(json.dumps({"_err": f"send: {exc}"}), flush=True)
                            if not is_alive():
                                send_q.put_nowait(data)
                                stop.set()
                                return

                async def receiver() -> None:
                    missed_pings = 0
                    while not stop.is_set():
                        if not is_alive():
                            stop.set()
                            return
                        try:
                            async with asyncio.timeout(2.0):
                                body = await session.events.get()
                            m = channel.message(session.key, body)
                            missed_pings = 0
                            text = channel.text(m.data)
                            print(json.dumps({"seq": m.seq, "slot": m.slot, "data": m.data.hex(), "text": text}), flush=True)
                        except TimeoutError:
                            if not is_alive():
                                stop.set()
                                return
                            try:
                                async with io_lock:
                                    await channel.ping(session, timeout=6.0)
                                missed_pings = 0
                            except Exception as exc:
                                missed_pings += 1
                                if not is_alive() or missed_pings >= 3:
                                    print(json.dumps({"_err": f"keepalive lost ({missed_pings}): {exc}"}), flush=True)
                                    stop.set()
                                    return
                        except ValueError:
                            continue

                t1 = asyncio.create_task(sender())
                t2 = asyncio.create_task(receiver())
                await stop.wait()
                t1.cancel()
                t2.cancel()
                await asyncio.gather(t1, t2, return_exceptions=True)
            except Exception as exc:
                print(json.dumps({"_err": f"connect: {exc}"}), flush=True)
            finally:
                if transport is not None:
                    try:
                        await transport.__aexit__(None, None, None)
                    except Exception:
                        pass
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2.0, 15.0)

    await asyncio.gather(
        asyncio.to_thread(read_stdin),
        session_loop(),
    )

asyncio.run(main(sys.argv[1], sys.argv[2]))
""".strip()


def parse_wp2apps_listen_line(line: str) -> dict[str, Any] | None:
    """Parse one stdout JSON line from `wp2apps listen` into a watch JSON payload dict."""
    line = line.strip()
    if not line:
        return None
    try:
        envelope = json.loads(line)
    except json.JSONDecodeError:
        logger.debug("Ignoring non-JSON wp2apps output: %r", line[:80])
        return None
    if not isinstance(envelope, dict):
        return None

    # Initial status line: {"running": ..., "abi_1_1": ..., "paused": ...}
    if "running" in envelope and "data" not in envelope and "text" not in envelope:
        return None

    hex_data = envelope.get("data")
    if isinstance(hex_data, str):
        try:
            raw_bytes = bytes.fromhex(hex_data)
        except ValueError:
            raw_bytes = b""
        if len(raw_bytes) >= 5 and raw_bytes[0] == ord("A"):
            return {"t": "_audio", "data": hex_data}

    raw_text = envelope.get("text")
    if not isinstance(raw_text, str):
        if isinstance(hex_data, str):
            try:
                raw_text = bytes.fromhex(hex_data).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                return None
        else:
            return None

    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError:
        logger.debug("Ignoring non-JSON watch message text: %r", raw_text[:80])
        return None
    return payload if isinstance(payload, dict) else None


class Wp2AppsCliTransport(WatchTransport):
    """Bridges host<->watch JSON messages via `uv run --locked wp2apps` in WP2APPS_SDK_DIR."""

    def __init__(
        self,
        mode: Literal["wp2apps_emu", "wp2apps_ble"],
        sdk_dir: Path,
        hci_port: int = 6400,
        ble_address: str = "",
        allow_hardware_ble: bool = False,
        send_timeout_sec: float = 10.0,
    ) -> None:
        if mode == "wp2apps_ble":
            if not allow_hardware_ble:
                raise PermissionError(
                    "Refusing physical hardware BLE (--address): set WATCH_TRANSPORT=wp2apps_ble "
                    "AND ALLOW_HARDWARE_BLE=true only after explicit human confirmation and "
                    "CMF Watch Pro 2 JX402 1.0.0.73 firmware verification."
                )
            if not ble_address.strip():
                raise ValueError("WP2APPS_BLE_ADDRESS must be set when WATCH_TRANSPORT=wp2apps_ble.")
        elif mode != "wp2apps_emu":
            raise ValueError(f"Unsupported Wp2AppsCliTransport mode: {mode!r}")

        self.mode = mode
        self.sdk_dir = sdk_dir
        self.hci_port = hci_port
        self.ble_address = ble_address.strip()
        self.allow_hardware_ble = allow_hardware_ble
        self.send_timeout_sec = send_timeout_sec
        self._worker_proc: asyncio.subprocess.Process | None = None
        self._worker_lock = asyncio.Lock()
        self._closed = False

    @property
    def name(self) -> str:
        return self.mode

    def _target_args(self) -> list[str]:
        """Return CLI target flags, strictly blocking --address unless explicitly unlocked."""
        if self.mode == "wp2apps_ble":
            if not self.allow_hardware_ble or not self.ble_address:
                raise PermissionError("Physical BLE --address is blocked by safety interlock.")
            return ["--address", self.ble_address]
        return ["--hci-port", str(self.hci_port)]

    def build_send_command(self, payload: dict[str, Any]) -> list[str]:
        """Build the `uv run --locked wp2apps send ...` command line."""
        frame = encode_watch_message(payload)
        text = frame.decode("utf-8")
        return [
            "uv",
            "run",
            "--locked",
            "wp2apps",
            "send",
            text,
            "--wait",
            str(self.send_timeout_sec),
            *self._target_args(),
        ]

    def build_listen_command(self) -> list[str]:
        """Build the `uv run --locked wp2apps listen ...` command line."""
        return [
            "uv",
            "run",
            "--locked",
            "wp2apps",
            "listen",
            *self._target_args(),
        ]

    def build_channel_worker_command(self) -> list[str]:
        """Build the persistent `wp2apps.channel.Channel` worker command."""
        if self.mode == "wp2apps_ble":
            if not self.allow_hardware_ble or not self.ble_address:
                raise PermissionError("Physical BLE --address is blocked by safety interlock.")
            mode_arg, target_arg = "ble", self.ble_address
        else:
            mode_arg, target_arg = "hci", str(self.hci_port)
        return [
            "uv",
            "run",
            "--locked",
            "python",
            "-u",
            "-c",
            _CHANNEL_WORKER_CODE,
            mode_arg,
            target_arg,
        ]

    async def _ensure_worker(self) -> asyncio.subprocess.Process:
        async with self._worker_lock:
            if self._worker_proc is not None and self._worker_proc.returncode is None:
                return self._worker_proc
            cmd = self.build_channel_worker_command()
            self._worker_proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(self.sdk_dir),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            return self._worker_proc

    async def send(self, payload: dict[str, Any]) -> None:
        frame = encode_watch_message(payload)
        proc = await self._ensure_worker()
        if proc.stdin is None:
            raise RuntimeError("Channel worker stdin is unavailable")
        proc.stdin.write(frame + b"\n")
        await proc.stdin.drain()

    async def listen(self) -> AsyncIterator[dict[str, Any]]:
        backoff = 1.0
        while not self._closed:
            try:
                proc = await self._ensure_worker()
                assert proc.stdout is not None
                backoff = 1.0
                while not self._closed:
                    raw = await proc.stdout.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace")
                    if '"_err"' in line:
                        logger.warning("wp2apps channel worker: %s", line.strip())
                        continue
                    parsed = parse_wp2apps_listen_line(line)
                    if parsed is not None:
                        yield parsed
                await proc.wait()
            except asyncio.CancelledError:
                await self._terminate_worker()
                raise
            except Exception as exc:
                logger.warning("wp2apps channel error: %s", exc)
            finally:
                async with self._worker_lock:
                    if self._worker_proc is not None and self._worker_proc.returncode is not None:
                        self._worker_proc = None

            if not self._closed:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 30.0)

    async def _terminate_worker(self) -> None:
        proc = self._worker_proc
        if proc is not None and proc.returncode is None:
            if proc.stdin is not None:
                with contextlib.suppress(Exception):
                    proc.stdin.close()
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=3.0)
            except TimeoutError:
                proc.kill()
                await proc.wait()
        self._worker_proc = None

    async def close(self) -> None:
        self._closed = True
        await self._terminate_worker()
