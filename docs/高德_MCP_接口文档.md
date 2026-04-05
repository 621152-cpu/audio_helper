# 高德地图 MCP 与 Web 服务（地理编码）— 开发规范整理

> MCP 产品介绍与能力列表参考 [高德 MCP Server 概述](https://lbs-dev.amap.com/api/mcp-server/summary)；**Web 地理编码**参考 [Web 服务 API](https://lbs.amap.com/api/webservice/summary)。以官网更新为准。

## 1. 高德 MCP Server 是什么

- **MCP**（Model Context Protocol）：标准化「大模型 ↔ 外部工具/数据」的通信方式。
- **高德 MCP Server**：把地理编码、路径规划、POI 搜索、天气等能力以 **MCP 工具**形式暴露，供 **Cursor / Claude Desktop 等 MCP 客户端**通过本地启动的 MCP 进程（常见为 **stdio**）调用。
- 官方能力说明中包含：**地理编码**（`address` + 可选 `city`）、逆地理、路线规划、关键词/周边搜索等（详见概述页的「能力介绍」）。

### 典型本地启动方式（供客户端配置，非本仓库后端）

```bash
npx -y @amap/amap-maps-mcp-server
```

并配置 **高德 Web 服务 Key**（在 [高德开放平台](https://lbs.amap.com/) 创建应用后获取）。具体环境变量名以所选 MCP 包说明为准（常见为 `AMAP_API_KEY` 类）。

## 2. 为什么本仓库后端用「Web 地理编码 HTTP」而不是直连 MCP？

- MCP Server 与宿主应用之间通常是 **stdio / SDK 托管进程**，**不适合**在 FastAPI 一次请求生命周期内当作普通 REST 端点随手调用。
- 「地理编码」工具在能力上与 **高德开放平台 Web 服务 — 地理编码 API** 一致：都是 **把结构化地址文本变成经纬度**，入参也是 **地址 + 可选城市**。
- 因此后端实现为：  
  **DeepSeek 抽取 `address_a` / `address_b`（+ 可选 `city`）→ 对每条调用 `v3/geocode/geo`（HTTP GET）**  
  与 MCP 文档中的 **地理编码** 输入语义对齐，便于你后续在 MCP 客户端里用同一套地址文本复现。

## 3. Web 服务：地理编码 API（本项目实际调用）

| 项目 | 说明 |
|------|------|
| 请求方式 | `GET` |
| 路径（默认） | `https://restapi.amap.com/v3/geocode/geo` |
| 必要参数 | `key`：Web 服务 Key；`address`：结构化地址 |
| 常用可选参数 | `city`：指定查询城市，提高命中率；`output`：本项目固定 `JSON` |
| 成功判断 | 返回 JSON 中 `status == "1"`（字符串）表示接口层成功；具体 `geocodes` 是否非空需再判断 |

返回中 **`geocodes[0].location`** 一般为 **`"经度,纬度"`** 字符串，可用于后续路径规划、中点推荐等。

## 4. 与 MCP「地理编码」入参的对应关系

| MCP 能力（概述） | 输入 | 后端 `.env` + 代码 |
|------------------|------|---------------------|
| 地理编码 | `address`，可选 `city` | `AMAP_WEB_KEY`、`AMAP_GEOCODE_URL`；`geocode_v3(address=..., city=...)` |

## 5. 本仓库产出文件

- 每次请求在 `Storage` 下写入 **`{stem}_amap.json`**：包含槽位与两次地理编码的**完整 JSON**（便于对照 MCP 侧若用同一地址的效果）。

## 6. 常见问题：`ENGINE_RESPONSE_DATA_ERROR`

地理编码返回 `status=0` 且 `info` 含 **`ENGINE_RESPONSE_DATA_ERROR`** 时，表示引擎未能按当前参数完成解析。常见原因：

1. **Key 类型错误**：须使用控制台创建的 **[Web服务] API Key**（不是 JS/Android SDK 专用 Key）。
2. **`city` 与 `address` 冲突**：例如 `city` 与真实地址不在同一城市时，引擎可能报错。本仓库已对同一地址依次尝试「带 city → 不带 city → 城市名前缀并入 address」多次请求，以降低此类失败。
3. **地址过于模糊**：宜使用文档中的「结构化地址」形式；ASR+大模型槽位应输出省市区与地标/街道级描述。
4. **配额 / 安全设置**：控制台查看调用量、IP 白名单、安全密钥等是否限制本机出口 IP。

## 7. 参考链接

- [MCP Server 概述](https://lbs-dev.amap.com/api/mcp-server/summary)
- [开放平台控制台](https://lbs.amap.com/)
- [地理编码 API 说明（指南内）](https://lbs.amap.com/api/webservice/guide/api/georegeo)
