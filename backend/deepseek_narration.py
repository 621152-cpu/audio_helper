"""DeepSeek Chat Completions：将高德地理编码结果与槽位整合为适合 TTS 播报的口语稿。"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from deepseek_extract import DeepseekApiError, message_content
from proxy_util import clear_proxy_env

log = logging.getLogger(__name__)

NARRATION_SYSTEM = """你是「会面地点」语音助手。你会收到 JSON：转写、槽位、两地 geocode 摘要，以及可选的「坐标中点提示」（便于推断中间一带）。

请写成**一段**简体中文口语播报稿（约 120～280 ASR 友好短句），结构必须包含：

1) **先**用一两句说清两人一侧别对应哪里（优先 geocode 的 formatted_address / 省市区；定位失败则说明信息不足、勿编造细节）。
2) **核心结论（必须有）**：给出**一个具体可去的集合地点**——要写出真实可查的中文地名（例如：某某地铁站某口外广场、某某商场北门、某某公园正门、两条路交口处的地标建筑名等），不要用「我帮您规划」「打开导航」「稍后推荐」等空话代替结论。
3) **一句理由**：说明为何选这里（例如大致在两地中间、地铁换乘方便、好找、离两人都相对近）；若用户转写里已提到想去的场所，优先采纳。
4) 若只能定位到市/区、没有街道，则在**该市/区内**仍要给出**最具体的一层建议**（如「建议约在火车站西广场地面层碰头」或「XX 商圈中心广场」），并说明因地址较粗仅供参考、可再细化。

禁止：JSON、markdown、编号列表、英文标题；禁止朗读经纬度数字；不要自称只会导航而不给地名。"""


def _parse_lng_lat(loc: str | None) -> tuple[float, float] | None:
    if not loc or not isinstance(loc, str) or "," not in loc:
        return None
    parts = [p.strip() for p in loc.split(",")]
    if len(parts) != 2:
        return None
    try:
        lng, lat = float(parts[0]), float(parts[1])
    except ValueError:
        return None
    return lng, lat


def _meet_hint_from_geocodes(
    geocode_address_a: dict[str, Any],
    geocode_address_b: dict[str, Any],
) -> str | None:
    """两侧均有坐标时给出中点，供模型推断「中间一带」集合建议（不暴露精确数字朗读）。"""
    ga = _geocode_digest(geocode_address_a)
    gb = _geocode_digest(geocode_address_b)
    pa = _parse_lng_lat(ga.get("location") if isinstance(ga.get("location"), str) else None)
    pb = _parse_lng_lat(gb.get("location") if isinstance(gb.get("location"), str) else None)
    if not pa or not pb:
        return None
    mlng = (pa[0] + pb[0]) / 2
    mlat = (pa[1] + pb[1]) / 2
    city_a = ga.get("city") or ""
    city_b = gb.get("city") or ""
    return (
        "两地直线中点约在 "
        f"经度 {mlng:.4f}、纬度 {mlat:.4f} 附近（仅供你选中间交通便利处作集合点，"
        "勿在播报中读出数字）；涉及城市："
        f"{city_a or '—'} / {city_b or '—'}"
    )


def _geocode_digest(raw: dict[str, Any]) -> dict[str, Any]:
    """压缩高德 geocode/geo 整包，减轻 DeepSeek 上下文长度。"""
    geocodes = raw.get("geocodes")
    if not isinstance(geocodes, list) or not geocodes:
        return {
            "status": raw.get("status"),
            "info": raw.get("info"),
            "geocodes": [],
        }
    g0 = geocodes[0] if isinstance(geocodes[0], dict) else {}
    return {
        "status": raw.get("status"),
        "formatted_address": g0.get("formatted_address"),
        "location": g0.get("location"),
        "level": g0.get("level"),
        "province": g0.get("province"),
        "city": g0.get("city"),
        "district": g0.get("district"),
        "street": g0.get("street"),
        "number": g0.get("number"),
    }


async def narrate_meeting_geocodes(
    *,
    api_key: str,
    chat_completions_url: str,
    model: str,
    user_transcript: str,
    slots: dict[str, Any],
    geocode_address_a: dict[str, Any],
    geocode_address_b: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """
    根据转写、槽位与两段高德结果生成播报文案。返回 (口语稿, DeepSeek 原始 JSON)。
    """
    clear_proxy_env()
    meet_hint = _meet_hint_from_geocodes(geocode_address_a, geocode_address_b)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": NARRATION_SYSTEM},
            {
                "role": "user",
                "content": (
                    "请根据下列信息生成播报稿（纯中文正文）：\n"
                    + json.dumps(
                        {
                            "transcript": user_transcript,
                            "slots": slots,
                            "geocode_digest_a": _geocode_digest(geocode_address_a),
                            "geocode_digest_b": _geocode_digest(geocode_address_b),
                            "midpoint_hint_for_model": meet_hint,
                        },
                        ensure_ascii=False,
                    )
                ),
            },
        ],
        "stream": False,
        "temperature": 0.35,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    log.info(
        "DeepSeek 整合播报请求: model=%s transcript_len=%s",
        model,
        len(user_transcript),
    )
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

    narration = message_content(raw).strip()
    if not narration:
        log.error("DeepSeek 未返回正文: %s", text_body[:2000])
        raise DeepseekApiError(500, "模型未返回可用于 TTS 的文本")
    log.info("DeepSeek 整合播报完成: narration_len=%s", len(narration))
    log.debug("播报预览: %s", narration[:500])
    return narration, raw
