import os
import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, cast

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

PROJECT_ROOT = Path(__file__).resolve().parents[3]
Environment = Literal["development", "test", "production"]
ENVIRONMENT_ALIASES: dict[str, Environment] = {
    "dev": "development",
    "development": "development",
    "test": "test",
    "prod": "production",
    "production": "production",
}


def _selected_environment() -> Environment:
    """Read the active profile from the process environment or local .env file."""
    root_env = dotenv_values(PROJECT_ROOT / ".env")
    raw_value = os.getenv("APP_ENV") or root_env.get("APP_ENV") or "development"
    normalized = ENVIRONMENT_ALIASES.get(str(raw_value).strip().lower())
    if normalized is None:
        allowed = ", ".join(ENVIRONMENT_ALIASES)
        raise ValueError(f"Unsupported APP_ENV={raw_value!r}; allowed values: {allowed}")
    return cast(Environment, normalized)


def _settings_file() -> Path:
    override = os.getenv("APP_SETTINGS_FILE")
    if override:
        path = Path(override)
        return path if path.is_absolute() else PROJECT_ROOT / path
    return PROJECT_ROOT / "config" / "settings.toml"


def _load_profile(environment: Environment) -> dict[str, Any]:
    settings_file = _settings_file()
    if not settings_file.is_file():
        raise FileNotFoundError(
            f"Settings file not found: {settings_file}. "
            "Copy config/settings.example.toml to config/settings.toml first."
        )

    with settings_file.open("rb") as file:
        profiles = tomllib.load(file)

    profile = profiles.get(environment)
    if not isinstance(profile, dict):
        raise ValueError(
            f"Profile [{environment}] not found in settings file: {settings_file}"
        )
    return profile


class Settings(BaseModel):
    """Validated values loaded from one profile in config/settings.toml."""

    model_config = ConfigDict(extra="forbid")

    app_name: str = "资源投资工作台"
    app_version: str = "1.4.0"
    app_env: Environment
    debug: bool = False
    docs_enabled: bool = True
    api_v1_prefix: str = "/api/v1"

    database_url: SecretStr
    db_echo: bool = False
    cors_origins: list[str] = Field(default_factory=list)
    serve_frontend: bool = False
    frontend_dist_path: str = str(PROJECT_ROOT.parent / "frontend" / "dist")
    manual_login_password: SecretStr | None = None
    manual_login_signing_key: SecretStr | None = None

    # Inert legacy TOML compatibility: V20 removed Insight and all model calls.
    # Accept old keys so existing private settings still load; never expose secrets.
    ai_api_key: SecretStr | None = None
    ai_base_url: str = ""
    ai_model: str = "qwen-plus"
    ai_timeout_seconds: float = Field(default=60, gt=0, le=180)
    insight_timeout_seconds: float = Field(default=60, gt=0, le=60)
    # Retired Insight thresholds; parsed only for compatibility, never evaluated.
    insight_investment_increase_multiple: float = Field(default=2, gt=1, allow_inf_nan=False)
    insight_investment_decrease_multiple: float = Field(
        default=0.5, ge=0, lt=1, allow_inf_nan=False
    )
    insight_investment_absolute_change: float = Field(
        default=50000, ge=0, allow_inf_nan=False
    )

    azure_blob_test_upload_enabled: bool = False
    azure_blob_account_url: str | None = None
    azure_blob_account_key: SecretStr | None = None
    azure_blob_container_name: str | None = None
    azure_blob_max_upload_bytes: int = Field(default=20 * 1024 * 1024, gt=0)
    azure_blob_workbench_template_name: str | None = None

    # Legacy compatibility only. Resource Studio no longer reads its distributor
    # directory from Databricks; these values remain accepted for old fixtures.
    databricks_server_hostname: str = ""
    databricks_http_path: str = ""
    databricks_client_id: str = ""
    databricks_client_secret: SecretStr | None = None
    databricks_view_name: str = "prod.resource_planning.dim_distributor"
    databricks_timeout_seconds: float = Field(default=60, gt=0, le=120)

    sso_enabled: bool = False
    sso_issuer: str | None = None
    sso_client_id: str | None = None
    sso_client_secret: SecretStr | None = None

    # Inert legacy TOML compatibility: the embedded Data Agent routes and exchange
    # implementation were removed. These keys cannot enable or launch that module.
    data_agent_base_url: str = ""
    data_agent_api_token: SecretStr | None = None
    data_agent_ingress_key: SecretStr | None = None
    data_agent_space: str = "default"
    data_agent_access_mode: Literal["uat", "workbench", "workbench_email"] = "uat"
    data_agent_uat_emails: list[str] = Field(default_factory=list)

    @field_validator("data_agent_uat_emails")
    @classmethod
    def validate_uat_emails(cls, values: list[str]) -> list[str]:
        from app.portal_embed.config import normalized_email

        if any("*" in value for value in values):
            raise ValueError("Individual Data Agent UAT email addresses are required")
        return [normalized_email(value.strip()) for value in values]

    # Independent Portal receiver. Keeping this disabled preserves the FineReport entry.
    resource_portal_enabled: bool = False
    resource_portal_issuer: str = ""
    resource_portal_origin: str = ""
    resource_portal_parent_origins: list[str] = Field(default_factory=list)
    resource_portal_key: SecretStr | None = None
    resource_portal_app_id: str = "resource-investment"
    resource_portal_audience: str = "resource-investment"
    resource_portal_kid: str = "resource-investment-01"
    resource_portal_cookie_secure: bool = True
    resource_portal_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    resource_portal_allow_loopback_http: bool = False
    resource_portal_session_ttl_seconds: int = Field(default=1800, ge=60, le=28800)


@lru_cache
def get_settings() -> Settings:
    environment = _selected_environment()
    profile = _load_profile(environment)
    environment_overrides = {
        "databricks_server_hostname": os.getenv("DATABRICKS_SERVER_HOSTNAME")
        or os.getenv("DATABRICKS_HOST"),
        "databricks_http_path": os.getenv("DATABRICKS_HTTP_PATH"),
        "databricks_client_id": os.getenv("DATABRICKS_CLIENT_ID"),
        "databricks_client_secret": os.getenv("DATABRICKS_CLIENT_SECRET"),
        "databricks_view_name": os.getenv("DATABRICKS_VIEW_NAME"),
    }
    configured_overrides: dict[str, Any] = {
        key: value for key, value in environment_overrides.items() if value is not None
    }
    for name in Settings.model_fields:
        if (
            name.startswith(("resource_portal_", "data_agent_", "manual_login_"))
            and name.upper() in os.environ
        ):
            value = os.environ[name.upper()]
            if name in {"resource_portal_parent_origins", "data_agent_uat_emails"}:
                configured_overrides[name] = [
                    part.strip() for part in value.split(",") if part.strip()
                ]
            else:
                configured_overrides[name] = value
    return Settings.model_validate(
        {**profile, **configured_overrides, "app_env": environment}
    )
