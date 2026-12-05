"""Application configuration loaded from environment variables and .env."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[3]


class BridgeSettings(BaseSettings):
    """Typed settings for the bridge server, OpenCode client, and watch transport."""

    model_config = SettingsConfigDict(
        env_file=(str(_REPO_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Bridge Server
    bridge_host: str = Field(default="127.0.0.1")
    bridge_port: int = Field(default=8787, ge=1, le=65535)
    bridge_api_key: str = Field(default="change-me-run-setup-ps1")

    # Active Agent Adapter
    agent_provider: Literal["opencode", "antigravity"] = Field(default="opencode")

    # OpenCode Server
    opencode_base_url: str = Field(default="http://127.0.0.1:4096")
    opencode_server_username: str = Field(default="opencode")
    opencode_server_password: str = Field(default="change-me-strong-password")
    opencode_request_timeout_sec: float = Field(default=30.0, gt=0)
    opencode_api_mode: Literal["v1", "v2", "auto"] = Field(default="v1")
    opencode_provider_id: str = Field(default="")
    opencode_model_id: str = Field(default="")

    # Speech-to-Text (faster-whisper local CPU transcription)
    stt_model: str = Field(default="tiny.en")
    stt_device: str = Field(default="cpu")

    # Watch Transport
    watch_transport: Literal["mock", "wp2apps_emu", "wp2apps_ble"] = Field(default="mock")
    wp2apps_sdk_dir: str = Field(default="../cmf-watch-sdk")
    wp2apps_hci_port: int = Field(default=6400, ge=1, le=65535)
    wp2apps_ble_address: str = Field(default="")
    allow_hardware_ble: bool = Field(default=False)
    watch_summary_max_chars: int = Field(default=120, ge=16, le=120)

    # SSE reconnect backoff
    sse_backoff_initial_sec: float = Field(default=1.0, gt=0)
    sse_backoff_max_sec: float = Field(default=30.0, gt=0)

    def resolved_sdk_dir(self) -> Path:
        """Resolve WP2APPS_SDK_DIR relative to the monorepo root when relative."""
        raw = Path(self.wp2apps_sdk_dir)
        if raw.is_absolute():
            return raw
        return (_REPO_ROOT / raw).resolve()
