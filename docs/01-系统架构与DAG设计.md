# 01 系统架构与 DAG 设计

> M0 设计稿 · 状态：待审阅 · 不含实现代码

## 1. 架构原则（硬性）

- **全系统是固定工作流（DAG），不是 Agent。** 禁止引入 Agent 框架、自主任务循环、让模型自选工具或决定下一步。
- 每个节点：**读表 → 计算 → 写表**；失败可重跑；**幂等**（同一输入重复执行结果一致，不产生重复副作用）。
- **打分铁律（r4 起，见 [ADR-001](adr/001-打分铁律修订.md)）**：最终分值与数值判定恒为规则计算、可追溯；RS 推荐分档与受控抽取调用（回答品牌出现名单 + 8 类事实点）允许使用**固定 rubric / 固定 prompt 的 LLM**，且必须带词表兜底、失败退化路径与人工抽检。规则与 rubric 写进文档，逐条可追溯到原始 answer。
- **LLM 调用点白名单（登记于 [ADR-002](adr/002-打分侧LLM调用点登记.md)）**：内容生成、知识库问答、AI 出题、打分侧的受控抽取和分档、查原因、改段落、AI 标注，逐条见 §6。prompt 固定、输入输出结构化、无循环。
- **三条采集路径分开存储、分开标注、禁止混算**（见 §4）。
- **指标口径以 [docs/22](22-指标与测评方法规范(PRD对齐).md)（PRD 03）为权威**：对外主指标=分层率+Wilson 区间，总分仅作诊断指数；打分侧 LLM 触及 PRD ADR-002 L1 层，属负责人已拍板的偏离（`adr/001`/`adr/002`，编号对照与更正见 `adr/README`），一致率达标前模型辅助分值仅内部诊断、对外标注「模型辅助」。

## 2. DAG 节点总览（业务闭环）

```
[Q] 问句集(版本冻结)
      │
      ▼
[C] 采集节点 ──► eval_snapshots（原始 answer 全文 + 元数据）
      │                │
      │                ▼
      │         [S] 打分节点 ──► scores（维度分 + 总分 + 追溯链；受控 LLM 抽取/分档 + 词表兜底）
      │                              │
      ▼                              ▼
[K] 品牌事实库 ◄──────────────  [R] 报表节点（HTML→PDF，结论=规则化摘要）
      │                              │
      ▼                              ▼
[G] 缺口诊断 ──► gap_reports      交付客户高管
      │
      ▼
[N] 内容生成（固定几步）+ 事实校验 ──► content_drafts
      │                              │（缺事实→待补事实队列，人工）
      ▼                              ▼
[P] 发布、投放登记 ──► publish_tasks、publish_records（`29`）
[R] 评论回复 ──► comments、comment_posts、reply_answers（`30`）
      │
      ▼
[T] 复测（由人触发，沿用同版本问句集重新采集）──► 对比上期 scores
```

> 节点字母为内部标识，非 Agent。每个节点是确定性函数：读表→算→写表。

## 3. 节点契约（读表/写表/幂等/重跑）

| 节点 | 读 | 写 | 幂等键 | 失败重跑 |
|---|---|---|---|---|
| C 采集 | `questions`(冻结版本) | `eval_snapshots` | (question_id, question_set_version, platform, collect_round, repeat_idx, product_id) | 可重跑，每次新增，不覆盖旧回答 |
| S 打分 | `eval_snapshots` | `scores` | (snapshot_id, rule_version) | 可重跑 |
| R 报表 | `scores`(+ `questions`) | 报表文件 + `report_runs` | (run_id) | 可重跑 |
| K 事实库 | 人工录入 | `brand_facts` | fact_id | 可重跑 |
| G 缺口诊断 | `brand_facts` + `scores` | `gap_reports` | (report_id) | 可重跑 |
| N 内容生成 | `gap_reports` + `brand_facts` | `content_drafts` | (问题, 稿型) 同时只有一篇在写 | 检查或挑毛病不过→按意见改（最多 2 轮）→标「没写成」交人工（`08` §3） |
| P 发布、投放登记 | `content_drafts` | `publish_tasks`、`publish_records` | (draft_id, rev, account_id) | 结果不明的不自动重发，见 `29` §5 |
| R 评论回复 | 公众号留言、粘贴的评论、`reply_answers`、`brand_facts` | `comments`、`comment_posts` | (account_id, key) | 结果不明的不自动重发，见 `30` §6 |
| T 复测 | `questions`(同版本) | 新一轮 `eval_snapshots`/`scores` | (collect_round+1) | 可重跑 |

