from functools import lru_cache
from pathlib import Path
from pydantic import Field
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

_BACKEND_ROOT = Path(__file__).resolve().parent


class Settings(BaseSettings):
    """仅从 `backend/.env` 读取配置，不读取操作系统环境变量。"""

    model_config = SettingsConfigDict(
        env_file=str(_BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_host: str = "0.0.0.0"
    app_port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    storage_dir: str = "Storage"

    dashscope_api_key: str = ""
    dashscope_chat_completions_url: str = Field(
        default="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        description="OpenAI 兼容 Chat Completions 完整 URL",
    )
    dashscope_asr_model: str = "qwen3-asr-flash"
    dashscope_asr_enable_itn: bool = False

    dashscope_multimodal_generation_url: str = Field(
        default="https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation",
        description="Qwen-TTS 等多模态生成（非 OpenAI compatible 路径）",
    )
    dashscope_tts_model: str = "qwen3-tts-flash"
    dashscope_tts_voice: str = "Cherry"
    dashscope_tts_language_type: str = "Chinese"

    deepseek_api_key: str = ""
    deepseek_chat_completions_url: str = "https://api.deepseek.com/chat/completions"
    deepseek_model: str = "deepseek-chat"

    amap_web_key: str = ""
    amap_geocode_url: str = "https://restapi.amap.com/v3/geocode/geo"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        del env_settings, file_secret_settings
        return init_settings, dotenv_settings

    @property
    def storage_path(self) -> Path:
        return _BACKEND_ROOT / self.storage_dir


@lru_cache
def get_settings() -> Settings:
    return Settings()
