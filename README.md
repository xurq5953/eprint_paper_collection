# ePrint Paper Collection

半自动收集 IACR ePrint 近 31 天论文：抓取元数据，通过 AI API 筛选排序，网页人工勾选，再导入 Zotero 并生成 Obsidian 待读清单。

## 一键启动

在 Windows 资源管理器里双击：

```powershell
start_eprint_flow.cmd
```

它会自动创建 `.venv`、`local/` 私有状态目录、安装依赖并启动网页：

```text
http://localhost:8501
```

启动完成后会自动打开默认浏览器，并把服务放到后台运行；关闭启动终端不会停止网页。需要关闭服务时双击：

```powershell
stop_eprint_flow.cmd
```

不需要手动激活虚拟环境。启动器使用 Python 标准库创建后台服务，不依赖 PowerShell。首次使用时，在网页 `Settings` 页填写 AI/Zotero/Obsidian 配置并保存；真实配置会写入被 Git 忽略的 `local/.env`。后台服务 PID 写入 `local/eprint_flow.pid`，日志写入 `local/logs/`。

## Daily Flow

主要操作都在网页完成：

1. 在 `Flow` 页点击 `Fetch ePrint` 抓取近 31 天论文。
2. 在 `Flow` 页只填写“感兴趣方向”，页面会自动生成 Prompt 供审核。
3. 点击 `AI 筛选`，应用会先做本地关键词预筛，再把 Top N 候选交给配置好的 API，默认模型为 `deepseek-v4-flash`，并写入 `local/data/review_candidates.json`。
4. 在 `Review` 页勾选论文、必要时调整英文标签，然后用浮动栏保存；保存后已选论文会移出候选列表。
5. 在 `Selected` 页复核已选论文。
6. 在 `Import` 页先 `Dry run`，确认后写入 Obsidian 或 Zotero + Obsidian。

AI 排序使用 Settings 页配置的 OpenAI-compatible chat completions API。用户输入的兴趣方向和固定 Prompt 是松耦合的：用户只写方向，筛选规则、输出字段和 JSON 格式由程序自动生成。程序不会下载 PDF，`pdf_url` 只在最终结果中作为链接字段保留。

## Web UI 使用说明

打开 `http://localhost:8501` 后，页面分成五个页签：`Flow`、`Review`、`Selected`、`Import`、`Settings`。

### Flow

`Flow` 是每日工作的入口，负责抓取论文、填写兴趣方向、审核 Prompt 并触发 AI 筛选。

- `All fetched papers`：显示历史上已经 Fetch 过的唯一论文总数。
- `Raw papers`：显示本轮待 AI 筛选的新论文数量；AI 筛选完成后会归零。
- `Review candidates`：显示 `local/data/review_candidates.json` 里已有多少篇待审核论文。
- `Selected`：显示 `local/data/selected.json` 里已经勾选了多少篇论文。
- `Archived`：显示 `local/data/archived.json` 里已经人工归档了多少篇论文。
- `Fetch ePrint`：从 `https://eprint.iacr.org/days/31` 抓取近 31 天更新的 ePrint 论文，记录精确 Fetch 时间，历史论文写入 `local/data/papers_fetched.json`，新增且未筛选论文写入 `local/data/papers_raw.json`。
- `感兴趣方向`：只填写你关心的方向、关键词或排除偏好，不需要手写完整 Prompt。
- `AI 筛选`：先用本地关键词预筛，再调用 Settings 中配置的 AI API，使用所选 DeepSeek 模型精筛论文，并写入 `local/data/review_candidates.json`。
- `Prompt 预览`：展示自动生成的筛选 Prompt。点击 `AI 筛选` 时，程序会把这段 Prompt 和预筛后的论文摘要 JSON 一起发送给 API。

推荐顺序是：先在 `Settings` 页填好 AI base URL 和 API key，再回到 `Flow` 页点 `Fetch ePrint`，填写感兴趣方向，审核 Prompt，然后点 `AI 筛选`。

### Review

`Review` 用于人工筛选论文。

- `Match level`：按匹配等级过滤论文。`Strong Match` 最相关，`Possible Match` 可能相关，`Weak Match` 是宽筛保留的弱相关论文。
- `Search title / abstract / tag`：按标题、摘要、标签、分类或保留依据搜索。
- `收录`：每篇论文最右侧的勾选框，用于选择最终想保留的论文。
- `Match`、`Score`：作为信息展示，不在 Review 页手动调整。
- `Tags`：英文标签，可按需要微调。
- `Page`、`PDF`：打开论文页面或 PDF。
- 浮动 `Save`：保存人工筛选结果，同时更新 `local/data/review_candidates.json`、`local/data/review_state.json` 和 `local/data/selected.json`；已选择论文会从候选列表中移除。
- `归档到此`：每篇论文卡片上的范围选择按钮。第一次点击会预览当前可见列表中“从顶部到这篇”为止且未勾选的论文，卡片会变色；确认后写入 `local/data/archived.json`，并从候选列表移除。被过滤隐藏的论文不会归档，已勾选论文也不会归档。

