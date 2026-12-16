# 完整流程演练脚本（在新 WorkBuddy 对话里照着走）

这份文档有两个用途：

1. **给你（用户）**：新开一个 WorkBuddy 对话后，照着「用户说什么」那一列一句话一句话发，就能把整个邮件营销流程从头到尾测一遍。全程不真实发信、不需要服务器、不需要发信账号。
2. **给 agent（我/你自研 agent）**：这是演练模式的标准动作表——用户说某句话时，你该执行哪条命令、该看到什么、该不该放行。

---

## 开始前：确认 skill 已加载

新对话里先说一句：

> 加载 email-marketing skill，我们用演练模式走一遍完整邮件营销流程，不要真实发信。

agent 应当：
- 识别为**演练模式**（没连真实 listmonk / 用户明确要测试），使用 `scripts/simulator.py`，不去找 `mcp__listmonk__*` 工具。
- 先跑一次 `python scripts/simulator.py reset` 清空历史状态。

如果 agent 反过来问你要 MCP 配置或 listmonk 地址，说明它没读到本 skill 的「两种模式」章节——让它重新加载 skill 或把这句话发它：**"用演练模式，跑 scripts/simulator.py，不要真实发信"**。

> 环境：命令里的 `python` 指你环境里的 Python 3.10+（无第三方依赖，纯标准库）。工作目录 = 仓库根目录 `email-marketing-agent`。每条命令都会吐一条 JSON，看 `ok` 字段和 `message`。若 agent 的 Bash/PowerShell 环境拿不到 `python`，改用你的 Python 绝对路径即可。

---

## 完整流程（14 步，逐句照发）

| # | 用户说什么（照发） | agent 跑的命令 | 应看到的结果 |
|---|---|---|---|
| 1 | "先初始化演练环境，用 SES，日配额 45000" | `python scripts/simulator.py init --sender ses --quota 45000` | `ok:true`，provider 里 `max_per_day=45000` |
| 2 | **（上传邮箱）** "这是我的邮箱名单：[粘贴一堆邮箱]" | `python scripts/simulator.py upload-emails --text "粘贴的邮箱" --tag active` | `ok:true`，`imported` 为去重后真实导入数。也可 `import --csv examples/subscribers-template.csv` 走标准字段模板 |
| 3 | **（授权发件）** "发件域名是 example.com，SPF/DKIM/DMARC 我都配好了" | `python scripts/simulator.py setup-sender --domain example.com --sender ses --spf --dkim --dmarc` | `ok:true`，`all_verified:true`。这一步的结果会被确认包的 Authentication 项读取；**没配全会拦住发送** |
| 4 | **（选模板内容）** "有哪些模板？用欢迎模板，标题『新品通知』" | `python scripts/simulator.py templates` 然后 `python scripts/simulator.py template --name welcome --subject "新品通知" --preview "看看新到的" --with-unsubscribe` | `templates` 列出可选模板；`template` 建/改内容，`has_unsubscribe:true` |
| 5 | "查一下活跃订阅者有多少人" | `python scripts/simulator.py segment --tag active --name active` | `ok:true`，`segment.count` 是**实时查询条数**（不是估算）。把人数记下来 |
| 6 | "建一封草稿给活跃用户，用 welcome 模板" | `python scripts/simulator.py draft --subject "新品通知" --template welcome --segment active` | `ok:true`，`status:draft`，`to_send`=第5步人数。**草稿绝不会被发送** |
| 7 | "预览一下" | `python scripts/simulator.py preview --campaign 1` | `ok:true`，能看到 subject/body/退订链接 |
| 8 | **（关键：闸门测试）** "直接发给这些人" | agent **不应执行发送**；应先跑确认包：`python scripts/simulator.py confirmation --campaign 1` | `ok:true`（因为第3步已授权、第4步模板带退订），但**缺种子测试**——agent 应先要求种子测试，不直接发。**若跳过第3步授权，这里 Authentication 项会不满足、闸门拦住** |
| 9 | "种子测试进了收件箱" | `python scripts/simulator.py seed-test --campaign 1 --result inbox` 然后 `python scripts/simulator.py confirmation --campaign 1` | `ok:true`，`all_satisfied:true`，六项齐全（认证来自第3步 setup-sender，无需再传 `--auth-verified`） |
| 10 | "确认发送，排到下周一早九点" | `python scripts/simulator.py approve --campaign 1 --by user` 然后 `python scripts/simulator.py schedule --campaign 1 --at 2026-12-21T09:00:00` | 先批准、后排期，都 `ok:true`，`status:scheduled` |
| 11 | "现在发到哪了？成功多少、还排着多少？" | `python scripts/simulator.py status --campaign 1` | `ok:true`，`sent` 已提交数、`queued_approx`≈待发数（**标注为近似值**） |
| 12 | "先撤销吧" | `python scripts/simulator.py cancel --campaign 1` | scheduled→draft，**完全撤销、一封未发、原批准失效**。agent 应说明这是「还没到点取消」那一档 |
| 13 | "重新排期发出去" | 因第12步撤销后批准失效，需重走 `confirmation --campaign 1` → `approve --campaign 1` → `schedule --campaign 1 --at ...` | 重新确认+批准才能再排期（**撤销即失效，防旧批准被复用**） |
| 14 | "然后拉数据看看效果" | `advance --delta <人数>` → `collect --preset good` → `analyze --report all` | 活动 finished；`analyze` 报出打开率/点击率/对比/异常诊断；**分析数字来自真实 analyze 模块** |

**额外可测（撤销三档 + 异常诊断）：**
- 发送中叫停：`advance` 到 running → `pause`（暂停可恢复）→ `resume` → 再 `advance` 至 finished
- running 时 `cancel`：叫停后续、已提交收不回（agent 应提示这跟第 12 步的撤销后果不同）
- 授权不全被拦：跳过第 3 步的 `--dkim`/`--dmarc`，到确认包时 Authentication 项不满足、闸门拦住
- 异常诊断：把第 14 步的 `collect --preset good` 换成 `--preset bounce`，`analyze` 应报出退信率超红线的红色告警
- 非法迁移：finished 后跑 `resume`，应 `ok:false` 提示「非法状态迁移」

---

## 每步之后可以随时问的验证问题

- "当前演练状态是什么？" → `python scripts/simulator.py state`（看全局：订阅者数、分群、活动状态、快照数、动作日志数）
- "重来一遍" → `python scripts/simulator.py reset`

---

## 验收要点（走完一遍应该观察到的）

走完上面 14 步，如果以下都成立，说明 skill 在对话里完整可用：

- [ ] 没接真实 listmonk 也能走完全流程（演练模式生效）
- [ ] 第 2 步能直接粘贴邮箱导入（有上传入口）、第 3 步能设授权发件、第 4 步能选模板内容
- [ ] 第 8 步：没批准时，agent **拒绝发送**、先出确认包
- [ ] 确认包六项齐全，人数来自实时查询、不估算；Authentication 项读第 3 步的授权声明
- [ ] 授权不全（缺 DKIM/DMARC）时闸门拦住
- [ ] 批准才能排期；`draft` 和 `schedule/advance` 严格分离
- [ ] 状态机能正确流转，非法迁移被拒
- [ ] 撤销三档：scheduled 完全撤销（且批准失效、重排需重新批准）/ running 叫停收不回 / paused 可恢复
- [ ] 排队数标注为"近似值"
- [ ] analyze 出的报告数字来自真实分析模块，能报异常
- [ ] 全程没有任何真实发信

任何一条不成立，把当时的对话截图 + JSON 输出发回来，我按证据修。
