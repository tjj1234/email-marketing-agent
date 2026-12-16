# Changelog

## v1.3.1 (2026-12-16)

验收报告复核补丁。用户提交完整演练验收报告（77 步全绿），独立重跑复核确认核心断言属实，另发现并修复一处报告未覆盖的校验缺陷。

- `simulator.py`：邮箱格式校验从「含 @ 即合法」收紧为 `local@domain.tld` 正则校验——此前 `bad@@bad` / `a@` / `@b.com` / 无点域名均被当合法导入，会虚增确认包人数、真实环境变退信；现正确跳过畸形邮箱
- `tests/test_user_entries.py`：新增 2 项回归（畸形邮箱跳过 + 合法邮箱不误伤，含 `+tag` 与多级域名）
- **复核结论**：报告的闸门三道拦截（未批准 / 确认包缺项 / 授权不全）、撤销后批准失效、状态机、bounce 红线告警均属实；报告称「跳过 1 个非法邮箱」是样本恰好不含 @，正则缺陷未被覆盖

**验证**：5 套测试共 58 项全绿 + 编译通过。全程无真实发信、未碰 dsh 配置。

## v1.3.0 (2026-12-16)

按用户提交的问题清单逐条修复（P0×1 / P1×3 / P2×4 / P3×2），并补齐三个用户入口。

**P0 · 安装副本残缺**
- 根因：WorkBuddy 安装目录当初只装了核心文件，缺 deploy/examples/docs/tests/README/LICENSE；SKILL.md 引用了这些文件导致新对话按图索骥找不到。源仓库本身完整。安装副本已补齐到与仓库一致。

**P1 · 数据 bug（均附回归测试）**
- P1-1 `collect.py`：`delivered/views/unsubscribes=0` 被 `or` 回退成其他字段，送达数据虚高；改用 `_first_present` 显式判空
- P1-2 `analyze.py`：`captured_at=None` 与 datetime 混排抛 TypeError；统一 `_sort_key` 元组排序，兼容 aware/naive
- P1-3 `collect.py`：采集无翻页，>1000 订阅者被静默截断；加 `_collect_paged` 翻页循环（受众人数不再少算）

**P2 / P3**
- P2-1 `db.py`：PostgresAdapter.upsert_campaign 补 send_at
- P2-2 `db.py`：MappedSQLAdapter tags 按映射声明加 `::jsonb` cast（`SchemaMapping.is_json`）
- P2-3 `test_simulation.py`：测试改用 `SIM_STATE_PATH` 隔离状态，跑测试不再清空用户演练进度
- P2-4 `analyze.py`：best_send_time 明确标 `not_implemented`，不再伪装成已实现能力
- P3-1 `analyze.py`：diagnose 指定不存在的 campaign_id 返回明确错误，不再静默回退全量
- P3-2 `simulator.py`：完全撤销（scheduled→draft）时清除批准与确认包，重排需重新确认+批准（最严闸门）

**三个用户入口（用户反馈"没有上传邮箱/授权发件/选模板"）**
- `upload-emails --text/--file`：直接粘贴邮箱文本导入，自动去重校验
- `setup-sender --domain --spf --dkim --dmarc`：授权发件设置，结果接入确认包 Authentication 项
- `templates`：列出模板库供选择；WALKTHROUGH 改为 14 步，覆盖这三个入口

**新增测试**：`tests/test_regressions.py`（12 项）、`tests/test_user_entries.py`（7 项）
**验证**：5 套测试共 56 项全绿 + 5 文件编译通过。全程无真实发信。

## v1.2.0 (2026-12-16)

新增「演练模式」——让用户在全新 WorkBuddy 对话里，纯靠对话就能走完整邮件营销流程并验收，无需真实 listmonk / MCP / 发信账号。