### Selected

`Selected` 用于复核已经保存的论文。

- `Selected papers`：显示当前 `local/data/selected.json` 里的论文数量。
- `Search selected papers`：按标题、摘要、作者、标签或分类搜索已选论文。
- 论文卡片：只读展示标题、作者、中文总结、标签、匹配等级、分数、ePrint 页面和 PDF 链接。

### Import

`Import` 用于把已经勾选的论文输出到 Obsidian 或 Zotero。

- `Selected papers`：显示当前 `local/data/selected.json` 里有多少篇论文。
- `Dry run`：只预览将要导入的论文，不写入 Zotero，也不写入 Obsidian。建议每次正式导入前先点它检查一遍。
- `Write Obsidian`：只生成或更新 Obsidian 待读清单和论文笔记，不需要 Zotero API key。
- `Enable Zotero write`：安全开关。只有勾选后，正式写入 Zotero 的按钮才可用。
- `Write Zotero + Obsidian`：正式写入 Zotero，并同步生成 Obsidian 笔记。这个操作需要 `local/.env` 中配置 `ZOTERO_LIBRARY_ID` 和 `ZOTERO_API_KEY`。

## Optional Config

推荐直接在网页 `Settings` 页填写并保存配置。启动脚本会自动创建 `local/.env`；如果你想手动初始化，也可以复制配置模板：

```powershell
New-Item -ItemType Directory -Force local
Copy-Item .env.example local/.env
```

编辑 `local/.env`：

- `ZOTERO_LIBRARY_ID` 和 `ZOTERO_API_KEY` 只在正式写入 Zotero 时需要。
- `AI_BASE_URL` 和 `AI_API_KEY` 用于 Flow 页的 AI 筛选。
- `AI_MODEL` 可选 `deepseek-v4-flash` 或 `deepseek-v4-pro`，默认 `deepseek-v4-flash`。
- `AI_BATCH_SIZE` 默认 `10`，用于把论文拆成小批次调用 API；网页 Settings 页不再提供手动修改入口。
- `AI_TIMEOUT_SECONDS` 默认 `240`，用于控制每个批次的请求超时。
- `AI_PREFILTER_ENABLED` 默认 `true`，开启本地关键词预筛。
- `AI_MAX_PAPERS` 默认 `80`，限制预筛后最多交给 AI 的论文数。
- `AI_ABSTRACT_MAX_CHARS` 默认 `900`，只截断发送给 AI 的摘要，不修改最终保存的完整摘要。
- `AI_FULL_SCAN` 默认 `false`，开启后默认跳过本地预筛。
- `OBSIDIAN_VAULT` 默认是当前用户目录下的 `Documents\Obsidian Vault`。

这些配置也可以直接在网页的 `Settings` 页保存到 `local/.env`。

## CLI

网页是一键入口；如果需要命令行，也可以直接使用虚拟环境里的 Python：

```powershell
.\.venv\Scripts\python.exe -m eprint_flow.cli fetch
.\.venv\Scripts\python.exe -m eprint_flow.cli rank
.\.venv\Scripts\python.exe -m eprint_flow.cli prompt
.\.venv\Scripts\python.exe -m eprint_flow.cli ai-rank
.\.venv\Scripts\python.exe -m eprint_flow.cli review
```

## Checks

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

## Data Files

- `local/data/papers_fetched.json`: 历史 Fetch 到的唯一 ePrint 原始元数据。
- `local/data/fetch_history.json`: 每次 Fetch 的精确时间、模式、新增数量和重复数量。
- `local/data/papers_raw.json`: 本轮新增且尚未 AI 筛选的 ePrint 原始元数据。
- `local/data/ai_screening_state.json`: 当前兴趣方向下已经 AI 筛选过的论文 ID。
- `local/data/interest_direction.md`: Flow 页保存的个人兴趣方向。
- `local/data/ai_rank_prompt.md`: Flow 页保存的 AI 筛选 Prompt 预览。
- `local/data/review_candidates.json`: 中文摘要、匹配等级、推荐标签、筛选理由。
- `local/data/selected.json`: 你最终勾选的论文。
- `local/data/archived.json`: 你人工判定暂不感兴趣并归档的论文。
- `examples/`: 可提交的非个人化模板和样例。

## Notes

- 抓取入口是 `https://eprint.iacr.org/days/31`，该页面已经包含近 31 天论文的摘要、PDF、分类和更新时间。
- Zotero 导入默认集合路径是 `ePrint Inbox/YYYY-MM`。
- Obsidian 输出到 `论文待阅读/ePrint Inbox.md` 和 `论文待阅读/papers/*.md`。
