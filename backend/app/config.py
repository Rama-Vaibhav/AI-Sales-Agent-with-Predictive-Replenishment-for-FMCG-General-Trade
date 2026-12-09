"""Application settings (from environment / .env) and the intelligence rule config (YAML).

Secrets are held as SecretStr so they are never printed in logs or reprs.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def resolve_project_path(value: str | Path) -> Path:
    p = Path(value)
    return p if p.is_absolute() else (PROJECT_ROOT / p)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    app_env: str = "local"

    # Section 1: LLM
    gemini_api_key: SecretStr | None = None
    llm_provider: Literal["gemini", "anthropic", "rule_based"] = "gemini"
    gemini_model: str = "gemini-3.5-flash-lite"  # fastest in our latency check; see docs/02 §2.5
    gemini_thinking_level: Literal["minimal", "low", "medium", "high"] = "low"
    gemini_fallback_model: str | None = "gemini-3.1-flash-lite"  # used once when the main model is overloaded
    gemini_timeout_seconds: float = 12.0
    anthropic_api_key: SecretStr | None = None
    llm_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    llm_timeout_seconds: float = 20.0

    # Section 2: voice
    sarvam_api_key: SecretStr | None = None
    voice_provider: Literal["sarvam", "browser", "none"] = "sarvam"
    sarvam_base_url: str = "https://api.sarvam.ai"
    sarvam_stt_model: str = "saaras:v4"
    sarvam_tts_model: str = "bulbul:v3"  # pinned: speaker names are model-specific
    sarvam_tts_speaker: str = "priya"
    sarvam_timeout_seconds: float = 15.0
    voice_max_upload_mb: float = 10.0

    # Section 3: app & data
    database_url: str = "sqlite:///data/marico.db"
    workbook_path: str = "Marico_Synthetic_Data.xlsx"
    intelligence_config_path: str = "config/intelligence.yaml"
    auto_ingest_on_startup: bool = True
    business_clock_mode: Literal["snapshot", "today", "fixed"] = "snapshot"
    business_clock_fixed_datetime: str | None = None
    app_timezone: str = "Asia/Kolkata"
    cors_origins: str = "http://localhost:5173"
    log_level: str = "INFO"

    @field_validator("gemini_api_key", "anthropic_api_key", "sarvam_api_key", mode="before")
    @classmethod
    def _blank_secret_is_none(cls, v: Any) -> Any:
        if v is None:
            return None
        raw = v.get_secret_value() if isinstance(v, SecretStr) else str(v)
        return None if raw.strip() == "" else raw.strip()

    @field_validator("business_clock_fixed_datetime", mode="before")
    @classmethod
    def _blank_is_none(cls, v: Any) -> Any:
        return None if v is None or str(v).strip() == "" else str(v).strip()

    # ---- derived values -------------------------------------------------
    @property
    def resolved_database_url(self) -> str:
        """sqlite:///relative/path is resolved against the project root."""
        prefix = "sqlite:///"
        if self.database_url.startswith(prefix):
            raw = self.database_url[len(prefix):]
            if raw and raw != ":memory:" and not raw.startswith("/"):
                path = resolve_project_path(raw)
                path.parent.mkdir(parents=True, exist_ok=True)
                return f"{prefix}{path}"
        return self.database_url

    @property
    def workbook_file(self) -> Path:
        return resolve_project_path(self.workbook_path)

    @property
    def intelligence_config_file(self) -> Path:
        return resolve_project_path(self.intelligence_config_path)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def provider_status(self) -> dict[str, Any]:
        """Configured vs effective providers. Never includes key values."""
        llm_effective, llm_reason = self.llm_provider, None
        if self.llm_provider == "gemini" and self.gemini_api_key is None:
            llm_effective, llm_reason = "rule_based", "GEMINI_API_KEY is not set in .env"
        if self.llm_provider == "anthropic" and self.anthropic_api_key is None:
            llm_effective, llm_reason = "rule_based", "ANTHROPIC_API_KEY is not set in .env"
        voice_effective, voice_reason = self.voice_provider, None
        if self.voice_provider == "sarvam" and self.sarvam_api_key is None:
            voice_effective, voice_reason = "browser", "SARVAM_API_KEY is not set in .env"
        return {
            "llm": {
                "configured": self.llm_provider,
                "effective": llm_effective,
                "model": {"gemini": self.gemini_model, "anthropic": self.llm_model}.get(llm_effective),
                "key_present": (self.gemini_api_key if self.llm_provider == "gemini"
                                else self.anthropic_api_key) is not None,
                "fallback_reason": llm_reason,
            },
            "voice": {
                "configured": self.voice_provider,
                "effective": voice_effective,
                "key_present": self.sarvam_api_key is not None,
                "fallback_reason": voice_reason,
                "stt_model": self.sarvam_stt_model if voice_effective == "sarvam" else None,
                "tts_model": self.sarvam_tts_model if voice_effective == "sarvam" else None,
            },
            "telephony": {"mode": "simulated", "note": "No real calls are placed."},
        }


@dataclass(frozen=True)
class IntelligenceConfig:
    """Thresholds and weights for replenishment + NBA. Hash identifies the exact rule set used."""

    data: dict[str, Any]

    @cached_property
    def config_hash(self) -> str:
        canonical = json.dumps(self.data, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()[:16]

    @property
    def rule_version(self) -> str:
        return str(self.data.get("rule_version", "unversioned"))

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def require(self, dotted: str) -> Any:
        sentinel = object()
        value = self.get(dotted, sentinel)
        if value is sentinel:
            raise KeyError(f"Missing intelligence config key: {dotted}")
        return value


def load_intelligence_config(path: Path) -> IntelligenceConfig:
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return IntelligenceConfig(data=data)
