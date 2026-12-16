# 架构与数据契约

## 一句话

把免费开源邮件能力封装成标准 `SKILL.md`，让任何支持 skill + MCP 的 agent 用自然语言完成邮件营销全流程；用户只看到我们定义的标准字段，物理存储是实现细节。

## 分层与职责边界

| 层 | 组件 | 负责 | 不负责 |
|---|---|---|---|
| 策略 | SKILL.md + references | 决策、文案、闸门、合规、分析口径 | 真发信、定时调度 |
| 连接 | listmonk-mcp | REST API → MCP 工具 | 业务逻辑 |
| 平台 | listmonk + PostgreSQL | 订阅者/活动/模板/队列/统计/状态 | 智能决策、深度分析 |
| 数据 | scripts/* | 快照采集、分析、切库适配 | 发信 |

## 五项核心能力的责任分工

1. **排期** — listmonk `send_at` 原生（`draft→scheduled`），到点前可改可取消；循环的"每周一"交宿主调度器
2. **模板** — listmonk 模板库 + 个性化标签 + 预览 + 测试；品牌模板由本项目提供样例
3. **批量发送** — listmonk 队列/限速/分批 + 发送闸门；每人独立退订与追踪链接
4. **拿数据** — `collect.py` 走 REST API 拉 opens/clicks/bounces/complaints 入快照表；listmonk 无出站 webhook，接受轮询准实时
5. **分析整体** — `analyze.py`：趋势、活动对比、异常诊断、最佳时段、优化建议。listmonk 只给原始数字，这一层是核心价值

## 标准数据模型（用户看到的字段）

物理表 → 标准字段映射集中在 `scripts/db.py`。切库只换 adapter，分析层与用户看到字段不变。

| 对象 | 字段 | 说明 |
|---|---|---|
| Subscriber | email, name, status, tags[], subscribed_at, last_engaged_at, engagement_score | 人只来自用户导入；"活跃"靠 last_engaged_at/score/标签判定 |
| Campaign | id, subject, status, to_send, sent, send_at, started_at | status 为 6 状态之一；queued = to_send − sent（近似） |
| StatsSnapshot | campaign_id, sent, delivered, views, clicks, bounces, complaints, unsubscribes, captured_at | 带时间戳，形成趋势 |
| ProviderProfile | name, max_per_day, rate_per_min, supports_batch, bounce_webhook, credential_ref | credential_ref 是环境变量名，绝不存明文密钥 |

## 发送闸门状态机

```
draft ──► scheduled ──► running ──► finished
             │             │
             ▼             ├─► paused ─► running
           draft           └─► cancelled（终态）
```

- 合法迁移：draft→scheduled/running；scheduled→draft；running→paused/cancelled；paused→running。其余服务端 400
- 撤销三档：scheduled→draft（完全撤销）；running→cancelled（停后续，已提交 SMTP 的收不回）；running→paused（可恢复）
- `sent` 是"已提交给发信通道"，不是送达/已读；比率口径在报告里注明

## 安全模型：两道独立防线

1. **软约束（skill 闸门）**：>1 收件人发送前必须出六项确认包并等批准；人数实时查询不估算；撤销前先问清档位
2. **硬约束（API 权限）**：listmonk 专用低权限 API 用户；只授权特定列表；可不给 `send` 权限实现"模型只起草、人来发"

凭据一律走环境变量或 secret 管理器（`credential_ref` 只存名字），不进代码、不进仓库、不进日志。

## 定时职责（跨宿主的关键）

- **邮件发送定时**：listmonk `send_at`，平台执行，agent 进程关了也照发
- **周期任务定时**：宿主调度器唤醒 agent 跑一轮、加载 skill 干活——dsh 用 cron 插件或系统 cron + headless，WorkBuddy 用自动化能力

skill 本身不写定时代码，因此同一份 skill 能同时跑在 dsh 自研 agent 和 WorkBuddy 上。

## 切库路径

后续给正式库标准 → 新写一个 `DataAdapter` 实现把物理字段映射到标准字段 → 改 `get_adapter` 的配置一行 → 切换前做字段对账测试。skill、分析逻辑、用户看到的字段全部不动。

## 依赖与许可

- listmonk — AGPL-3.0（自托管 + API 调用不触发开源义务）
- listmonk-mcp — MIT
- 本项目 — MIT

来源：listmonk 官方文档（campaigns / APIs）、rhnvrm/listmonk-mcp、@kieksme/listmonk-mcp（60+ 工具，选型对照候选）。
