# Mock RSS 数据源服务

`rss_test` 是一个基于 Python 标准库实现的本地 RSS 模拟服务，用于在开发、联调和测试阶段快速提供可控的 RSS 订阅源。

服务支持通过 HTTP 接口写入新闻条目，并以 RSS 2.0 XML 的形式对外输出。数据会持久化到本地文件，服务重启后仍可保留历史内容。

当前实现使用两个轻量数据类统一内部结构：

- `Config`：负责收敛环境变量和运行配置
- `FeedItem`：负责定义 RSS 条目字段和序列化结构

## 功能说明

- 提供标准 RSS 2.0 输出
- 支持通过 `POST /push` 写入模拟新闻
- 支持每隔 120 秒自动生成一条模拟新闻
- 支持通过 `GET /items` 查看当前条目
- 支持通过 `POST /reset` 恢复初始数据
- 支持本地文件持久化
- 支持通过环境变量调整主机、端口、标题、时区等配置

## 目录结构

```text
rss_test/
├─ app.py
├─ README_CN.md
└─ data/
   └─ items.json
```

## 启动方式

在项目根目录执行：

```powershell
python rss_test/app.py
```

默认启动地址：

- 服务地址：`http://127.0.0.1:8787`
- RSS 地址：`http://127.0.0.1:8787/rss.xml`

## 数据模型

### `Config`

用于统一管理以下配置项：

- `host`
- `port`
- `timezone_name`
- `feed_title`
- `feed_description`
- `feed_path`
- `max_items`
- `auto_push_seconds`

### `FeedItem`

用于统一描述 RSS 条目，包含以下字段：

- `id`
- `title`
- `description`
- `link`
- `category`
- `pub_date`
- `author`

## 接口说明

### `GET /`

返回服务说明。

### `GET /health`

返回服务状态信息。

示例响应：

```json
{
  "status": "ok",
  "items": 2,
  "feed_url": "http://127.0.0.1:8787/rss.xml"
}
```

### `GET /items`

返回当前已保存的新闻条目。

可选查询参数：

- `limit`：限制返回条目数量

### `GET /rss.xml`

返回 RSS 2.0 XML 内容。

### `POST /push`

写入一条新的新闻条目，请求体为 JSON。

支持字段：

- `id`：条目唯一标识，可选
- `title`：标题，可选
- `description`：摘要，可选
- `link`：文章链接，可选
- `category`：分类，可选
- `pub_date`：发布时间，可选，支持 ISO 8601 格式
- `author`：作者，可选

示例请求：

```powershell
$body = @{
  title = "港口拥堵上升"
  description = "模拟一条供应链新闻"
  category = "shipping"
} | ConvertTo-Json

Invoke-RestMethod `
  -Method Post `
  -Uri "http://127.0.0.1:8787/push" `
  -ContentType "application/json; charset=utf-8" `
  -Body $body
```

### `POST /reset`

将数据重置为系统初始化条目。

## 自动生成机制

服务启动后会默认每隔 120 秒自动生成一条模拟新闻，并写入 RSS 数据源。

如需调整生成间隔，可设置环境变量：

```powershell
$env:MOCK_RSS_AUTO_PUSH_SECONDS="10"
python rss_test/app.py
```

当该值小于等于 `0` 时，将关闭自动生成功能。

## 数据存储

服务数据默认保存在：

```text
rss_test/data/items.json
```

该文件用于持久化新闻条目，便于在服务重启后继续生成 RSS 内容。

## 环境变量

支持以下环境变量：

- `MOCK_RSS_HOST`
- `MOCK_RSS_PORT`
- `MOCK_RSS_TITLE`
- `MOCK_RSS_DESCRIPTION`
- `MOCK_RSS_PATH`
- `MOCK_RSS_MAX_ITEMS`
- `MOCK_RSS_AUTO_PUSH_SECONDS`
- `MOCK_RSS_TIMEZONE`

示例：

```powershell
$env:MOCK_RSS_PORT="8888"
python rss_test/app.py
```

说明：

- `MOCK_RSS_AUTO_PUSH_SECONDS` 默认值为 `120`
- 当 `MOCK_RSS_AUTO_PUSH_SECONDS <= 0` 时，将关闭自动生成功能
- 所有环境变量会在服务启动时统一加载到 `Config`

## 适用场景

- 模拟本地 RSS 新闻源
- 联调 RSS 采集或订阅逻辑
- 验证 RSS XML 输出格式
- 演示推送后 Feed 实时更新的效果
