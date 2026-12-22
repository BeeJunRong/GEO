# 团队开发配套文件（草案，未推送）

这些文件按目标仓库 `BeeJunRong/GEO` 的目录结构摆放，由团队评审后**自行**复制进仓库。我没有对该仓库做任何推送或修改。

| 文件 | 复制到 | 说明 |
|---|---|---|
| `CONTRIBUTING.md` | 仓库根目录 | 贡献指南与铁律 |
| `.github/PULL_REQUEST_TEMPLATE.md` | `.github/` | PR 模板 |
| `.github/ISSUE_TEMPLATE/*.md` | `.github/ISSUE_TEMPLATE/` | 任务/缺陷/待决策模板 |
| `.github/workflows/ci.yml` | `.github/workflows/` | CI：打分单测、密钥扫描、前端构建 |
| `docs/adr/*.md` | `docs/adr/` | ADR 模板与 5 条提议中的决策 |
| `.env.example.additions` | 合并进 `.env.example` | 新增环境变量占位 |

注意：
- CI 的 `python tests/test_scoring.py`：测试文件自己把 `src` 加入路径，我在本机（Windows，无额外依赖）用隔离模式跑通过；GitHub Actions 环境里未实测，首次合入请观察运行结果。
- 密钥扫描是简单的模式匹配，正式使用建议换 gitleaks。
- ADR 状态均为"提议"，待负责人确认后改为"已决"。
