# GEO 平台（生成式引擎优化）

面向真实客户的 GEO 评测与内容优化平台。**固定工作流（DAG），规则可追溯打分（受控 LLM 仅产中间量），全程可追溯。**

## 当前阶段：基础原型已落地，PRD P0/P1 验收尚未全部通过

- 设计文档见 [`docs/`](docs/)；PRD 包与实现文档的状态口径需要按 `docs/11`、`docs/12` 逐项验收。
- 固定 DAG 已落地：采集→打分→诊断→报表；Web 仅保留全流程「运行」入口。有采集失败时运行状态为 `partial_failed`，不再伪装成完全成功。
- 本地自动化验证可执行：`.venv/bin/python -m pytest tests/ -q` 与 `npm --prefix frontend run build`。这只代表当前工作区的单测/构建，不代表真实环境集成或 GitHub CI 通过。
- **豆包真实采集仍需登录、选择器和合规实测**（R-01/R-02/R-03），不可仅凭代码存在声称可用。
- 内容生成后进入 `pending_review`；内容编辑与事实审核员双通过后才可投放/部署。部署当前仍是 DryRun，真实目标站点待 M4-R1。
- 报表已标注综合分为诊断指数，并增加采集通道、意图层明细、平均稳定性和模型辅助/ACC 限制说明；报表页有结构化概要，自然层复测已做 Wilson 区间重叠判定。管理员/运营可导出当前产品最新轮次 JSONL 供独立复算；完整分层主视图、其他率区间、API 通道和锚点/对照比较仍未完成。
- 知识库导入/RAG/问答、软删/RBAC/产品作用域有代码和单元测试；真实 Mongo、LLM、PDF/Word/Excel 和流式问答的集成验收需单独记录。
- P2 断言/三元组/金标准/核验质量报告仍是规划，当前 ACC 不是已通过金标准验证的事实核验系统。

## 目录结构

```
GEO/
├── README.md                 # 本文件
├── .gitignore                # 排除密钥/本地配置（.env 等不进代码）
├── .env.example              # 环境变量占位（MONGO_URI 需凭据、LLM_API_KEY）
├── requirements.txt          # M1 依赖
├── config/
│   └── config.example.yaml   # 配置示例（真实密钥走 .env，勿提交）
├── data/questions/v1.yaml    # 问句集 v1（30 题，冻结）
├── src/geo/
│   ├── config.py / db.py     # 配置 + MongoDB 访问
│   ├── questions/seed.py     # 问句集入库（幂等）
│   ├── collector/doubao.py   # 豆包采集（⚠️ 未验证）
│   ├── scoring/engine.py     # 当前打分 facade（r4.2；r1 仅历史对照）
│   ├── report/generator.py   # 报表 HTML→PDF
│   └── pipeline/run.py       # 固定 DAG 编排（非 Agent）
├── scripts/                  # seed_questions / run_collect / run_score / generate_report / run_pipeline / verify_m1
├── tests/test_scoring.py     # 打分引擎单测
├── artifacts/                # 报表/截图产物（reports/、screenshots/）
└── docs/                     # 设计文档（00–25 + PRD 包 + ADR + 附录）
```

## 技术栈（已与你确认）

- Python 3.11+（实际运行环境以 `.venv` 为准）
- MongoDB：远程实例，库名 `geo`，连接走 `.env`；不要假设本机有 mongod
- Playwright（C 端网页采集）
- 定时复测：目前只有函数/CLI 入口，尚未接入真正的 APScheduler/系统计划任务
- 报表先输出 HTML 再转 PDF（PDF 需浏览器环境实测）
- LLM：按 ADR 白名单调用（内容生成、报表结论、问答、问句生成、打分侧受控抽取）；密钥走 `.env`

## 铁律（项目级强制）

1. 先文档，后代码；未经明确「开始」不写实现代码。
2. 不确定就问，不猜、不用假设填空。
3. 不编造 API/字段/模型返回/评分/截图；无法验证的显式标注「未验证」并给验证方法。
4. 每条评测结论可追溯到：原始 answer 全文、采集时间、平台、模型/产品版本、采集方式。

详见 [`docs/00-项目总览与阶段计划.md`](docs/00-项目总览与阶段计划.md)。

## 启动命令（M1）

```bash
# 0. 依赖（playwright 浏览器需单独下载）
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install chromium

# 1. 配置：复制 .env.example 为 .env，填 MONGO_URI（含凭据）与 LLM_API_KEY
#    使用实际远程 Mongo 连接串，不要假设本机有 mongod

# 2. 问句集 formal 入库（幂等）
.venv/bin/python scripts/migrate_products.py     # 建默认公司和产品；没有产品时采集、打分、报表都会报错
.venv/bin/python scripts/seed_questions.py

# 3. 本地验证（不依赖豆包登录）
.venv/bin/python scripts/verify_m1.py          # 入库+打分+追溯守卫+A-04 守卫
.venv/bin/python -m pytest tests/test_scoring.py -q

# 4. 采集（⚠️ 未验证：需交互登录 + 选择器实测 R-01/R-02）
.venv/bin/python scripts/run_collect.py --product p-huawei-phone --version formal --question q-0001

# 5. 打分 + 报表
.venv/bin/python scripts/run_score.py --product p-huawei-phone --version formal
.venv/bin/python scripts/generate_report.py --product p-huawei-phone --version formal --platform doubao --lang zh

# 5a. 独立复算提及率（不依赖系统代码；输入为回答 JSONL，每行含 questionId/questionText/engine/answerText）
.venv/bin/python -I tools/recompute_visibility.py tests/data/visibility_synthetic.jsonl 星澜 XINGLAN --exclude 星澜湾

# 6. 一键编排（固定 DAG）
.venv/bin/python scripts/run_pipeline.py --product p-huawei-phone --version formal --platform doubao

# 示例演示（报表带水印，标注示例数据）
.venv/bin/python scripts/seed_sample_demo.py
.venv/bin/python scripts/generate_report.py --product p-huawei-phone --version formal --platform doubao --lang zh --include-sample
```

> 铁律：示例数据均标注「示例数据，非真实采集结果」；豆包采集在真实登录跑通并确认选择器前，状态为「未验证」。

### Web 层（前后端）启动

> 国内网络注意：PyPI 官方源不稳，用清华源；npm 用 npmmirror；playwright 下载用 npmmirror 镜像。

```bash
# 后端（FastAPI，:8010； Linux/macOS 当前环境）
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
.venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8010

# 前端（React+Vite+TS；dev 端口 5173，/api 代理到 8010）
cd frontend
npm ci
npm run dev        # 或 npm run build
```

- 后端探活：`http://127.0.0.1:8010/api/health`；文档 `http://127.0.0.1:8010/docs`。
- 业务接口已要求登录（未登录 401）；客户“仅已发布报表”已按 `published` 字段实现，真实环境细粒度权限仍需继续验收（见 `docs/21`）。