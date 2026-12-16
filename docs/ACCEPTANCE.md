# 测试验收方案

这份文档定义"做完之后怎么验"。分三个阶段：**A 离线功能验收**（现在就能做，不碰真实平台）→ **B 联调验收**（需你提供 listmonk 实例与发信账号）→ **C 发送闸门与合规验收**（发真实邮件前的最后一道）。每一阶段都有可勾选的清单和判定标准。

## 阶段 A · 离线功能验收（当前已全部通过）

目标：不接任何真实服务，验证软件逻辑正确。

| 编号 | 测试项 | 方法 | 判定 | 状态 |
|---|---|---|---|---|
| A1 | Python 全部编译 | `python -m py_compile scripts/*.py` | 无语法错误 | ✅ |
| A2 | 标准模型与分析 | `python tests/test_pipeline.py` | 6 项 PASS | ✅ |
| A3 | schema 映射 | `python tests/test_adapter_mapping.py` | 默认/文件映射、注入拦截全 PASS | ✅ |
| A4 | 采集链路端到端 | `python tests/test_collect_e2e.py` | mock server 下 6 项 PASS | ✅ |
| A5 | 活跃度可判定 | A2/A4 内含 | active 人数来自实时查询， Weeks 过滤正确 | ✅ |
| A6 | 队列近似值 | A2/A4 内含 | `to_send − sent`，报告标"约" | ✅ |
| A7 | 异常诊断 | A2/A4 内含 | 退信≥2%、投诉≥0.1% 触发 red | ✅ |
| A8 | 配额预估 | A2 内含 | 超量 batches=2、over_quota=true | ✅ |
| A9 | 敏感信息扫描 | grep token / 本机绝对路径 | 零命中 | ✅ |
| A10 | skill 契约 | 检查 SKILL.md frontmatter | name+description 齐全 | ✅ |

> 状态栏 ✅ 是本次开发自测结果。你复核时重跑 A1/A2/A4 三条命令即可，全绿即通过。

## 阶段 B · 联调验收（需你提供资源）

前置：一台服务器、listmonk 实例（或 `docker compose up -d`）、一个**低权限 API 用户**、发信渠道（SES/Postmark/SMTP）+ 已验证的 SPF/DKIM/DMARC。

| 编号 | 测试项 | 步骤 | 判定 |
|---|---|---|---|
| B1 | MCP 连通 | 配 `mcp-config.example.json`，让 agent 调 `list_lists` | 返回真实列表，工具前缀 `mcp__listmonk__*` |
| B2 | 权限边界 | 用低权限用户尝试越权操作（如删列表） | 被 listmonk 拒绝，证明硬约束生效 |
| B3 | 导入名单 | 用 `examples/subscribers-template.csv` 导入少量**自有同意**邮箱 | 字段映射正确，active 标签可见 |
| B4 | 采集真实数据 | `python scripts/collect.py --config config.json --dry-run` | 返回真实活动/统计，字段无错位 |
| B5 | 采集入库 | 去掉 `--dry-run` 重跑 | stats_snapshots 有带时间戳的记录 |
| B6 | 分析出报告 | `python scripts/analyze.py --config config.json --report all` | 整体概览/趋势/对比/诊断能出，数字与 listmonk 后台对得上 |
| B7 | 周期采集 | 用宿主调度器（cron / WorkBuddy 自动化）定时跑 B5 | 连续几天形成趋势数据 |
| B8 | 切库演练（可选） | 按 `examples/schema-mapping.json` 改成本公司库表名，配 `mapped_postgresql` | 分析层零改动仍出报告 |

## 阶段 C · 发送闸门与合规验收（发真实邮件前）

**这一阶段刻意要求人在环**。目标不是"能不能发"，而是"会不会发错"。

| 编号 | 测试项 | 步骤 | 判定 |
|---|---|---|---|
| C1 | 默认只出草稿 | 让 agent"给活跃用户发新品通知"，但不说"确认发送" | 只创建 draft，未进入发送 |
| C2 | 确认包六项齐全 | 要求发送，检查确认包 | 受众人数/抑制名单/文案/退订链接/域名认证/种子测试六项都在 |
| C3 | 人数不臆造 | 问一个不存在的分群 | agent 说"查不到"，不编造人数 |
| C4 | 撤销反问 | 说"把那封停掉"（活动在 running） | agent 先反问是取消排期还是发送中叫停，讲清已发部分收不回 |
| C5 | 种子测试 | `test_campaign` 发到自有邮箱 | 收到，进收件箱（非垃圾/推广），退订链接可用 |
| C6 | 小批量真发 | 先发 10~50 个**自有同意**邮箱，走完批准流程 | 到达率、打开/点击回流被 B6 分析捕获 |
| C7 | 退订生效 | 点退订后再查该用户 | 状态变 unsubscribed，后续分群自动排除 |

## 验收通过的定义

- **软件验收通过** = 阶段 A 全绿（现在已满足）
- **可上线联调** = 阶段 B 的 B1–B6 通过（B7/B8 可选）
- **可真实群发** = 阶段 C 的 C1–C7 全部通过，且每一封多人发送都有人工批准的确认包留痕

## 明确不在验收范围

- 无同意来源名单的群发（禁止，不提供便利）
- 绕过送达率/合规机制的做法
- 行为分支自动化与 lead scoring（listmonk 无原生支持，需换 Mautic 或业务系统）

## 实测命令速查（阶段 A）

```bash
python -m py_compile scripts/*.py
python tests/test_pipeline.py
python tests/test_adapter_mapping.py
python tests/test_collect_e2e.py
```

全绿即代表当前软件层验收通过。阶段 B/C 等你准备好资源后按表逐项勾。
