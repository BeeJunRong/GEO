# 01 系统架构与 DAG 设计

> M0 设计稿 · 状态：待审阅 · 不含实现代码

## 1. 架构原则（硬性）

- **全系统是固定工作流（DAG），不是 Agent。** 禁止引入 Agent 框架、自主任务循环、让模型自选工具或决定下一步。
- 每个节点：**读表 → 计算 → 写表**；失败可重跑；**幂等**（同一输入重复执行结果一致，不产生重复副作用）。
- **打分用规则计算，不用模型打分。** 规则写进文档，逐条可追溯到原始 answer。
- **LLM 仅两处单次调用**：① 内容生成；② 报表结论撰写。prompt 固定、输入输出结构化、无循环。
- **三条采集路径分开存储、分开标注、禁止混算**（见 §4）。

## 2. DAG 节点总览（业务闭环）

```
[Q] 问句集(版本冻结)
      │
      ▼
[C] 采集节点 ──► eval_snapshots（原始 answer 全文 + 元数据）
      │                │
      │                ▼
      │         [S] 规则打分节点 ──► scores（维度分 + 总分 + 追溯链）
      │                              │
      ▼                              ▼
[K] 品牌事实库 ◄──────────────  [R] 报表节点（HTML→PDF，结论=LLM单次）
      │                              │
      ▼                              ▼
[G] 缺口诊断 ──► gap_reports      交付客户高管
      │
      ▼
[N] 内容生成（LLM单次）+ 事实校验 ──► content_drafts
      │                              │（缺事实→待补事实队列，人工）
      ▼                              ▼
[P] 投放登记 ──► publish_records
      │
      ▼
[T] 定时复测（沿用同版本问句集重新采集）──► 对比上期 scores
```

> 节点字母为内部标识，非 Agent。每个节点是确定性函数：读表→算→写表。

## 3. 节点契约（读表/写表/幂等/重跑）

| 节点 | 读 | 写 | 幂等键 | 失败重跑 |
|---|---|---|---|---|
| C 采集 | `questions`(冻结版本) | `eval_snapshots` | (question_id, platform, collect_round) | 可重跑，覆盖同键 |
| S 打分 | `eval_snapshots` | `scores` | (snapshot_id, rule_version) | 可重跑 |
| R 报表 | `scores`(+ `questions`) | 报表文件 + `report_runs` | (run_id) | 可重跑 |
| K 事实库 | 人工录入 | `brand_facts` | fact_id | 可重跑 |
| G 缺口诊断 | `brand_facts` + `scores` | `gap_reports` | (report_id) | 可重跑 |
| N 内容生成 | `gap_reports` + `brand_facts` | `content_drafts` | (gap_id, attempt) | 校验不过→重生成(有上限)→待补事实 |
| P 投放登记 | `content_drafts` | `publish_records` | record_id | 可重跑 |
| T 复测 | `questions`(同版本) | 新一轮 `eval_snapshots`/`scores` | (collect_round+1) | 可重跑 |

## 4. 三条采集路径分离（禁止混算）

| 路径 | 口径 | 存储标注 | M1 是否启用 |
|---|---|---|---|
| **C 端网页采集** | 报表口径（对外报表用） | `eval_snapshots.collect_path = "c_web"` | ✅ 启用 |
| **官方 API 监测** | 趋势口径 | `collect_path = "official_api"` | ⏸ 暂缓（schema 保留） |
| **自建 RAG 归因** | 仅诊断，不进评分 | `collect_path = "rag_attribution"`，`scoring_eligible = false` | ⏸ 暂缓 |

**强约束**：任何打分/报表只消费 `collect_path = "c_web"` 且 `scoring_eligible = true` 的快照；其余路径数据**禁止进入评分与报表**。打分节点必须校验该字段，否则拒算并报错。

## 5. 模块与接口（M1 范围）

M1 只实现 C 端采集 → 规则打分 → 报表。模块划分（实现于 M1，此处为设计）：

- `collector/`：豆包 C 端采集（Playwright），支持交互登录、会话复用、原始 answer 落库。
- `scoring/`：规则打分引擎（维度见 `02`/`11`），输出可追溯分数。
- `report/`：HTML 模板 → PDF；中英切换；品牌区可配置；结论=LLM 单次。
- `storage/`：MongoDB 访问层（`geo` 库）。
- `pipeline/`：DAG 编排（固定顺序，非 Agent），节点幂等、可重跑。

接口均为内部函数/CLI，**不引入 Agent 框架、不允许模型决定下一步**。

## 6. LLM 调用点约束（全系统仅两处）

1. **报表结论撰写**：输入=结构化分数与缺口摘要；输出=结构化结论文本；单次、prompt 固定。
2. **内容生成**：输入=缺口 + 支撑事实（fact_id）；输出=结构化 JSON（标题/摘要/正文/fact_id/来源 URL）；单次、prompt 固定；校验不过按上限重生成，仍不过→待补事实队列。

除这两处外，**任何节点不得调用 LLM 做决策或打分**。

## 7. 无 Agent 约束的强制执行

- 依赖清单禁止出现 agent 框架类库。
- 编排代码为显式顺序调用，无「模型选工具」分支。
- 验收项见 [`11-验收标准汇总.md`](11-验收标准汇总.md) A-01。