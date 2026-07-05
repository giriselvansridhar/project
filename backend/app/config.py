"""
Application configuration.

All settings are environment-variable driven (see .env.example) so the same
codebase can move between local dev, CI, and a future production deployment
without code changes.
"""
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_name: str = "Distributed Job Scheduler"
    database_url: str = "sqlite:///./scheduler.db"
    jwt_secret: str = "CHANGE_ME_IN_PRODUCTION_9f8a7b6c5d4e"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24  # 24h, convenient for demos
    worker_poll_interval_seconds: float = 1.0
    worker_heartbeat_interval_seconds: float = 5.0
    worker_heartbeat_timeout_seconds: float = 20.0
    rate_limit_requests_per_minute: int = 120

    class Config:
        env_file = ".env"


settings = Settings()
