"""高德开放平台 Web 服务 API：地理编码（与 MCP「地理编码」工具入参一致：address + 可选 city）。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
import httpx

from proxy_util import clear_proxy_env

log = logging.getLogger(__name__)


class AmapGeocodeError(Exception):
    def __init__(self, message: str, raw: dict[str, Any] | None = None):
        self.raw = raw
        super().__init__(message)


def _fmt_amap_err(raw: dict[str, Any] | None) -> str:
    if not raw:
        return ""
    parts = [
        str(raw.get("info", "")),
        str(raw.get("infocode", "")),
    ]
    return " ".join(p for p in parts if p and p != "None")


def _is_amap_qps_error(raw: dict[str, Any] | None) -> bool:
    if not raw:
        return False
    if str(raw.get("infocode", "")) == "10021":
        return True
    info = str(raw.get("info", ""))
    return "CUQPS" in info


def _trace_params_for_mcp(params: dict[str, str]) -> dict[str, str]:
    """写入 MCP 轨迹文件时对 key 脱敏。"""
    out = dict(params)
    if out.get("key"):
        out["key"] = "(redacted)"
    return out


async def geocode_v3(
    *,
    key: str,
    geocode_url: str,
    address: str,
    city: str | None = None,
    mcp_trace: list[dict[str, Any]] | None = None,
    mcp_leg: str | None = None,
) -> dict[str, Any]:
    """
    调用 v3/geocode/geo。返回高德 JSON 整包，成功时 status=="1"。
    mcp_trace：若传入列表，则追加本次 HTTP 往返记录（与 MCP 地理编码工具语义对齐，便于存档）。
    """
    clear_proxy_env()
    params: dict[str, str] = {
        "key": key,
        "address": address,
        "output": "JSON",
    }
    if city:
        params["city"] = city

    # GET 查询字符串由 httpx 处理中文编码
    log.info(
        "高德地理编码请求: address=%r city=%r",
        address[:300],
        (city or "")[:80],
    )
    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as client:
        r = await client.get(geocode_url, params=params)
    r.raise_for_status()
    data = r.json()
    if mcp_trace is not None:
        mcp_trace.append(
            {
                "kind": "amap_geocode_web",
                "note": (
                    "直连高德开放平台 Web 地理编码 v3/geocode/geo，"
                    "入参语义与高德 MCP Server「地理编码」一致；非 MCP JSON-RPC over stdio。"
                ),
                "leg": mcp_leg,
                "http_status": r.status_code,
                "request": {
                    "method": "GET",
                    "url": geocode_url,
                    "query": _trace_params_for_mcp(params),
                },
                "response": data,
            }
        )
    status = str(data.get("status", ""))
    info = str(data.get("info", ""))
    count = data.get("count", "")
    log.info(
        "高德地理编码响应: status=%s info=%s count=%s",
        status,
        info,
        count,
    )
    if status != "1":
        log.warning("高德地理编码未成功: %s", data)
        raise AmapGeocodeError(
            f"geocode failed: {_fmt_amap_err(data) or info}",
            data,
        )

    geocodes = data.get("geocodes")
    if isinstance(geocodes, list) and geocodes:
        loc = geocodes[0].get("location")
        log.info("高德首条 location=%s formatted=%r", loc, geocodes[0].get("formatted_address", "")[:200])
    else:
        log.warning("高德未返回 geocodes 列表")

    return data


async def geocode_v3_resilient(
    *,
    key: str,
    geocode_url: str,
    address: str,
    city: str | None = None,
    mcp_trace: list[dict[str, Any]] | None = None,
    mcp_leg: str | None = None,
) -> dict[str, Any]:
    """
    带重试的地理编码：先按 (address, city) 请求；失败则去掉 city 再试；
    仍失败则将 city 前缀拼到 address 上再试（避免 city 与 address 约束冲突）。
    """
    addr = (address or "").strip()
    if not addr:
        raise AmapGeocodeError(
            "address 为空，无法地理编码（请检查 ASR/DeepSeek 槽位）",
            None,
        )

    c = (city or "").strip() or None

    trials: list[tuple[str, str | None]] = [(addr, c)]
    if c:
        trials.append((addr, None))
        if not addr.startswith(c):
            trials.append((f"{c}{addr}", None))

    last_exc: AmapGeocodeError | None = None
    max_qps_retries = 5

    for a, cy in trials:
        qps_attempt = 0
        while True:
            try:
                return await geocode_v3(
                    key=key,
                    geocode_url=geocode_url,
                    address=a,
                    city=cy,
                    mcp_trace=mcp_trace,
                    mcp_leg=mcp_leg,
                )
            except AmapGeocodeError as e:
                last_exc = e
                if _is_amap_qps_error(e.raw) and qps_attempt < max_qps_retries:
                    delay = min(3.0, 0.35 * (2**qps_attempt))
                    qps_attempt += 1
                    log.warning(
                        "高德 QPS 限流，%.2fs 后重试同一查询 %(attempt)d/%(max)d: %s",
                        delay,
                        qps_attempt,
                        max_qps_retries,
                        e,
                    )
                    await asyncio.sleep(delay)
                    continue
                log.warning(
                    "高德地理编码将重试: address=%r city=%r err=%s",
                    a[:120],
                    cy,
                    e,
                )
                break

    assert last_exc is not None
    raise last_exc
