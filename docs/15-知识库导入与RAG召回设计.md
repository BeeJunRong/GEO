# 15 知识库导入与 RAG 召回设计

> 设计稿 · 状态：待审阅 · 不含实现代码

## 1. 目标与边界

- **目标**：① 支持导入公司品牌手册/信息/运行情况的 **PDF / Word / Excel** 到知识库；② 内容生成时对缺口用**内置 RAG 召回**支撑事实，再生成。
- **保持的铁律**：
  - 缺事实不生成（召回为空 → 待补事实队列，禁止模型自补）。
  - RAG **不进评分**（评分仍只用 c_web 快照规则分）。
  - **生成式 LLM 仍仅两处**（内容生成、报表结论）；RAG 召回=**检索**（向量/关键词），非生成式调用。
  - 事实校验：正文数字/型号/价格必须追溯到召回事实/块；来源追溯到文档定位符。

## 2. 导入管线

```
上传 pdf/docx/xlsx ──► parsers ──► documents + doc_chunks(定位符: 页/表/单元格)
                                        │
                                        ▼ (选项B) 事实化: 抽取结构化 brand_facts
                                        ▼ (索引) 向量/关键词索引 over facts 或 chunks
```
- parsers：pdf=`pypdf`/`pdfplumber`；word=`python-docx`；excel=`openpyxl`/`pandas`。扫描版 PDF/OCR **不做**（标未验证/拒收）。
- `documents`：`{doc_id, filename, filetype, imported_at, status}`。
- `doc_chunks`：`{chunk_id, doc_id, locator, text}`。

## 3. 事实来源二选一（§8 待你拍板）

- **选项 A（块即来源）**：RAG 召回 `doc_chunks`；生成引用 `used_chunk_ids`；校验数字 ↔ chunk 文本、来源 ↔ doc 定位符。**改动小**，但"事实来源"从结构化事实卡变为文档块。
- **选项 B（结构化事实卡，推荐，贴合原铁律）**：导入后从 chunks **抽取**结构化 `brand_facts`（实体/条目/类型/来源=doc+locator/采集时间/冲突标记）；RAG 召回 **facts**；生成引用 `used_fact_ids`；校验数字 ↔ fact 文本。**保持"内容生成唯一事实来源=结构化事实卡"**，但需抽取步骤。
  - 抽取方式待确认：规则（数字/价格/型号正则）+人工确认（不增加 LLM 调用），或 LLM 抽取（=第三处生成式调用，**需你批准**）。

## 4. RAG 召回

- 索引：over `brand_facts`（选项B）或 `doc_chunks`（选项A）。
- embedding：本地 sentence-transformers 或 API；**可用性待确认**；备选 **BM25/关键词**（无模型，保底）。
- 召回：gap 的问句/证据 → top-k（默认 5）支撑事实/块 → 作为生成输入。
- 召回为空 → 待补事实队列（铁律）。

## 5. 与内容生成/校验衔接

- 生成输入 = 召回支撑事实（fact_ids 或 chunk_ids）+ 缺口描述。
- 校验：正文数字/型号/价格 ↔ 召回事实/块文本；source_urls ↔ doc 定位符；绝对化过滤（不变）。
- 不满足 → 有界重生成 → 仍不过 → 待补事实/人工。

## 6. 数据模型新增

- `documents`、`doc_chunks`。
- 选项B：`brand_facts` 增 `source_type=doc`、`locator`、`doc_id`。
- 向量索引存储：本地文件（如 faiss/numpy bin）或内存；重启可重建。

## 7. 模块与接口

- `ingest/`：parsers + 入库 + （选项B）事实抽取。
- `rag/`：index + retrieve（embedding 或 BM25）。
- 后端：`POST /api/facts/import`（multipart）、`GET /api/documents`、`GET /api/chunks`。
- 前端知识库页：加「导入文件」+ 文档/块列表；内容生成页召回来源可见。

## 8. 验收标准

- W-K01 pdf/docx/xlsx 可导入，落 documents+chunks（定位符正确）。
- W-K02 缺口生成走 RAG 召回；召回为空→待补队列（不生成）。
- W-K03 校验数字/来源可追溯到召回事实/块。
- W-K04 RAG 不进评分；生成式 LLM 仍仅两处（若选 LLM 抽取则需你批准第三处）。
- W-K05 导入幂等（同文件不重复入库）。

## 9. 风险与待确认

| # | 项 | 说明 |
|---|---|---|
| W-K-R1 | **选项 A vs B**（事实来源=chunks vs 结构化facts） | 需你拍板；推荐 B（贴合原铁律） |
| W-K-R2 | 事实抽取是否用 LLM | 规则+人工=不加调用；LLM 抽取=第三处生成式调用，需批准 |
| W-K-R3 | embedding 模型可用性 | 本地 vs API；保底 BM25 |
| W-K-R4 | 解析库安装 | pdf/docx/xlsx 库在 Py3.12 的 wheel 可用性待验证 |
| W-K-R5 | 扫描版 PDF | 不做 OCR，拒收/标未验证 |