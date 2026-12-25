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
