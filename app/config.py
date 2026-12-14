from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.1-flash-lite"
    gemini_use_vertexai: bool = False
    plusclouds_api_key: str = ""
    plusclouds_base_url: str = "https://ai2.plusclouds.com/ai/v1"
    plusclouds_model: str = "plusclouds/glm-5.3-flash"
    default_llm_provider: str = "plusclouds"
    agent_api_key: str = ""
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    base_url: str = "http://127.0.0.1:8000"

    @property
    def data_dir(self) -> Path:
        p = BASE_DIR / "data"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def pages_dir(self) -> Path:
        p = self.data_dir / "pages"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def uploads_dir(self) -> Path:
        p = BASE_DIR / "uploads"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def db_path(self) -> Path:
        return self.data_dir / "agent.db"


settings = Settings()
