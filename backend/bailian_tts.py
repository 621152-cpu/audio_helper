"""百炼 Qwen-TTS（多模态生成 HTTP）：非流式返回音频 URL，再下载为 wav 字节。"""

from __future__ import annotations

import base64
import json
import logging
from typing import Any

import httpx

from proxy_util import clear_proxy_env

log = logging.getLogger(__name__)


class BailianTtsError(Exception):
    def __init__(self, message: str, raw: dict[str, Any] | None = None):
        self.raw = raw
        super().__init__(message)


def _first_audio_payload(output: dict[str, Any]) -> tuple[str | None, str | None]:
    """返回 (url, base64_data) 之一可能非空。"""
    audio = output.get("audio")
    if isinstance(audio, dict):
        url = audio.get("url")
        data = audio.get("data")
        u = url if isinstance(url, str) and url.strip() else None
        d = data if isinstance(data, str) and data.strip() else None
        return u, d
    return None, None


async def synthesize_qwen_tts(
    *,
    api_key: str,
    multimodal_generation_url: str,
    model: str,
    text: str,
    voice: str,
    language_type: str,
) -> tuple[bytes, dict[str, Any]]:
    """
    调用 multimodal-generation/generation，返回 (wav 等音频二进制, 百炼整包 JSON)。
    """
    clear_proxy_env()
    t = (text or "").strip()
    if not t:
        raise BailianTtsError("TTS 文本为空")

    payload: dict[str, Any] = {
        "model": model,
        "input": {
            "text": t,
            "voice": voice,
            "language_type": language_type,
        },
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    log.info(
        "百炼 TTS 请求: model=%s voice=%s text_len=%s",
        model,
        voice,
        len(t),
    )
    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
        r = await client.post(multimodal_generation_url, json=payload, headers=headers)

    text_body = r.text
    if r.status_code >= 400:
        raise BailianTtsError(f"TTS HTTP {r.status_code}: {text_body[:1200]}")
    try:
        data = r.json()
    except json.JSONDecodeError as e:
        raise BailianTtsError(f"TTS 响应非 JSON: {text_body[:800]}") from e

    sc = data.get("status_code")
    if sc is not None and int(sc) != 200:
        raise BailianTtsError(
            f"TTS 业务错误 status_code={sc} code={data.get('code')} message={data.get('message')}",
            data,
        )
    err_code = data.get("code")
    if err_code:
        raise BailianTtsError(
            f"TTS 业务错误 code={err_code} message={data.get('message')}",
            data,
        )

    output = data.get("output")
    if not isinstance(output, dict):
        raise BailianTtsError("TTS 响应缺少 output 对象", data)

    url, b64 = _first_audio_payload(output)
    if b64:
        try:
            return base64.b64decode(b64), data
        except Exception as e:
            raise BailianTtsError("TTS 返回的 Base64 音频无法解码", data) from e

    if url:
        log.info("百炼 TTS 拉取音频 URL …")
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(120.0),
            follow_redirects=True,
        ) as dl:
            ar = await dl.get(url)
        if ar.status_code >= 400:
            raise BailianTtsError(f"下载 TTS 音频失败 HTTP {ar.status_code}", data)
        return ar.content, data

    raise BailianTtsError("TTS 响应中无音频 url 或 data", data)
