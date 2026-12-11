from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


ProviderKind = Literal[
    "video_generation",
    "payment",
    "storage",
    "other",
]


class ProviderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    display_name: str
    provider_type: ProviderKind
    base_url: str | None = None
    api_key_env: str | None = None
    is_active: bool
    settings: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime

    @field_validator("settings", mode="before")
    @classmethod
    def redact_encrypted_settings(cls, value: dict) -> dict:
        if not isinstance(value, dict):
            return {}
        return {
            key: item
            for key, item in value.items()
            if not key.endswith("_encrypted")
        }


class ProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    display_name: str = Field(min_length=1, max_length=150)
    provider_type: ProviderKind = "other"
    base_url: str | None = None
    api_key_env: str | None = Field(default=None, max_length=100)
    is_active: bool = True
    settings: dict = Field(default_factory=dict)


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    display_name: str | None = Field(default=None, min_length=1, max_length=150)
    provider_type: ProviderKind | None = None
    base_url: str | None = None
    api_key_env: str | None = Field(default=None, max_length=100)
    is_active: bool | None = None
    settings: dict | None = None


class ProviderModelRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    provider_id: UUID
    name: str
    display_name: str
    description: str | None = None
    capabilities: dict = Field(default_factory=dict)
    is_active: bool
    created_at: datetime
    updated_at: datetime


class ProviderModelCreate(BaseModel):
    provider_id: UUID
    name: str = Field(min_length=1, max_length=100)
    display_name: str = Field(min_length=1, max_length=150)
    description: str | None = None
    capabilities: dict = Field(default_factory=dict)
    is_active: bool = True


class ProviderModelUpdate(BaseModel):
    provider_id: UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=100)
    display_name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = None
    capabilities: dict | None = None
    is_active: bool | None = None


class GenerationModelConfiguration(BaseModel):
    """Portable model configuration uploaded by an administrator."""

    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=150)
    protocol: Literal["gradio_queue"] = "gradio_queue"
    hosting_mode: Literal[
        "gradio",
        "direct",
        "direct_gradio",
        "vast",
        "vastai",
        "vast.ai",
    ] = "gradio"
    provider_key: str | None = Field(default=None, max_length=100)
    base_url: str | None = None
    api_token_env: str | None = Field(default=None, max_length=100)
    api_endpoint: str = Field(default="start_generation", min_length=1, max_length=200)
    poll_endpoint: str = ""
    stop_endpoint: str = ""
    auth_type: str = "none"
    api_token: str = ""
    max_retries: int = Field(default=3, ge=0, le=20)
    timeout_secs: int = Field(default=2700, ge=1, le=86400)
    is_builtin_placeholder: bool = False
    requirements: dict = Field(default_factory=dict)
    supports_spoken_line: bool = False
    supports_language: bool = False
    supports_sfx: bool = False
    supports_bgm: bool = False
    supports_start_frame: bool = False
    supports_end_frame: bool = False
    max_reference_images: int = Field(default=0, ge=0, le=30)
    supports_reference_labels: bool = False
    supports_voice_ref: bool = False
    supports_lora: bool = False
    resolutions: list[str] = Field(default_factory=list)
    aspect_ratios: list[str] = Field(default_factory=list)
    durations: list[str] = Field(default_factory=list)
    quality_presets: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    loras: list[str] = Field(default_factory=list)
    defaults: dict = Field(default_factory=dict)
    input_fields: list[str] = Field(
        default_factory=lambda: ["prompt", "settings", "assets"]
    )

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return value
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("base_url must be an absolute HTTP(S) URL.")
        return value.rstrip("/")

    @field_validator("api_endpoint", "poll_endpoint", "stop_endpoint")
    @classmethod
    def validate_relative_endpoint(cls, value: str) -> str:
        if value and ("://" in value or value.startswith("//")):
            raise ValueError("API endpoints must be relative to base_url.")
        return value


class VastAISettingsUpdate(BaseModel):
    api_key: str | None = Field(default=None, max_length=500)
    clear_api_key: bool = False
    template_hash_id: str | None = Field(default=None, max_length=255)
    docker_image: str | None = Field(default=None, max_length=500)
    container_args: str = Field(default="", max_length=2000)
    gpu_query: dict = Field(default_factory=lambda: {
        "gpu_name": {"gte": "RTX 4090"},
        "num_gpus": {"gte": 1},
        "rentable": {"eq": True},
        "type": "ondemand",
        "limit": 5,
    })
    disk_gb: int = Field(default=30, ge=1, le=2000)
    startup_timeout_secs: int = Field(default=900, ge=60, le=7200)
    gradio_port: int = Field(default=7860, ge=1, le=65535)

    @field_validator("gpu_query")
    @classmethod
    def validate_gpu_query(cls, value: dict) -> dict:
        if not value:
            raise ValueError("gpu_query cannot be empty.")
        if len(str(value)) > 8000:
            raise ValueError("gpu_query is too large.")
        return value

