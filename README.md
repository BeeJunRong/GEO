# GEO 平台（生成式引擎优化）

面向真实客户的 GEO 评测与内容优化平台。**固定工作流（DAG），规则打分，全程可追溯。**

## 当前阶段：M0–M4 已实现并验证（M4 真实部署/复测采集待 R-1 与登录）

- 设计文档见 [`docs/`](docs/)（M0 蓝图 + M1 细化 `04`/`05`）。
- M1 核心**已落地并本地验证**：问句集 v1 入库（30 题）、规则打分引擎（单测 PASS）、报表生成（HTML，中英）、追溯守卫 / A-04 路径守卫。
- **豆包采集器代码已写但「未验证」**：需真实登录 + 选择器实测（R-01/R-02/R-03），不可声称可用。
- PDF 转换**已验证**（playwright chromium 就绪，`--pdf` 产出 ok）。
- **Web 前后端已落地并验证**：FastAPI 后端（:8010）+ React+Vite+TS 前端（`tsc -b && vite build` 通过）；详见 `docs/13`。
- **M2 已实现并验证**：品牌事实库（录入幂等/冲突标记/url 必填）+ 缺口诊断（规则化三类型、可追溯、幂等）；在 28 个真实快照上产出 33 条缺口；`scripts/verify_m2.py` PASS。
- **M3 已实现并验证**：内容生成（缺事实不生成 + LLM 单次 + 有界重生成）+ 事实校验（数字↔fact_id/来源/绝对化）+ 待补事实队列 + 投放登记；`scripts/verify_m3.py` PASS；真实 LLM 端到端生成 `approved`（draft `d-d42ee142`）；LLM 探活可达（HTTP 200）。
- **M4 已实现并验证**：对比上期 delta（`analysis/compare`）+ 官网部署 `SiteAdapter`（DryRun 占位，幂等）+ 定时复测 wiring（`scheduler/retest`）；`scripts/verify_m4.py` PASS。**真实部署待 M4-R1（目标站点/凭据/方式）；真实复测采集需豆包登录。**
- **Web 全功能（docs/14）已实现**：知识库/采集（弹浏览器+无 TTY 登录）/缺口诊断/内容生成/投放登记/复测对比/官网部署 全部前端可操作；后端 routers 全 200；前端 `tsc -b && vite build` 通过；dev :5173 代理 :8010 通。
- **知识库导入+RAG（docs/15）已实现并验证**：PDF/Word/Excel 导入→`documents`+`doc_chunks`+候选事实（人工确认）；RAG BM25 召回已确认事实喂内容生成；缺召回→待补队列（铁律）；`verify_m5.py` PASS；前端知识库页含导入/文档列表/候选确认。
- **知识库问答（docs/16）已实现并验证**：BM25 召回 `doc_chunks`，回答附来源（文档+定位符+摘录）回溯；无召回→"知识库无相关内容"（不挂来源）；`verify_m6.py` PASS；**生成式模式已启用**（`GEO_QA_MODE=generative`，第三处 LLM 已批准，失败回退抽取式）；已用**真实手册 PDF（逸仙集团）**验证问答+回溯。LLM 端点 probe 200 + JSON OK。**召回已升级本地 embedding**（sentence-transformers `bge-small-zh-v1.5`，向量优先、BM25 保底；`verify_m6` PASS）。
- **删除/流式/设置（docs/17）已实现并验证**：全实体删除（文档/事实/问句/报表/草稿/待补/投放/对比；文档级联 chunks+候选事实；快照/评分保留）；知识库问答 **SSE 流式**逐字输出（实测 58 delta）；侧栏左下角**设置**面板查看 LLM 配置（key 掩码，只读）。
- **问句集 AI 生成+批量（docs/18）已实现并验证**：`/questions/generate`（LLM 单次→v2 draft+品牌词≤20%/意图层覆盖警告）、`/batch`、`/confirm`；问句集**只负责生成/加入/确认**（不打快速/全量标签）；**快速=运行时在意图层 A-G 分层随机抽固定题数**（`quick_k`，默认 2/层），**标准=全量**；scope 选择在「评测运行」。实测生成 4 草稿。
- **公司/产品多作用域（docs/19）已实现**：companies/products 集合+迁移回填 product_id；工作台=产品切换器（概述上方，真实产品树+「新建产品」）；**全产品作用域**：问句/采集/快照/打分/报表/诊断/内容/问答 均按 product_id 隔离，切换产品全系统生效。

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
│   ├── scoring/engine.py     # 规则打分（r1）
│   ├── report/generator.py   # 报表 HTML→PDF
│   └── pipeline/run.py       # 固定 DAG 编排（非 Agent）
├── scripts/                  # seed_questions / run_collect / run_score / generate_report / run_pipeline / verify_m1
├── tests/test_scoring.py     # 打分引擎单测
├── artifacts/                # 报表/截图产物（reports/、screenshots/）
└── docs/                     # 设计文档（00–12 + 附录）
```

## 技术栈（已与你确认）

- Python 3.11+（本机实测 3.15.2）
- MongoDB 9.0（本机已运行，库名 `geo`，连接走 `.env`/配置文件）
- Playwright（C 端网页采集）
- APScheduler 或系统计划任务（定时复测）
- 报表先输出 HTML 再转 PDF
- LLM：本地端点（仅「内容生成」「报表结论撰写」两处单次调用）

## 铁律（项目级强制）

1. 先文档，后代码；未经明确「开始」不写实现代码。
2. 不确定就问，不猜、不用假设填空。
3. 不编造 API/字段/模型返回/评分/截图；无法验证的显式标注「未验证」并给验证方法。
4. 每条评测结论可追溯到：原始 answer 全文、采集时间、平台、模型/产品版本、采集方式。

详见 [`docs/00-项目总览与阶段计划.md`](docs/00-项目总览与阶段计划.md)。

## 启动命令（M1）

```bash
# 0. 依赖（playwright 浏览器需单独下载）
pip install -r requirements.txt
python -m playwright install chromium

