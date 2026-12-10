from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = ""
    rds_ca_bundle: str = ""
    cookie_name: str = "rtb_session"
    cookie_secure: bool = True
    cookie_samesite: str = "lax"
    cookie_path: str = "/"
    trusted_proxy_count: int = 1
    session_idle_hours: int = 8
    session_absolute_hours: int = 12
    login_max_failures: int = 5
    login_lockout_minutes: int = 15
    login_rate_limit_max: int = 20
    login_rate_limit_window_seconds: int = 900
    pg_pool_size: int = 3
    pg_max_overflow: int = 2
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
