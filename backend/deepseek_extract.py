"""DeepSeek Chat Completions（OpenAI 兼容）HTTP：从转写文本抽取双地址槽位。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from proxy_util import clear_proxy_env

log = logging.getLogger(__name__)

SLOT_SYSTEM = """你是一个地址与位置信息抽取助手。用户用口语描述自己和另一位朋友各自在哪里、约在什么地方见面等。
请从用户输入中抽取两个适合交给「地图地理编码」使用的地址描述（中文），尽量包含城市、区县或明确地标，便于引擎解析。

只输出一个 JSON 对象（不要 markdown、不要代码块），字段：
- "address_a": 字符串，通常对应说话人自己/第一人的位置或出发地描述
- "address_b": 字符串，通常对应朋友/第二人的位置或出发地描述
- "city": 字符串，若可推断两人所在或约定的共同城市则填写，否则写空字符串 ""

地理编码引擎要求地址尽量「结构化」：优先写成「省+市+区+道路/门牌或知名地标」形式（例：北京市朝阳区阜通东大街6号），避免仅输出「那边」「地铁口」等无法独立解析的短语；若缺省则用口语中能还原出的最具体地名。

若某一方位置在原文中完全未提及，该字段仍给出合理的最短占位（如“未说明”）并尽量结合上下文城市。"""


class DeepseekApiError(Exception):
    def __init__(self, status_code: int, body: str):
        self.status_code = status_code
        self.body = body
        super().__init__(f"DeepSeek HTTP {status_code}: {body[:800]}")


def _strip_json_fence(text: str) -> str:
    t = text.strip()
    m = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```$", t, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return t


def message_content(data: dict[str, Any]) -> str:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    msg = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(msg, dict):
        return ""
    c = msg.get("content")
    return c if isinstance(c, str) else ""


async def extract_two_addresses(
    *,
    api_key: str,
    chat_completions_url: str,
    model: str,
    user_transcript: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    返回 (槽位 dict: address_a, address_b, city, DeepSeek 原始 JSON 响应)。
    """
    clear_proxy_env()
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": SLOT_SYSTEM},
            {
                "role": "user",
                "content": f"用户口述转写如下，请抽取 JSON：\n{user_transcript}",
            },
        ],
        "stream": False,
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    log.info(
        "DeepSeek 请求: model=%s url=%s transcript_len=%s",
        model,
        chat_completions_url,
        len(user_transcript),
    )
    log.debug("DeepSeek 转写预览: %s", user_transcript[:500])

    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
        r = await client.post(chat_completions_url, json=payload, headers=headers)
    text_body = r.text
    if r.status_code >= 400:
        log.error("DeepSeek HTTP 错误: %s %s", r.status_code, text_body[:2000])
        raise DeepseekApiError(r.status_code, text_body)
    try:
        raw = r.json()
    except json.JSONDecodeError as e:
        log.error("DeepSeek 响应非 JSON: %s", text_body[:2000])
        raise DeepseekApiError(r.status_code, text_body) from e

    content = message_content(raw)
    log.info(
        "DeepSeek 响应: finish_reason=%s content_len=%s",
        (raw.get("choices") or [{}])[0].get("finish_reason"),
        len(content),
    )
    log.debug("DeepSeek content 预览: %s", content[:2000])

    try:
        slots = json.loads(_strip_json_fence(content))
    except json.JSONDecodeError as e:
        log.error("DeepSeek JSON 解析失败: %s", content[:2000])
        raise DeepseekApiError(500, "模型返回不是合法 JSON") from e

    if not isinstance(slots, dict):
        raise DeepseekApiError(500, "模型 JSON 不是对象")

    normalized = {
        "address_a": str(slots.get("address_a", "")).strip(),
        "address_b": str(slots.get("address_b", "")).strip(),
        "city": str(slots.get("city", "")).strip(),
    }
    log.info(
        "槽位抽取结果: address_a=%r address_b=%r city=%r",
        normalized["address_a"][:200],
        normalized["address_b"][:200],
        normalized["city"][:80],
    )
    return normalized, raw