# 1. 配置：复制 .env.example 为 .env，填 MONGO_URI（含凭据）与 LLM_API_KEY
#    本机 MongoDB 已开启鉴权，MONGO_URI 形如 mongodb://user:pass@127.0.0.1:27017/geo?authSource=admin

# 2. 问句集 v1 入库（幂等）
python scripts/migrate_products.py     # 建默认公司和产品；没有产品时采集、打分、报表都会报错
python scripts/seed_questions.py

# 3. 本地验证（不依赖豆包登录）
python scripts/verify_m1.py          # 入库+打分+追溯守卫+A-04 守卫
python tests/test_scoring.py         # 打分引擎单测

# 4. 采集（⚠️ 未验证：需交互登录 + 选择器实测 R-01/R-02）
python scripts/run_collect.py --product p-huawei-phone --version v1 --question q-0001

# 5. 打分 + 报表
python scripts/run_score.py --product p-huawei-phone --version v1
python scripts/generate_report.py --product p-huawei-phone --version v1 --platform doubao --lang zh

# 5a. 独立复算提及率（不依赖系统代码；输入为回答 JSONL，每行含 questionId/questionText/engine/answerText）
python -I tools/recompute_visibility.py tests/data/visibility_synthetic.jsonl 星澜 XINGLAN --exclude 星澜湾

# 6. 一键编排（固定 DAG）
python scripts/run_pipeline.py --product p-huawei-phone --version v1 --platform doubao

# 示例演示（报表带水印，标注示例数据）
python scripts/seed_sample_demo.py
python scripts/generate_report.py --product p-huawei-phone --version v1 --platform doubao --lang zh --include-sample
```

> 铁律：示例数据均标注「示例数据，非真实采集结果」；豆包采集在真实登录跑通并确认选择器前，状态为「未验证」。

### Web 层（前后端）启动

> 国内网络注意：PyPI 官方源不稳，用清华源；npm 用 npmmirror；playwright 下载用 npmmirror 镜像。

```bash
# 后端（FastAPI，:8010；端口 8000 被其他服务占用）
.\.venv\Scripts\python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
.\.venv\Scripts\python -m playwright install chromium   # 设 PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
.\.venv\Scripts\python -m uvicorn backend.app:app --host 127.0.0.1 --port 8010

# 前端（React+Vite+TS；dev 端口 5173，/api 代理到 8010）
cd frontend
npm install --registry=https://registry.npmmirror.com
npm run dev        # 或 npm run build（构建已验证）

# 采集执行进程：网页确认后的任务由它去提问，不启动任务就一直排队。建议开两个
.\.venv\Scripts\python tools/run_worker.py
```

- 后端探活：`http://127.0.0.1:8010/api/health`；文档 `http://127.0.0.1:8010/docs`。
- 账号由管理员在「设置」里建，第一个管理员来自 `.env` 的 `ADMIN_*`。部署到服务器见 `docs/25` 和 `deploy/`。