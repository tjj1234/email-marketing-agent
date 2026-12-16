# Changelog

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
