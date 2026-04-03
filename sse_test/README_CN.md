# Mock SSE 推流服务

`sse_test` 是一个基于 Python 标准库实现的本地 SSE（Server-Sent Events）模拟服务，用于在开发和测试阶段快速提供可控的实时事件流。

服务支持通过 HTTP 接口写入消息，并将事件广播给所有已连接的 SSE 客户端。历史消息会持久化到本地文件，便于调试和回放最近数据。

当前实现使用两个轻量数据类统一内部结构：

- `Config`：负责收敛环境变量和运行配置
- `SseMessage`：负责定义 SSE 消息字段和序列化结构

## 功能说明

- 提供标准 SSE 事件流接口
- 支持通过 `POST /push` 广播自定义事件
- 支持每隔 2 分钟自动推送一条模拟事件
- 支持通过 `GET /messages` 查看历史消息
- 支持通过 `POST /reset` 恢复初始数据
- 支持定时发送心跳事件
- 支持本地文件持久化
- 支持通过环境变量调整主机、端口、时区和心跳间隔

## 目录结构

```text
sse_test/
├─ app.py
├─ README_CN.md
└─ data/
   └─ messages.json
```

## 启动方式

在项目根目录执行：

```powershell
python sse_test/app.py
```

默认启动地址：

- 服务地址：`http://127.0.0.1:8790`
- SSE 地址：`http://127.0.0.1:8790/events`

## 数据模型

### `Config`

用于统一管理以下配置项：

- `host`
- `port`
- `timezone_name`
- `heartbeat_seconds`
- `max_messages`
- `auto_push_seconds`

### `SseMessage`

用于统一描述 SSE 消息，包含以下字段：

- `id`
- `event`
- `data`
- `timestamp`

## 接口说明

### `GET /`

返回服务说明。

### `GET /health`

返回服务状态信息。

示例响应：

```json
{
  "status": "ok",
  "subscribers": 1,
  "messages": 3,
  "timezone": "Asia/Shanghai"
}
```

### `GET /messages`

返回当前保存的历史消息。

### `GET /events`

建立 SSE 长连接。连接建立后，服务会先返回最近的历史消息，随后持续推送新事件；在没有新消息时，会定时发送 `heartbeat` 事件用于保活。

### `POST /push`

写入并广播一条消息，请求体为 JSON。

支持两种数据结构。

简化结构：

```json
{
  "event": "alert",
  "title": "港口拥堵上升",
  "message": "模拟一条实时推送消息"
}
```

完整结构：

```json
{
  "id": "evt-001",
  "event": "alert",
  "data": {
    "title": "港口拥堵上升",
    "message": "模拟一条实时推送消息",
    "source": "test"
  },
  "timestamp": "2026-04-01T10:50:00+08:00"
}
```

PowerShell 调用示例：

```powershell
$body = @{
  event = "alert"
  title = "港口拥堵上升"
  message = "模拟一条实时推送消息"
} | ConvertTo-Json

Invoke-RestMethod `
  -Method Post `
  -Uri "http://127.0.0.1:8790/push" `
  -ContentType "application/json; charset=utf-8" `
  -Body $body
```

### `POST /reset`

将消息重置为系统初始化数据。

## 自动推送机制

服务启动后会默认每隔 2 分钟自动生成并广播一条 SSE 消息，同时写入消息历史。

如需调整推送间隔，可设置环境变量：

```powershell
$env:MOCK_SSE_AUTO_PUSH_SECONDS="300"
python sse_test/app.py
```

当该值小于等于 `0` 时，将关闭自动推送功能。

## 浏览器测试

可在浏览器控制台中使用以下代码验证 SSE 连接：

```javascript
const es = new EventSource("http://127.0.0.1:8790/events");

es.onmessage = (e) => {
  console.log("default message", e.data);
};

es.addEventListener("alert", (e) => {
  console.log("alert", e.data);
});

es.addEventListener("heartbeat", (e) => {
  console.log("heartbeat", e.data);
});
```

## 数据存储

服务数据默认保存在：

```text
sse_test/data/messages.json
```

该文件用于持久化消息记录，便于服务重启后保留历史数据。

## 环境变量

支持以下环境变量：

- `MOCK_SSE_HOST`
- `MOCK_SSE_PORT`
- `MOCK_SSE_TIMEZONE`
- `MOCK_SSE_HEARTBEAT_SECONDS`
- `MOCK_SSE_MAX_MESSAGES`
- `MOCK_SSE_AUTO_PUSH_SECONDS`

示例：

```powershell
$env:MOCK_SSE_PORT="8890"
python sse_test/app.py
```

说明：

- `MOCK_SSE_HEARTBEAT_SECONDS` 默认值为 `5`
- `MOCK_SSE_AUTO_PUSH_SECONDS` 默认值为 `120`
- 当 `MOCK_SSE_AUTO_PUSH_SECONDS <= 0` 时，将关闭自动推送功能
- 所有环境变量会在服务启动时统一加载到 `Config`

## 适用场景

- 前端实时消息联调
- 告警或通知流模拟
- SSE 客户端接收逻辑验证
- 实时事件展示原型开发
