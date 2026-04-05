# DeepSeek API 开发规范整理（HTTP，与本项目相关）

> 依据 [DeepSeek API 官方文档](https://api-docs.deepseek.com/) 整理；变更以官方为准。

## 1. 协议形态

- **OpenAI 兼容**：请求/响应形态与 OpenAI Chat Completions 相近，可用同一套字段组织对话。
- **不使用官方 SDK**：本项目用 **HTTP + JSON**（`httpx`）直接调用。

## 2. 鉴权与接入点

| 项目 | 说明 |
|------|------|
| base_url | `https://api.deepseek.com`（也可用 `https://api.deepseek.com/v1`，其中 **`v1` 与模型版本无关**，仅为兼容路径） |
| 本项目默认完整 URL | `POST https://api.deepseek.com/chat/completions` |
| Header | `Authorization: Bearer <API_KEY>` |
| Header | `Content-Type: application/json` |
| API Key | 在 [平台](https://platform.deepseek.com/api_keys) 申请 |

## 3. Chat Completions 请求要点

| 字段 | 说明 |
|------|------|
| `model` | 常用：`deepseek-chat`（非思考模式）、`deepseek-reasoner`（思考模式）；对应 DeepSeek-V3.2，128K 上下文 |
| `messages` | OpenAI 风格多轮：`role` 为 `system` / `user` / `assistant`，`content` 为文本 |
| `stream` | `true` 为流式（SSE）；本项目非流式使用 `false` |
| `temperature` / `max_tokens` 等 | 与 OpenAI 文档语义一致，按需选用 |
| `response_format` | 设置为 `{"type": "json_object"}` 时，**须在提示中明确要求输出 JSON**（官方与 OpenAI 一致约定） |

### 最小 curl 示例

```bash
curl https://api.deepseek.com/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${DEEPSEEK_API_KEY}" \
  -d '{
    "model": "deepseek-chat",
    "messages": [
      {"role": "system", "content": "You are a helpful assistant."},
      {"role": "user", "content": "Hello!"}
    ],
    "stream": false
  }'
```

## 4. 响应要点（非流式）

- 结果通常在 `choices[0].message.content`（字符串）。
- 另含 `usage`、`id`、`model` 等字段，便于计费与排错。

## 5. 与本仓库的对应关系

| `backend/.env` | 用途 |
|----------------|------|
| `DEEPSEEK_API_KEY` | Bearer Token |
| `DEEPSEEK_CHAT_COMPLETIONS_URL` | 默认 `https://api.deepseek.com/chat/completions` |
| `DEEPSEEK_MODEL` | 默认 `deepseek-chat` |

- 外呼前会 **清除进程内代理相关环境变量**（见 `proxy_util.py`），与百炼请求一致。

## 6. 参考链接

- [Your First API Call](https://api-docs.deepseek.com/)
- [平台 API Keys](https://platform.deepseek.com/api_keys)
