from pathlib import Path
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict

# Always resolve .env.local relative to this file's location (src/../.env.local)
_ENV_FILE = Path(__file__).parent.parent / ".env.local"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    databricks_host: str = ""
    databricks_token: str = ""
    databricks_http_path: str = ""
    genie_space_id: str = ""

    # Unity Catalog location of the gold-layer marts. Set per environment so the
    # same image reads gold_dev in dev and gold_prod in prod.
    databricks_catalog: str = "demo_catalog"
    databricks_schema: str = "gold_dev"

    @property
    def databricks_hostname(self) -> str:
        """Host without https:// prefix and trailing slash — for SQL connector."""
        return self.databricks_host.replace("https://", "").rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()
