# Changelog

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