## 4. 三条采集路径分离（禁止混算）

| 路径 | 口径 | 存储标注 | M1 是否启用 |
|---|---|---|---|
| **C 端网页采集** | 报表口径（对外报表用） | `eval_snapshots.collect_path = "c_web"` | ✅ 启用 |
| **官方 API 监测** | 趋势口径 | `collect_path = "official_api"` | 后来已加上（DeepSeek、通义，见 `27`） |
| **自建 RAG 归因** | 仅诊断，不进评分 | `collect_path = "rag_attribution"`，`scoring_eligible = false` | ⏸ 暂缓 |

**强约束**：打分/报表只消费 `scoring_eligible = true` 且通道为 `c_web` 或 `official_api` 的快照，其余路径**禁止进入评分与报表**，打分节点校验后拒算。两个通道**分开存、分开出数字，不合并**：一个平台代号只属于一个通道（`collector/platforms.py`），统计一律按平台取数。

## 5. 模块与接口（M1 范围）

M1 只实现 C 端采集 → 规则打分 → 报表。模块划分（实现于 M1，此处为设计）：

- `collector/`：豆包 C 端采集（Playwright），支持交互登录、会话复用、原始 answer 落库。
- `scoring/`：规则打分引擎（维度见 `02`/`11`），输出可追溯分数。
- `report/`：HTML 模板 → PDF；中英切换；品牌区可配置；结论=规则化摘要。
- `storage/`：MongoDB 访问层（`geo` 库）。
- `pipeline/`：DAG 编排（固定顺序，非 Agent），节点幂等、可重跑。

接口均为内部函数/CLI，**不引入 Agent 框架、不允许模型决定下一步**。

## 6. LLM 调用点约束（白名单，ADR-002 登记）

1. **报表结论撰写**：**没有实现**，报表用规则化摘要，不调用模型。以后要做，先登记。
2. **内容生成**：步骤固定：定提纲 → 写 → 程序检查 → 挑毛病 → 按意见改，每步一次结构化调用，顺序和次数由程序定（`08` §3）。最多改 2 轮，还不合格标「没写成」交给人；缺资料的不写，进缺证据清单。
3. **知识库问答（生成式）**：需批准（`GEO_QA_MODE=generative`）；默认 extractive 零 LLM。
4. **问句 AI 生成**：产出候选（candidate），人工确认后才并入 formal；不自动入库。
5. **打分侧受控调用（r4）**：对单条回答做**一次**受控抽取调用，同时产出「回答品牌出现名单」（供 rank_pr）与「8 类事实点」（供 ACC）；RS 推荐分档用固定 rubric（rs1）单次调用。约束：固定 prompt、JSON schema 校验、抽取结果须原文子串校验、LLM 不可用时退化为词表兜底（`llm_mode=off`/`lexicon_fallback`/`lexicon_offline`/`brand_only`）、`llm_rubric` 分数按稳定哈希 10% 抽样进人工抽检。
   **边界**：模型只提供「分档类别 / 名单 / 事实点」等中间量；**所有最终分值与数值判定恒为规则可追溯**。
   事实对不对（ACC）：带数值的说法由规则判；文字类的说法规则判不了时，由模型对照已确认的事实来判，依据必须是事实原文，否则记「查不到」（ADR-002 的 S3）。
   事实点默认一次抽完；`GEO_CLAIM_MODE=steps` 或 `vote` 时分几步抽（ADR-002 的 S4）。
6. **查没被引用的原因**：输入=用户问题 + 自己的页面 + 被引用的公开页面；输出=两边的原文和有没有；单次、prompt 固定；原文由程序核对，查到哪一步停由程序决定，对不上就写「无法判断」（`07` §8）。
7. **只改有问题的一段**：输入=页面文字 + 支撑事实；输出=要补的一句话、要换的数字或新标题；单次、prompt 固定；改法由原因决定，不合格的改动丢弃，改完由两人审核（`08` §2.1）。
8. **AI 标注、摘事实、审事实**（`tools/ai_label.py`）：由人在命令行运行，两个本地模型各做一遍，只用两边一致的部分；不进评分（`26` §7）。

除白名单外，**任何节点不得调用 LLM 做决策或打分**；新增调用点须先改 ADR-002 并经负责人批准。

## 7. 无 Agent 约束的强制执行

- 依赖清单禁止出现 agent 框架类库。
- 编排代码为显式顺序调用，无「模型选工具」分支。
- 验收项见 [`11-验收标准汇总.md`](11-验收标准汇总.md) A-01。