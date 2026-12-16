# MCP 工具映射与接进自研 agent

## 工具前缀是可配置的

SKILL.md 里写的 `mcp__listmonk__<tool>` 用的是示例前缀。实际前缀 = MCP 配置里的 `serverName`。接进你的 agent 时有两种做法：

- **方案 A（零改 skill）**：把你 agent 的 MCP server 命名为 `listmonk`，工具名自然就是 `mcp__listmonk__*`，skill 正文不用动
- **方案 B（改名）**：用别的前缀（如 `mcp__newsletter__*`），在 SKILL.md 的「前置：MCP 连接」一节把前缀批量替换

命名前缀会影响已保存的会话历史和 KV-cache 前缀稳定性，定下来就别频繁改。

## listmonk-mcp 工具映射（rhnvrm v0.2.0）

| 用途 | 工具 |
|---|---|
| 列表 | `list_lists` `get_list` |
| 订阅者 | `get_subscriber` `update_subscriber` `list_subscribers` `blocklist_subscribers` |
| 建活动 | `create_campaign`（草稿）`update_campaign` `preview_campaign` `test_campaign` |
| 发送 | `schedule_campaign`（推荐）`start_campaign` `pause_campaign` |
| 数据 | `get_campaign_stats` `get_campaign_analytics` `list_bounces` |
| 模板/媒体 | `list_templates` `get_template` `list_media` |
| 运维 | `get_dashboard` `get_instance_info` `get_logs` |

兼容性：v0.2.0 面向 listmonk v7.0.0-beta.2，兼容 v6 工作流。Python 3.11+，stdio 传输，SDK 版本锁在 `>=1.30.0,<2`。

另一个可选实现：`jetorbitdev/listmonk-vibe` 的 mcp-server（TypeScript），多一个 `listmonk_api_request` 万能透传工具，适合需要覆盖冷门端点的场景。

## 装到 dsh

1. 把本 skill 目录整个放到 `~/.dsh/skills/email-marketing/`（目录名与 frontmatter 的 `name` 一致）
2. 在 dsh 的 MCP client 配置里加一条 listmonk server（stdio 配置见 SKILL.md）
3. 会话里用 `/email-marketing` 手动调用，或让 agent 按 description 自动加载

目录只放一层：`~/.dsh/skills/email-marketing/SKILL.md` 能被发现；`~/.dsh/skills/email-marketing/sub/SKILL.md` 这种嵌套不会被扫描。

## 接进自研 agent（关键）

skill 是纯 Markdown 指令，本身与 agent 无关，接自研 agent 只需两件事：

**1. 让 agent 能读到 skill**
- 如果你的 agent 支持 SKILL.md 契约：把目录放进它的 skills 发现路径，按它的 frontmatter 要求调整字段（本 skill 用了 `name` / `description` / `whenToUse`，多数字段可忽略）
- 如果不支持：在 agent 的 system prompt 里 `@` 引用或读取 SKILL.md 全文即可，内容本身就是可执行的指令

**2. 让 agent 能调 MCP 工具**
- stdio MCP：agent 侧启动 `uvx listmonk-mcp@0.2.0`，走 MCP client 库建立连接
- 简化版：不接 MCP，直接在你的 agent 里包一层 listmonk REST API 调用，把同样的工具名注册成 agent function，skill 正文几乎不用改

## 工具权限设计（重要）

listmonk-mcp 用 API token 调 REST API，权限由 listmonk 里的 API 用户角色决定。建议：

- 建**专用 API 用户**，只给需要的权限（`subscribers:*` / `lists:*` / `campaigns:*` / `templates:get` / `tx:send` 按实际裁剪）
- 只授权它操作特定的列表，不要给全库
- 发送权限单独评估：如果希望"模型只能起草，人来点发送"，就不给 API 用户 `campaigns:send` 权限，改由你在自己的 agent 里做一层人工审批后再调发送
- 凭据走环境变量或 secret 管理器，不写进配置文件或提交仓库

这层权限设计 + SKILL.md 里的发送闸门，是两道独立防线：闸门管模型行为，权限管实际能做什么。
