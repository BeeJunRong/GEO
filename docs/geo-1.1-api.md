# GEO 1.1 国内 AI 接口离线检查

现阶段只验证本地请求格式和模拟响应。预览不调用模型、不创建任务、不写入正式回答。管理员和运营人员可使用现有登录令牌访问以下接口。

## 查看配置

`GET /api/runs/api-engines` 返回平台标识、当前模型、环境变量名、密钥是否非空和是否已接入强制搜索参数。configured 为 true 只说明服务读到了非空配置。

| 平台 | platform | .env 变量 | 现有请求模板 |
|---|---|---|---|
| 豆包 | doubao_api | ARK_API_KEY | 自主搜索 |
| DeepSeek | deepseek_api | DEEPSEEK_API_KEY | 自主搜索 |
| 千问 | qwen_api | DASHSCOPE_API_KEY | 自主搜索 |
| Kimi | kimi_api | MOONSHOT_API_KEY | 自主搜索 |
| 腾讯混元 | hunyuan_api | TOKENHUB_API_KEY | 自主搜索 |
| 文心 | ernie_api | QIANFAN_API_KEY | 自主搜索 |

## 预览提问

向 `POST /api/runs/api-engines/preview` 提交 JSON。问题限制为 1 至 4000 个字符，不能全为空白。

```json
{"platform":"deepseek_api","mode":"native","question":"适合油皮的国产粉底液有哪些？"}
```

返回的 body 与发送时共用同一构造函数，不含鉴权头。search_policy 只描述请求意图，无法证明已经联网。native 采用自主搜索。仅在千问和文心的底层参数预览中保留 forced，日常调度不使用。其他四家返回 422，表示本地暂未接入强制参数。预览不会改变正式采集队列。

## 以后开通

参照仓库根目录的 .env.example 在服务端配置相应变量，重启后端和采集进程。密钥无需填入预览请求。先检查配置，再通过原有预估和确认流程小范围实测。逐家核对模型权限、搜索记录、回答、来源和用量后再扩大范围。缺少密钥时正式采集会被拦截。

## 1.1 新增的业务接口

都按登录账号的品牌权限检查，没有这个品牌权限的返回 403。路径前面都有 `/api`。

| 接口 | 谁能用 | 做什么 |
|---|---|---|
| `PUT /questions/fixed` | 管理员、运营 | 设为固定题或取消 |
| `GET /runs/four-weeks` | 管理员、运营 | 按开着的定时计划，算普通一周、有全量的一周和四周各问多少次 |
| `GET /runs/history`、`GET /runs/history/{job_id}` | 管理员、运营 | 采集历史（每页 20 条）和一次采集的每条提问 |
| `GET /runs/monthly-cap`、`PUT /runs/monthly-cap` | 管理员 | 看、改一个品牌在一个平台的月额度，不能超过总上限 |
| `GET /visibility?common=&platform=&rounds=` | 内部人员 | 各轮走势。common 为 true 时只留各轮都问过、没改过问法的题 |
| `GET /visibility/samples` | 内部人员 | 一个数是由哪几条回答算出来的 |
| `GET /visibility/pair` | 内部人员 | 同一平台两轮的共同题、对照题、结论和来源变化 |
| `GET /special-diagnoses` | 能看诊断的人 | 提到率真的变低的几次，和处理结果 |
| `POST /special-diagnoses/{special_id}/decision` | 管理员 | 确认要不要查。`{"ok": true, "note": ""}`，不查时要写原因 |
| `POST /tasks` 的 `gap_id`、`special_id` | 管理员、运营、编辑 | 从缺口或专项诊断建任务，依据记在任务上。同一个问题同一类的没做完任务只有一条 |
| `GET /content/drafts/{draft_id}` 的 `evidence` | 能看稿件的人 | 这篇稿是由哪些回答引出来的 |
