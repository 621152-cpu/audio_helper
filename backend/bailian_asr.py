"""百炼 Qwen-ASR（OpenAI 兼容 Chat Completions）纯 HTTP 调用。"""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx

from proxy_util import clear_proxy_env


def mime_for_suffix(suffix: str) -> str:
    s = suffix.lower()
    return {
        ".webm": "audio/webm",
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".ogg": "audio/ogg",
        ".opus": "audio/opus",
    }.get(s, "application/octet-stream")


def _extract_transcript(data: dict[str, Any]) -> str:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    msg = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(msg, dict):
        return ""
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                t = item.get("text")
                if isinstance(t, str):
                    parts.append(t)
        return "".join(parts)
    return ""


class BailianAsrError(Exception):
    def __init__(self, status_code: int, body: str):
        self.status_code = status_code
        self.body = body
        super().__init__(f"DashScope ASR HTTP {status_code}: {body[:500]}")


async def transcribe_qwen_asr_flash(
    *,
    api_key: str,
    chat_completions_url: str,
    model: str,
    audio_bytes: bytes,
    audio_mime: str,
    enable_itn: bool,
) -> tuple[str, dict[str, Any]]:
    """
    返回 (识别文本, 百炼完整 JSON 响应)。
    """
    clear_proxy_env()
    b64 = base64.b64encode(audio_bytes).decode("ascii")
    data_uri = f"data:{audio_mime};base64,{b64}"
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_audio",
                        "input_audio": {"data": data_uri},
                    }
                ],
            }
        ],
        "stream": False,
        "asr_options": {"enable_itn": enable_itn},
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
        r = await client.post(chat_completions_url, json=payload, headers=headers)
    text_body = r.text
    if r.status_code >= 400:
        raise BailianAsrError(r.status_code, text_body)
    try:
        data = r.json()
    except json.JSONDecodeError as e:
        raise BailianAsrError(r.status_code, text_body) from e
    transcript = _extract_transcript(data)
    return transcript, data
