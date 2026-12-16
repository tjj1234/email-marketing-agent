# 数据采集、标准字段与分析口径

这是 skill 的核心价值区：listmonk 只给原始数字，趋势、对比、异常、建议都在这里做。

## 1. 标准数据模型（用户只看这层）

字段由我们定义，对标 Mailchimp 的 merge fields。用户按这些字段导入和查看，不关心底层是 listmonk 表还是 PostgreSQL。物理表 → 标准字段的映射集中在 `scripts/db.py` 的 adapter 里，切库只换 adapter，分析层不动。完整 DDL 见 `schema/standard_model.sql`。

| 标准对象 | 关键字段 | 来源 |
|---|---|---|
| Subscriber | `email` `name` `tags[]` `last_engaged_at` `engagement_score` `subscribed_at` `status` | listmonk 订阅者 + 行为回写 |
| Campaign | `id` `subject` `status` `send_at` `started_at` `to_send` `sent` | listmonk 活动 |
| StatsSnapshot | `campaign_id` `sent` `delivered` `views` `clicks` `bounces` `complaints` `unsubscribes` `captured_at` | 采集脚本定时写入 |
| ProviderProfile | `name` `max_per_day` `rate_per_min` `supports_batch` `bounce_webhook` | 用户配置 |

## 2. "活跃订阅者"怎么算（溯源铁律）

agent 手里**没有凭空的人**。所有订阅者来自用户导入的名单（CSV / API），存在 listmonk + PostgreSQL。"活跃"必须是可判定条件：

| 字段 | 判定 | 数据来源 |
|---|---|---|
| `last_engaged_at` | 最近一次打开/点击时间；超过 N 天未互动即非活跃 | F5 行为数据回写 |
| `engagement_score` | 打开/点击加权分，阈值判定 | 分析层计算回写 |
| `tags` | 导入时手打的 `active` 标签 | 用户标注 |

**人数铁律**：确认包里的受众人数 = `list_subscribers(query)` 的实时返回条数。**查不到就说查不到，绝不估算、绝不沿用上次数字**。没有行为数据回流时，只能用导入标签判定，如实告知用户。闭环：F5 拿回的打开/点击数据回写，才能算出自动活跃度。

## 3. 采集（listmonk → PostgreSQL）

`scripts/collect.py` 通过 listmonk REST API 拉取：

- 活动列表与状态（`to_send` / `sent` / `started_at`）
- 活动统计（views / clicks / bounces / complaints / unsubscribes）
- 退信列表（`list_bounces`）
- 订阅者分群计数（用于活跃度）

写入 `stats_snapshots` 快照表，带 `captured_at` 时间戳，便于做趋势。

**一个坑**：listmonk 没有出站 webhook，触发型分析只能轮询。采集脚本用定时任务（宿主调度器）定期拉取，接受准实时。

```bash
python scripts/collect.py --config .env            # 全量拉一次
python scripts/collect.py --config .env --campaign 42  # 只拉单个活动
```

## 4. 分析口径（`scripts/analyze.py`）

| 指标 | 公式 | 注意 |
|---|---|---|
| 打开率 | `views / sent` | sent 是提交数，非送达数，口径要在报告里注明 |
| 点击率 | `clicks / sent` | 同上 |
| 点击打开比 | `clicks / views` | 衡量内容质量，排除送达口径干扰 |
| 退信率 | `bounces / sent` | 超过 2% 红线要预警，查名单质量/认证 |
| 投诉率 | `complaints / sent` | 超过 0.1% 立即停发排查 |
| 退订率 | `unsubscribes / sent` | 内容/频率问题的信号 |

**分析能力**（自然语言问，脚本出报告）：

- 列表增长趋势（按 `captured_at` 的订阅者数时间序列）
- 活动间对比（同类型活动的打开/点击/退信横向比）
- 异常诊断（退信率突然升高、打开率断崖 → 归因到认证/名单/内容/发送时段）
- 最佳发送时段（按 `started_at` 分组统计互动率）
- 优化建议（基于上述信号给下一步动作，不给无依据的行业基准数字）

```bash
python scripts/analyze.py --db .env --report overview   # 整体概览
python scripts/analyze.py --db .env --report trend       # 趋势
python scripts/analyze.py --db .env --campaign 42        # 单活动诊断
```

## 5. 切库（DataAdapter）

`scripts/db.py` 定义抽象接口 `DataAdapter`：`get_subscribers()` / `save_stats()` / `get_campaign()` / `get_stats_history()`。开发库用 PostgreSQL 实现；切正式库时新增一个实现，改 `DATA_ADAPTER` 配置即可，分析层零改动。测试用 SQLite 实现跑 fixture，不依赖真实库。

来源：[listmonk API 文档](https://listmonk.app/docs/apis/) · [仓库](https://github.com/knadh/listmonk)
