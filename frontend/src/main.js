/**
 * 开发模式：`npm run dev` 时请求 `/api/*` 由 Vite 代理到 http://localhost:8000/api/*
 * 生产静态部署：可设环境变量 VITE_API_ORIGIN=http://localhost:8000（需后端 CORS）
 */
function apiOrigin() {
  const o = import.meta.env.VITE_API_ORIGIN;
  if (typeof o === 'string' && o.trim().length > 0) {
    return o.replace(/\/$/, '');
  }
  return '';
}

const API_PATH = apiOrigin()
  ? `${apiOrigin()}/api/meeting`
  : '/api/meeting';

const btnRecord = document.getElementById('btn-record');
const btnStop = document.getElementById('btn-stop');
const statusEl = document.getElementById('status');
const errorEl = document.getElementById('error');
const replyAudio = document.getElementById('reply-audio');
const narrationBlock = document.getElementById('narration-block');
const narrationText = document.getElementById('narration-text');

/** @type {MediaRecorder | null} */
let mediaRecorder = null;
/** @type {MediaStream | null} */
let activeStream = null;
/** @type {BlobPart[]} */
let chunks = [];

function setStatus(text) {
  statusEl.textContent = text;
}

function showError(message) {
  if (!message) {
    errorEl.hidden = true;
    errorEl.textContent = '';
    return;
  }
  errorEl.hidden = false;
  errorEl.textContent = message;
}

/**
 * @param {string} pathOrUrl `/api/meeting/.../tts` 或绝对地址
 */
