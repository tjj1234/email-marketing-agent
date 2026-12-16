# 发送状态、进度、撤销与定时边界

这份参考回答三个高频问题：发到哪了、能不能叫停、定时任务归谁。事实来自 listmonk 官方文档（2026-12 查证），状态名以 API 返回为准。

## 1. 状态机（原生 6 状态）

```
draft ──► scheduled ──► running ──► finished
  │           │            │
  │           ▼            ├─► paused ──► running（恢复）
  └──► running         └─► cancelled（终态）
```

| 当前 | 允许迁移到 | 业务含义 |
|---|---|---|
| `draft` | `scheduled` / `running` | 草稿可排期，也可过闸门后立即发 |
| `scheduled` | `draft` / `running` / `cancelled` | 到点前可退回草稿（完全撤销） |
| `running` | `paused` / `cancelled` / `finished` | 发送中可暂停或叫停，跑完自动 finished |
| `paused` | `running` / `cancelled` | 暂停可恢复 |
| `cancelled` | 终态 | 需复制活动重来 |
| `finished` | 终态 | 统计固定 |

其余迁移服务端返回 400。**agent 不得假造"已暂停/已撤销"**——只用 `update_campaign_status` / `pause_campaign` 的实际返回值说话。

## 2. 进度计数（用户问"发到哪了"）

| 字段 | 含义 |
|---|---|
| `to_send` | 目标发送总数（受众数） |
| `sent` | **已提交给发信通道**的数量（不是"已送达"，更不是"已读"） |
| `queued ≈ to_send − sent` | 仍在排队待发（**近似**） |
| `started_at` | 实际开始发送时间 |
| `views / clicks / bounces` | 打开/点击/退信，随回流更新 |

**必须标"近似"**：listmonk API 不暴露内部队列精确长度，已提交未投递、退信重试都会造成偏差。回复用户时写"约 N 封待发"，不报精确值。

标准回答结构：当前状态 → 已提交 `sent` 封 → 约 `to_send − sent` 封待发 → 打开/点击/退信数。缺哪项说哪项暂无数据。

## 3. 撤销三档（后果完全不同）

| 档 | 操作 | 后果 |
|---|---|---|
| 完全撤销 | `scheduled → draft` | 还没到点，退回草稿，一封未发 ✅ |
| 叫停 | `running → cancelled` | 停止后续，**已提交 SMTP 的收不回** ⚠️ |
| 暂停 | `running → paused` | 暂停队列，可恢复 ⏸️ |

**硬规则**：用户说"撤销/停掉"，先反问是"还没到点取消排期"（完全撤销）还是"正在发立刻叫停"（已发部分不可回收）。拿到明确答复才执行。

示例对话：

> 用户：那封通知发到哪了？
> agent：活动「新品通知」处于 running：已提交 2,180 / 3,200 封，约 1,020 封待发；打开 412、点击 96、退信 3。待发数为近似值。
> 用户：不对，先停掉！
> agent：这是发送中叫停——立刻停止后续，但已提交的 2,180 封无法撤回。确认执行吗？（若只想暂后恢复，可改为暂停）

## 4. 定时任务归谁（关键边界）

| 类型 | 负责方 | 进程关了还在吗 |
|---|---|---|
| **邮件发送定时**（`send_at`） | listmonk 平台 | 在，与 agent 进程无关 |
| **周期任务定时**（每周一生成草稿） | 宿主调度器 | 取决于调度器 |

**邮件发送定时**：设好 `send_at`，到点 listmonk 自己发。撤销窗口 = `scheduled` 状态退回 `draft`。这跟 skill、跟 dsh/WorkBuddy 都没关系。

**周期任务定时**：属于宿主 agent，不是 skill。dsh 里三种做法：

| 方式 | 机制 | 可靠性 |
|---|---|---|
| 核心内置 `dsh-schedule` | 会话内提醒 | 低：进程关了就没 |
| cron 类插件 | cron 表达式到点注入消息触发 agent 跑一轮 | 中：持久化但**错过不补跑**（dsh 非常驻） |
| 系统 cron + `dsh --profile headless` | 外部调度器拉起独立进程 | 高：官方推荐的无人值守 |

WorkBuddy 里用平台自带的自动化/定时任务唤醒即可。

**核心设计**：skill 只提供"被唤醒后干什么"——生成草稿、拉数据、出报告、出确认包。调度器触发 agent 跑一轮 → agent 加载 skill → 按规则干活。skill 不写定时代码，才能在 dsh 自研 agent 与 WorkBuddy 之间通用。

## 5. 对应 MCP 工具

`get_campaign`（状态与计数）、`update_campaign_status`、`pause_campaign`、`schedule_campaign`、`start_campaign`。具体工具名以选定 MCP 桥的实现为准。

来源：[listmonk campaigns 文档](https://listmonk.app/docs/concepts/campaigns/) · [仓库](https://github.com/knadh/listmonk)
