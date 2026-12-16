# email-marketing-agent

> 一个免费、自托管、**给 agent 用的**邮件营销能力内核。用自然语言完成排期、套模板、批量发送、看状态/撤销、拉数据、分析整体。同一份 skill 可插进 dsh 自研 agent、WorkBuddy 或任何支持 SKILL.md + MCP 的 agent。

**软件成本 0 元**（listmonk AGPL-3.0 / MCP 桥 MIT / 本 skill MIT）。真实支出只有发信流量（SES/Postmark/SMTP 按量）+ 一台小服务器。

## 它解决什么

场景：运营说"下周一早九点给活跃用户发新品通知"。agent 自己查名单、套模板、写文案、算发件商配额、出确认包；人点批准；到点 listmonk 自动发；发完能回答"效果怎么样、为什么"。

它**不是**又一个给人点后台的 SaaS，而是给 agent 调用的能力层——像 Mailchimp 一样有固定标准字段，但数据和逻辑全在你手里。

## 功能一览

| 功能 | 谁实现 | 说明 |
|---|---|---|
| 名单与分群 | listmonk 原生 | 标准字段导入、SQL 条件分群、退订/黑名单 |
| 邮件排期 | listmonk 原生 + agent | `send_at` 定时；循环排期交宿主调度器 |
| 模板管理 | listmonk + 本仓库样例 | 模板库、个性化标签、预览、测试发信 |
| 批量发送 | listmonk + 发送闸门 | 队列/限速/分批；多人发送必须人工批准 |
| 状态与撤销 | listmonk 原生 | 6 状态、进度计数、三档撤销（见下） |
| 拿数据 | `scripts/collect.py` | REST API 拉统计入快照表（listmonk 无出站 webhook，用轮询） |
| 分析整体 | `scripts/analyze.py` | 趋势/对比/异常诊断/优化建议——本 skill 的核心价值 |
| 策略与合规 | `references/` | 文案去 AI 味、送达率诊断、GDPR/CAN-SPAM |

## 三层架构

```
策略层  SKILL.md + references/        → 决策、文案、发送闸门、分析口径（纯指令，无脚本执行风险）
连接层  listmonk-mcp (MCP server)      → 把 listmonk REST API 暴露成 mcp__listmonk__* 工具
平台层  listmonk + PostgreSQL          → 订阅者/活动/模板/队列/统计，数据完全自托管
数据层  scripts/ (collect/analyze/db)  → 统计快照入库 + 分析出报告，DataAdapter 可切库
```

## 快速开始

### 1. 起平台

```bash
cd deploy
cp ../.env.example ../.env      # 填 DB_PASSWORD
docker compose up -d
```

访问 `http://localhost:9000`，完成初始化，在设置里配好发信渠道（SES/Postmark/SMTP）并验证 SPF/DKIM/DMARC。建一个**低权限 API 用户**给 MCP 用。

### 2. 接 MCP

把 `deploy/mcp-config.example.json` 里的示例值替换成你的 listmonk 地址与 API 用户，填进你的 agent 的 MCP 配置。server 名保持 `listmonk`，工具就是 `mcp__listmonk__*`，SKILL.md 正文零改动。

### 3. 装 skill

- **dsh / 自研 agent**：把仓库里的 `SKILL.md` 和 `references/` 放到 `~/.dsh/skills/email-marketing/`（目录名 = frontmatter 的 `name`）
- **WorkBuddy**：放到 `~/.workbuddy/skills/email-marketing/`
- **不支持 skill 契约的 agent**：把 SKILL.md 全文塞进 system prompt

### 4. 采集与分析（可选，本地 Python）

```bash
pip install 'psycopg[binary]'        # 用 PostgreSQL 时；SQLite 免装
cp config.example.json config.json   # 填连接，或用 LISTMONK_* 环境变量
python scripts/collect.py --config config.json --dry-run   # 先看拉到什么
python scripts/collect.py --config config.json             # 入库
python scripts/analyze.py --config config.json --report all
```

想先不接真实平台跑通分析逻辑：`python tests/test_pipeline.py`（离线 fixture，全绿）。

## 关键设计（为什么敢并发给多人）

1. **发送闸门**：发给 >1 人的任何动作，agent 必须先产出六项确认包（受众人数、抑制名单、文案、退订链接、域名认证、种子测试）并等到明确批准。人数必须是 `list_subscribers` 实时查询条数，查不到就说查不到，绝不估算。
2. **两道独立防线**：闸门管模型行为；listmonk 低权限 API 用户管实际能力（想让模型只起草就不给 `send` 权限）。
3. **撤销三档**：`scheduled→draft` 完全撤销（一封未发）；`running→cancelled` 叫停后续、已提交 SMTP 的收不回；`running→paused` 暂停可恢复。用户说"撤销"必须先问是哪一档。
4. **标准数据模型**：字段由本 skill 定义，物理存储是实现细节。切正式库只写新 `DataAdapter`，分析层零改动。
5. **定时归宿主**：邮件 `send_at` 是 listmonk 的事；周期任务（每周生成草稿）用 dsh cron / WorkBuddy 自动化 / 系统 cron 唤醒 agent，skill 本身不写定时代码，才能跨宿主通用。

## 发件商 profile

不同发件商授权自己完成（域名认证 + API key），能力差异收敛到 profile（`examples/provider-profiles.json`）：`max_per_day` / `rate_per_min` / `supports_batch` / `bounce_webhook`。skill 只认 profile，新增发件商 = 加一份 profile，不改代码。发送前按 profile 预估配额，超量自动分批不硬发。

## 目录

```
SKILL.md                  主指令（agent 加载入口）
references/               按需加载：文案/送达率/合规/序列/MCP集成/状态撤销/分析
scripts/                  models.py 标准模型 · db.py 适配层 · collect.py 采集 · analyze.py 分析
schema/standard_model.sql PostgreSQL 扩展表 DDL（em_* 前缀，与 listmonk 原生表分离）
deploy/                   docker-compose · mcp-config · listmonk.toml
examples/                 发件商 profile · 订阅者导入模板 · 邮件 HTML 模板
tests/                    离线测试（无网络/无凭据）
docs/                     架构与数据契约说明
```

## License

MIT（本项目 skill、脚本、文档）。依赖组件：listmonk = AGPL-3.0（原样自托管 + API 调用不触发开源义务，改源码对外提供网络服务才需开源改动）；listmonk-mcp = MIT。详见 [LICENSE](LICENSE)。

> 免责声明：请仅对有合法同意来源的名单发送，遵守目标辖区法规（GDPR / CAN-SPAM / CASL）。本项目不提供绕过送达率或合规机制的能力。
