import asyncio
import json
import logging
import uuid
from pathlib import Path

import httpx
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware

from amap_geocode import AmapGeocodeError, geocode_v3_resilient
from bailian_asr import BailianAsrError, mime_for_suffix, transcribe_qwen_asr_flash
from bailian_tts import BailianTtsError, synthesize_qwen_tts
from deepseek_extract import DeepseekApiError, extract_two_addresses
from deepseek_narration import narrate_meeting_geocodes
from logutil import setup_logging
from settings import get_settings

setup_logging()
log = logging.getLogger("audio_helper.api")

settings = get_settings()

app = FastAPI(title="audio-helper")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_ALLOWED_SUFFIX = {".webm", ".wav", ".mp3", ".m4a", ".mp4", ".ogg", ".opus", ".bin"}
_TTS_AUDIO_SUFFIX = "_tts.wav"


def _storage_stem_ok(stem: str) -> bool:
    return len(stem) == 32 and all(c in "0123456789abcdef" for c in stem.lower())


def _write_mcp_trace_json_files(
    storage: Path,
    stem: str,
    mcp_trace: list[dict],
) -> list[str]:
    """每次成功或失败的 geocode HTTP 各一条记录，命名为 {stem}_MCP01.json …"""
    names: list[str] = []
    for i, record in enumerate(mcp_trace, start=1):
        mcp_name = f"{stem}_MCP{i:02d}.json"
        wrapped = {
            "sequence": i,
            "session_stem": stem,
            "mcp_communication_record": record,
        }
        (storage / mcp_name).write_text(
            json.dumps(wrapped, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        names.append(mcp_name)
    return names


@app.post("/api/meeting")
async def meeting(audio: UploadFile = File(...)):
    raw = await audio.read()
    if not raw:
        raise HTTPException(status_code=400, detail="empty audio")

    suffix = Path(audio.filename or "").suffix.lower()
    if suffix not in _ALLOWED_SUFFIX:
        suffix = ".bin"

    stem = uuid.uuid4().hex
    name = f"{stem}{suffix}"
    storage = settings.storage_path
    storage.mkdir(parents=True, exist_ok=True)
    dest = storage / name
    dest.write_bytes(raw)
    log.info(
        "节点[upload] stem=%s file=%s size=%s content_type=%s",
        stem,
        name,
        len(raw),
        audio.content_type,
    )

    if not settings.dashscope_api_key.strip():
        raise HTTPException(
            status_code=503,
            detail="未配置 DASHSCOPE_API_KEY，请在 backend/.env 中填写百炼 API Key",
        )

    mime = mime_for_suffix(suffix)
    if audio.content_type and "/" in audio.content_type:
        mime = audio.content_type.split(";")[0].strip()

    try:
        transcript, asr_raw = await transcribe_qwen_asr_flash(
            api_key=settings.dashscope_api_key.strip(),
            chat_completions_url=settings.dashscope_chat_completions_url.strip(),
            model=settings.dashscope_asr_model.strip(),
            audio_bytes=raw,
            audio_mime=mime,
            enable_itn=settings.dashscope_asr_enable_itn,
        )
    except BailianAsrError as e:
        log.exception("节点[asr] 失败 stem=%s", stem)
        raise HTTPException(
            status_code=502,
            detail=f"百炼 ASR 调用失败: {e.body[:2000]}",
        ) from e

    log.info("节点[asr] 成功 stem=%s transcript_len=%s", stem, len(transcript))
    log.debug("节点[asr] transcript: %s", transcript[:800])

    asr_filename = f"{stem}_asr.json"
    asr_path = storage / asr_filename
    asr_record = {
        "audio_file": name,
        "mime": mime,
        "model": settings.dashscope_asr_model,
        "transcript": transcript,
        "dashscope_response": asr_raw,
    }
    asr_path.write_text(
        json.dumps(asr_record, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if not settings.deepseek_api_key.strip():
        raise HTTPException(
            status_code=503,
            detail="未配置 DEEPSEEK_API_KEY，请在 backend/.env 中填写",
        )

    try:
        slots, deepseek_raw = await extract_two_addresses(
            api_key=settings.deepseek_api_key.strip(),
            chat_completions_url=settings.deepseek_chat_completions_url.strip(),
            model=settings.deepseek_model.strip(),
            user_transcript=transcript,
        )
    except DeepseekApiError as e:
        log.exception("节点[deepseek.slots] 失败 stem=%s", stem)
        raise HTTPException(
            status_code=502,
            detail=f"DeepSeek 槽位抽取失败: {e.body[:2000]}",
        ) from e

    slots_filename = f"{stem}_slots.json"
    slots_path = storage / slots_filename
    slots_path.write_text(
        json.dumps(
            {"slots": slots, "deepseek_response": deepseek_raw},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    log.info("节点[deepseek.slots] 已写入 %s", slots_filename)

    if not settings.amap_web_key.strip():
        raise HTTPException(
            status_code=503,
            detail="未配置 AMAP_WEB_KEY（高德 Web 服务 Key），请在 backend/.env 中填写",
        )

    city = slots.get("city") or None
    city_norm = (city or "").strip() or None
    mcp_trace: list[dict] = []
    try:
        geo_a = await geocode_v3_resilient(
            key=settings.amap_web_key.strip(),
            geocode_url=settings.amap_geocode_url.strip(),
            address=slots["address_a"],
            city=city_norm,
            mcp_trace=mcp_trace,
            mcp_leg="address_a",
        )
        # 两点连查时避免与上一段 geocode 重试挤在同一秒内触发 Web 服务 QPS
        await asyncio.sleep(0.25)
        geo_b = await geocode_v3_resilient(
            key=settings.amap_web_key.strip(),
            geocode_url=settings.amap_geocode_url.strip(),
            address=slots["address_b"],
            city=city_norm,
            mcp_trace=mcp_trace,
            mcp_leg="address_b",
        )
    except AmapGeocodeError as e:
        if mcp_trace:
            written = _write_mcp_trace_json_files(storage, stem, mcp_trace)
            log.info("节点[mcp.trace] 失败前已写入 %s: %s", len(written), written)
        log.exception("节点[amap.geocode] 失败 stem=%s", stem)
        hint = (
            " 排查：1) 控制台 Key 须为「Web服务」类型；2) 地址尽量为「省市区+街道/地标」结构；"
            "3) ENGINE_RESPONSE_DATA_ERROR 可查配额/白名单或提工单；"
            "4) CUQPS_HAS_EXCEEDED_THE_LIMIT 为并发/秒请求过高，已自动退避重试，仍失败请降低调用频率或升级配额。"
        )
        raise HTTPException(
            status_code=502,
            detail=f"高德地理编码失败: {e!s}.{hint}",
        ) from e
    except httpx.HTTPError as e:
        if mcp_trace:
            written = _write_mcp_trace_json_files(storage, stem, mcp_trace)
            log.info("节点[mcp.trace] HTTP 异常前已写入 %s: %s", len(written), written)
        log.exception("节点[amap.geocode] HTTP 异常 stem=%s", stem)
        raise HTTPException(status_code=502, detail=f"高德请求异常: {e!s}") from e

    amap_filename = f"{stem}_amap.json"
    amap_record = {
        "slots": slots,
        "geocode_address_a": geo_a,
        "geocode_address_b": geo_b,
    }
    (storage / amap_filename).write_text(
        json.dumps(amap_record, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    log.info("节点[amap.geocode] 已写入 %s", amap_filename)

    mcp_json_files = _write_mcp_trace_json_files(storage, stem, mcp_trace)
    if mcp_json_files:
        log.info("节点[mcp.trace] 已写入 %s 个文件: %s", len(mcp_json_files), mcp_json_files)

    try:
        narration, narration_deepseek_raw = await narrate_meeting_geocodes(
            api_key=settings.deepseek_api_key.strip(),
            chat_completions_url=settings.deepseek_chat_completions_url.strip(),
            model=settings.deepseek_model.strip(),
            user_transcript=transcript,
            slots=slots,
            geocode_address_a=geo_a,
            geocode_address_b=geo_b,
        )
    except DeepseekApiError as e:
        log.exception("节点[deepseek.narration] 失败 stem=%s", stem)
        raise HTTPException(
            status_code=502,
            detail=f"DeepSeek 整合播报文案失败: {e.body[:2000]}",
        ) from e

    narration_filename = f"{stem}_narration.json"
    (storage / narration_filename).write_text(
        json.dumps(
            {
                "narration": narration,
                "deepseek_response": narration_deepseek_raw,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    log.info("节点[deepseek.narration] 已写入 %s", narration_filename)

    try:
        tts_bytes, tts_raw = await synthesize_qwen_tts(
            api_key=settings.dashscope_api_key.strip(),
            multimodal_generation_url=settings.dashscope_multimodal_generation_url.strip(),
            model=settings.dashscope_tts_model.strip(),
            text=narration,
            voice=settings.dashscope_tts_voice.strip(),
            language_type=settings.dashscope_tts_language_type.strip(),
        )
    except BailianTtsError as e:
        log.exception("节点[bailian.tts] 失败 stem=%s", stem)
        raise HTTPException(
            status_code=502,
            detail=f"百炼 TTS 调用失败: {e!s}",
        ) from e
    except httpx.HTTPError as e:
        log.exception("节点[bailian.tts] HTTP 异常 stem=%s", stem)
        raise HTTPException(status_code=502, detail=f"TTS 下载音频异常: {e!s}") from e

    tts_filename = f"{stem}{_TTS_AUDIO_SUFFIX}"
    (storage / tts_filename).write_bytes(tts_bytes)

    tts_meta_name = f"{stem}_tts.json"
    (storage / tts_meta_name).write_text(
        json.dumps(
            {
                "narration": narration,
                "audio_file": tts_filename,
                "dashscope_response": tts_raw,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    log.info(
        "节点[bailian.tts] 已写入 %s bytes=%s",
        tts_filename,
        len(tts_bytes),
    )

    return {
        "stem": stem,
        "saved": True,
        "filename": name,
        "size": len(raw),
        "content_type": audio.content_type,
        "asr_file": asr_filename,
        "transcript": transcript,
        "slots_file": slots_filename,
        "slots": slots,
        "amap_file": amap_filename,
        "mcp_json_files": mcp_json_files,
        "amap_geocode": {
            "address_a": geo_a,
            "address_b": geo_b,
        },
        "narration": narration,
        "narration_file": narration_filename,
        "tts_file": tts_filename,
        "tts_meta_file": tts_meta_name,
        "tts_audio_url_path": f"/api/meeting/{stem}/tts",
    }


@app.get("/api/health")
async def health():
    return {"ok": True}


@app.get("/api/meeting/{stem}/tts")
async def meeting_tts_audio(stem: str):
    """下载本次会面流程生成的 TTS 音频（wav）。"""
    if not _storage_stem_ok(stem):
        raise HTTPException(status_code=400, detail="invalid stem")
    path = settings.storage_path / f"{stem}{_TTS_AUDIO_SUFFIX}"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="tts audio not found")
    return FileResponse(
        path,
        media_type="audio/wav",
        filename=f"{stem}{_TTS_AUDIO_SUFFIX}",
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=settings.app_host, port=settings.app_port)