function resolveMediaUrl(pathOrUrl) {
  if (!pathOrUrl) return '';
  if (/^https?:\/\//i.test(pathOrUrl)) return pathOrUrl;
  const origin = apiOrigin();
  if (origin) return `${origin}${pathOrUrl.startsWith('/') ? pathOrUrl : `/${pathOrUrl}`}`;
  return pathOrUrl.startsWith('/') ? pathOrUrl : `/${pathOrUrl}`;
}

/** 释放上一轮 blob: URL，避免泄漏 */
function setReplyAudioUrl(url) {
  const prev = replyAudio.src;
  if (prev.startsWith('blob:')) URL.revokeObjectURL(prev);
  replyAudio.src = url;
}

/**
 * @param {string} audioUrl
 * @returns {Promise<boolean>} 是否已尝试播放
 */
async function playReplyAudio(audioUrl) {
  if (!audioUrl) return false;
  setReplyAudioUrl(audioUrl);
  try {
    await replyAudio.play();
    return true;
  } catch {
    return false;
  }
}

function pickMimeType() {
  const candidates = [
    'audio/webm;codecs=opus',
    'audio/webm',
    'audio/mp4',
  ];
  for (const t of candidates) {
    if (MediaRecorder.isTypeSupported(t)) return t;
  }
  return '';
}

async function startRecording() {
  showError('');
  if (narrationBlock) narrationBlock.hidden = true;
  if (narrationText) narrationText.textContent = '';
  activeStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const mimeType = pickMimeType();
  chunks = [];
  mediaRecorder = mimeType
    ? new MediaRecorder(activeStream, { mimeType })
    : new MediaRecorder(activeStream);

  mediaRecorder.ondataavailable = (e) => {
    if (e.data.size > 0) chunks.push(e.data);
  };

  mediaRecorder.start();
  btnRecord.disabled = true;
  btnStop.disabled = false;
  setStatus(mimeType ? `录音中（${mimeType.split(';')[0]}）` : '录音中');
}

/**
 * 在 MediaRecorder `stop` 之后再组装 Blob，避免漏掉最后一帧。
 */
function stopRecorderAndGetBlob() {
  return new Promise((resolve, reject) => {
    if (!mediaRecorder || mediaRecorder.state === 'inactive') {
      reject(new Error('没有正在进行的录音'));
      return;
    }
    const mr = mediaRecorder;
    mr.addEventListener(
      'stop',
      () => {
        if (activeStream) {
          activeStream.getTracks().forEach((t) => t.stop());
          activeStream = null;
        }
        mediaRecorder = null;
        const blobType = chunks[0]?.type || pickMimeType() || 'audio/webm';
        const blob = new Blob(chunks, { type: blobType });
        chunks = [];
        resolve(blob);
      },
      { once: true },
    );
    mr.stop();
  });
}

async function submitRecording(blob) {
  if (blob.size === 0) {
    setStatus('没有录到音频，请重试');
    btnRecord.disabled = false;
    btnStop.disabled = true;
    return;
  }

  const blobType = blob.type || 'audio/webm';
  const ext = blobType.includes('webm')
    ? 'webm'
    : blobType.includes('mp4')
      ? 'm4a'
      : 'bin';
  const form = new FormData();
  form.append('audio', blob, `recording.${ext}`);

  setStatus('正在上传并等待服务端…');
  btnRecord.disabled = true;
  btnStop.disabled = true;

  try {
    const res = await fetch(API_PATH, {
      method: 'POST',
      body: form,
    });

    const ct = res.headers.get('content-type') || '';

    if (!res.ok) {
      const text = await res.text().catch(() => '');
      throw new Error(text || `请求失败 (${res.status})`);
    }

    if (ct.startsWith('audio/')) {
      const audioBlob = await res.blob();
      const url = URL.createObjectURL(audioBlob);
      setReplyAudioUrl(url);
      await playReplyAudio(url);
      setStatus('已收到语音回复');
    } else if (ct.includes('application/json')) {
      const data = await res.json();
      const b64 = data.audio_base64 ?? data.audioBase64;
      const format = data.format || data.mime_type || 'audio/mpeg';
      if (b64) {
        const bin = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
        const audioBlob = new Blob([bin], { type: format });
        const url = URL.createObjectURL(audioBlob);
        setReplyAudioUrl(url);
        await playReplyAudio(url);
        setStatus('已收到语音回复');
      } else if (data.saved) {
        const fn = data.filename ? `（${data.filename}）` : '';
        const tx = data.transcript ? ` 识别：${data.transcript}` : '';
        const sl = data.slots
          ? ` 地址A：${data.slots.address_a || '—'}；地址B：${data.slots.address_b || '—'}`
          : '';

        const path =
          typeof data.tts_audio_url_path === 'string'
            ? data.tts_audio_url_path
            : typeof data.stem === 'string'
              ? `/api/meeting/${data.stem}/tts`
              : '';
        const ttsUrl = resolveMediaUrl(path);

        if (typeof data.narration === 'string' && data.narration.trim()) {
          if (narrationText) narrationText.textContent = data.narration.trim();
          if (narrationBlock) narrationBlock.hidden = false;
        } else {
          if (narrationText) narrationText.textContent = '';
          if (narrationBlock) narrationBlock.hidden = true;
        }

        if (ttsUrl) {
          setStatus(`正在加载语音回复… ${fn}`.trim());
          const played = await playReplyAudio(ttsUrl);
          setStatus(
            played
              ? `解析完成，已开始播放语音回复 ${fn}${tx}${sl}`.trim()
              : `解析完成；语音已载入，请点击下方播放器播放（若浏览器拦截自动播放） ${fn}${tx}${sl}`.trim(),
          );
        } else {
          setStatus(`录音已保存并完成解析 ${fn}${tx}${sl}`.trim());
        }
      } else {
        setStatus('服务端返回了 JSON，但没有可播放的音频字段');
      }
    } else {
      setStatus('未知响应类型，请在后端返回 audio/* 或 JSON（含 audio_base64）');
    }
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    showError(msg);
    setStatus('出错了');
  } finally {
    btnRecord.disabled = false;
    btnStop.disabled = true;
  }
}

btnRecord.addEventListener('click', () => {
  startRecording().catch((e) => {
    const msg = e instanceof Error ? e.message : String(e);
    showError(msg);
    setStatus('无法开始录音');
    btnRecord.disabled = false;
    btnStop.disabled = true;
  });
});

btnStop.addEventListener('click', async () => {
  try {
    const blob = await stopRecorderAndGetBlob();
    await submitRecording(blob);
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    showError(msg);
    setStatus('无法完成录音');
    if (activeStream) {
      activeStream.getTracks().forEach((t) => t.stop());
      activeStream = null;
    }
    mediaRecorder = null;
    chunks = [];
    btnRecord.disabled = false;
    btnStop.disabled = true;
  }
});
