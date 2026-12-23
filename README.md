# GEO 平台（生成式引擎优化）

面向真实客户的 GEO 评测与内容优化平台。**固定工作流（DAG），规则打分，全程可追溯。**

## 当前阶段

从采集、打分、报表、诊断、写内容到复测都能在网页上操作。每一项做到哪了，只看 [`docs/24`](docs/24-任务拆解与里程碑(PRD对齐).md) 这一张表。
豆包网页以前成功采过多轮，换成现在的任务流程以后还没有真实采过；DeepSeek 和通义的接口还没有密钥，没有真实调用过。

## 目录结构

```
GEO/
├── README.md                 # 本文件
├── .gitignore                # 排除密钥/本地配置（.env 等不进代码）
├── .env.example              # 环境变量占位（MONGO_URI 需凭据、LLM_API_KEY）
├── requirements.txt          # Python 依赖
├── config/
│   └── config.example.yaml   # 配置示例（真实密钥走 .env，勿提交）
├── data/questions/v1.yaml    # 自带的 30 题，入库后题库版本是 formal
├── src/geo/
│   ├── config.py / db.py     # 配置 + MongoDB 访问
│   ├── questions/seed.py     # 问句集入库（幂等）
│   ├── collector/            # 采集：豆包网页，DeepSeek 和通义的官方接口
│   ├── jobs/                 # 采集任务、限额、执行进程（docs/27）
│   ├── scoring/              # 打分（现在的规则是 r4.7，docs/04）
│   ├── facts/ rag/ ingest/   # 事实库、检索、资料导入
│   ├── report/               # 内部版和客户版报表
│   ├── diagnosis/ content/   # 缺口诊断、内容生成和审核
│   ├── publish/              # 发布到客户账号、投放登记（docs/29）
│   ├── replies/              # 回复自己内容下的评论（docs/30）
│   ├── evalset/              # 评测集和考试（docs/26）
│   └── pipeline/run.py       # 固定 DAG 编排（非 Agent）
├── backend/                  # 网页接口（FastAPI）
├── frontend/                 # 网页（React + Vite + TypeScript）
├── scripts/                  # 命令行脚本：入库、采集、打分、报表、迁移
├── tools/                    # 采集执行进程、考试、AI 标注、独立复算、从旧库复制品牌
├── ops/                      # 安装、发版、备份、告警（docs/28）
├── tests/                    # 测试，不连真实数据库
├── artifacts/                # 报表/截图产物（reports/、screenshots/）
└── docs/                     # 设计文档（00–30、adr、附录）
```

## 技术栈（已与你确认）

- Python 3.11+（本机实测 3.15.2）
- MongoDB（库名 `geo`，连接走 `.env`）
- FastAPI + React + Vite + TypeScript
- Playwright（豆包网页采集、报表转 PDF）
- 报表先输出 HTML 再转 PDF
- 大模型：本地端点，只在 [`docs/adr/002`](docs/adr/002-打分侧LLM调用点登记.md) 登记过的地方调用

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

# 2. 自带的 30 题入库（幂等；文件叫 v1.yaml，入库后题库版本是 formal）
python scripts/migrate_products.py     # 建默认公司和产品；没有产品时采集、打分、报表都会报错
python scripts/seed_questions.py

# 3. 本地验证（不依赖豆包登录）
python scripts/verify_m1.py          # 入库+打分+追溯守卫+A-04 守卫
python tests/test_scoring.py         # 打分引擎单测

# 4. 采集（豆包要登录；会先打印预估，等你确认）
python scripts/run_collect.py --product p-huawei-phone --version formal --question q-0001

# 5. 打分 + 报表
python scripts/run_score.py --product p-huawei-phone --version formal
python scripts/generate_report.py --product p-huawei-phone --version formal --platform doubao --lang zh

# 5a. 独立复算提及率（不依赖系统代码；输入为回答 JSONL，每行含 questionId/questionText/engine/answerText）
python -I tools/recompute_visibility.py tests/data/visibility_synthetic.jsonl 星澜 XINGLAN --exclude 星澜湾

# 6. 一键编排（固定 DAG）
python scripts/run_pipeline.py --product p-huawei-phone --version formal --platform doubao

# 示例演示（报表带水印，标注示例数据）
python scripts/seed_sample_demo.py
python scripts/generate_report.py --product p-huawei-phone --version formal --platform doubao --lang zh --include-sample
```

> 铁律：示例数据均标注「示例数据，非真实采集结果」。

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

# 采集执行进程：提问、打分、重新打分、复测对比都由它做，不启动任务就一直排队。建议开两个
.\.venv\Scripts\python tools/run_worker.py
```

- 后端探活：`http://127.0.0.1:8010/api/health`；文档 `http://127.0.0.1:8010/docs`。
- 账号由管理员在右上角菜单的「账号」里建，第一个管理员来自 `.env` 的 `ADMIN_*`。部署到服务器见 `docs/28`。