**新增**
- `scripts/simulator.py`：状态化本地演练后端（19 条命令，状态存本地 JSON，多轮对话连续）。覆盖初始化→导入→活跃分群实时计数→模板（含退订校验）→草稿→预览→种子测试→六项确认包→人工批准→排期→状态进度→推进发送→暂停/恢复/撤销三档→采集快照→分析。复用真实 `models.py` / `analyze.py`，分析数字与真实部署一致
- 发送闸门在演练里同样强制：未批准禁止排期/推进，确认包六项不齐禁止批准，非法状态迁移被拒
- `tests/test_simulation.py`：演练模式端到端测试，23 项断言（闸门、状态机、撤销三档、近似值、分析复用、状态持久化）
- `docs/WALKTHROUGH.md`：新对话可直接照着念的 12 步完整对话脚本 + 验收要点，标注 agent 该跑哪条命令、该放行还是拒绝

**变更**
- `SKILL.md`：frontmatter description 加入演练触发词；新增「两种模式：先判再用」章节（演练 vs 真实的决策规则）；按需加载清单加入 WALKTHROUGH / simulator

**验证**：全量回归全绿——test_pipeline 6 PASS、test_collect_e2e 6 PASS、test_simulation 23 PASS、5 文件 py_compile OK。演练全程不真实发信、不碰真实资源。

## v1.1.0 (2026-12-16)

完成剩余开发 + 测试验收方案。

**新增**
- `scripts/db.py`：`SchemaMapping` 配置驱动映射 + `MappedSQLAdapter`（切正式库只提供映射 JSON，零新代码）+ 连接重试；标识符注入拦截
- `examples/schema-mapping.json`：生产库映射示例
- `tests/test_collect_e2e.py`：mock listmonk REST server 的采集端到端测试（认证/字段映射/入库/分析）
- `docs/ACCEPTANCE.md`：三阶段验收方案（A 离线功能 / B 联调 / C 发送闸门与合规）与勾选清单

**修复（端到端测试抓到的真实 bug）**
- `collect.py`：API 返回的时间字符串未解析成 datetime，导致 `is_active()` 崩溃；现用 `_as_dt` 统一解析
- `models.py`：`is_active()` 在 aware/naive datetime 混合时抛 TypeError，现兼容两种
- `collect.py`：采集结束未关闭 DB 连接（Windows 锁文件），现 try/finally 关闭

**验证**：全量回归全绿——4 文件编译通过、test_pipeline 6 PASS、test_collect_e2e 6 PASS、mapping 测试 5 项 PASS；脱敏扫描零命中。

## v1.0.0 (2026-12-16)

首个开源版本，整合多轮产品讨论与 v2.1 产品文档的全部决策。

**包含**
- `SKILL.md` 主指令：栈说明、MCP 前置、六项发送闸门、标准工作流、状态/撤销速查、活跃度与定时边界
- `references/` 七份按需加载参考：文案、送达率、合规、序列、MCP 集成、状态与撤销、数据分析
- `scripts/` 四个 Python 模块：标准模型、DataAdapter（SQLite + PostgreSQL）、listmonk 采集、分析
- `schema/standard_model.sql`：PostgreSQL 扩展表 DDL（订阅者/活动/快照/发件商 profile/确认包/动作日志）
- `deploy/`：docker-compose（listmonk + PostgreSQL）、MCP 配置示例、listmonk.toml
- `examples/`：发件商 profile、订阅者导入模板、邮件 HTML 模板
- `tests/`：离线测试（无网络/无凭据），覆盖活跃度过滤、队列近似值、概览、异常诊断、对比、配额预估
- README / LICENSE(MIT) / docs

**设计决策**
- 标准数据模型由本 skill 定义，物理存储可替换；切库只写新 adapter
- 发件授权归用户、能力差异归 profile，skill 只认统一接口
- 发送闸门保留人工批准（刻意设计，非能力不足）
- 定时交宿主调度器，skill 保持跨宿主中立（dsh / WorkBuddy）
