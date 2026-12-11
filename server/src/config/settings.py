from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    upstox_access_token: str = ""
    port: int = 9000

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


settings = Settings()