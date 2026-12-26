# 浏览器端到端测试证据

本文件记录需求文档中多供应商切换、配置持久化、供应商错误分类、重启后密钥重新输入、供应商配置备份模板、连接测试、外部模型成功调用、外发确认、模型超时失败、外发审计日志、官方历史法源、案例导入、限定学者模式、完整研究流程、Word 报告章节、外发材料清单、外部模型失败、备份恢复、引用回查和案件隔离的浏览器联调结果。测试使用真实前端页面、真实本地 HTTP 后端、浏览器文件选择器和本地 OpenAI 兼容假服务。

## 执行环境

- 操作系统  Windows 环境
- 浏览器  本机 Google Chrome 159.0.8154.113，测试通过 Playwright 启动
- Python  3.12.7
- 前端  `frontend/index.html`、`frontend/app.js`、`frontend/style.css`
- 后端  `LocalServer`，随机本地端口，临时 SQLite 数据库
- 浏览器测试命令  `python -m unittest tests.test_browser_e2e -v`
- macOS 原生联调命令  `python -m unittest tests.test_macos_chrome_e2e -v`
- HTTP 串联测试命令  `python -m unittest tests.test_e2e_features -v`
- Test run: 118 tests discovered, 116 passed, 2 tests skipped on Windows. Browser E2E includes 33 tests and platform compatibility includes 3 tests.

## 实际操作和结果

| 功能 | 实际输入和操作 | 页面结果 | 状态 |
| --- | --- | --- | --- |
| 官方历史法源旧版本 | 输入“公司法”、第二十八条、`2024-06-28`，提交查询 | 显示 2018 年版、原文、施行日 `2018-01-01` 和全国人大法源名称 | 通过 |
| 官方历史法源新版本 | 输入“公司法”、第四十九条、`2024-07-03`，提交查询 | 显示 2023 年修订、原文和施行日 `2024-07-01` | 通过 |
| 官方历史法源缺版本 | 输入“公司法”、第二十八条、`2024-07-03`，提交查询 | 显示缺少请求日期施行版本的警示，没有替换成其他版本 | 通过 |
| 案例批量导入 | 通过文件选择器一次选择两份全文和一份“正文状态：待补”的案例文件 | 显示导入 2 篇、待补 1 篇，记录列表显示标题、案号、法院和日期 | 通过 |
| 案例重复导入 | 再次选择第一份全文文件并导入 | 显示重复 1 篇，记录列表仍保持 3 条 | 通过 |
| 案例检索 | 输入“合同解除”并提交原文检索 | 结果显示案号 `(2024)京01民终9号` 和北京市第一中级人民法院 | 通过 |
| 学者著作导入 | 以同一学者导入“行政法论”和“证据法专题”两本文字著作 | 两本著作出现在可勾选列表 | 通过 |
| 限定学者检索 | 只勾选“行政法论”，检索“行政裁量”，类型选“原话” | 只返回“行政法论”，不出现“证据法专题” | 通过 |
| 内容类型检索 | 只勾选“证据法专题”，检索“证明责任”，类型选“转述” | 返回“证据法专题”和“转述”标记，不出现“行政法论” | 通过 |
| 供应商配置和连接测试 | 在设置面板填写本地 OpenAI 兼容地址、模型和 API 密钥，提交连接测试 | 页面显示连接测试成功和模型名，本地假服务收到 `/v1/chat/completions`、正确模型和鉴权头，密钥未写入 SQLite | 通过 |
| 密钥引用清除 | 配置供应商后点击“清除密钥引用”，确认弹窗后重新读取状态 | 显示密钥已清除，供应商名称、地址和模型保留，不能再调用模型 | 通过 |
| 多供应商切换和配置持久化 | 配置供应商 A、B，分别连接测试，刷新页面并在同一 SQLite 上启动第二个后端 | 下拉列表保留两套名称、协议、地址和模型名，切换后状态栏显示对应模型，`key_ref` 为不含秘密的内存引用，API 密钥未写入数据库 | 通过 |
| 供应商错误分类 | 模拟 401、model_not_found、429、invalid_endpoint 和网络连接失败 | 页面分别显示密钥错误、模型不存在、额度不足或请求过频、地址错误和网络连接失败，响应不会显示假模型答案 | 通过 |
| 重启后密钥重新输入 | 使用同一 SQLite 启动第二个后端，检查配置后重新输入密钥并连接测试 | 配置名称和模型保留，密钥输入框为空，重新输入后连接测试和 `/api/chat` 恢复成功，密钥仍不落盘 | 通过 |
| 供应商配置备份模板 | 下载公开备份 JSON 并检查 `provider_configs` | 备份包含名称、协议、地址、模型、`key_ref` 和 `api_key_required`，`contains_secrets=false` 且没有 API 密钥 | 通过 |
| 外部模型成功调用 | 开启外发并预览当前案件材料清单，勾选确认后提交研究 | 页面显示外部模型成功答复和外发材料清单，后端实际调用一次，消息包含当前案件材料和研究问题 | 通过 |
| 外发确认拦截 | 生成材料清单后直接点击开始研究，不勾选确认 | 页面弹出“请先确认外发范围”，没有发起模型请求，确认后才允许提交 | 通过 |
| 模型超时失败 | 使用延迟的本地兼容服务，提交已确认外发研究 | 页面显示“外部模型服务请求超时”，任务保持 `blocked`，S07 阻断，引用保留且只发起一次模型请求 | 通过 |
| 外发审计日志 | 完成一次已确认外发研究并刷新日志 | 页面和 `/api/audit` 显示任务、供应商、模型、状态、耗时和材料数量，不出现完整问题、材料正文或 API 密钥 | 通过 |
| 学者 PDF 导入 | 通过浏览器文件选择器上传两页 PDF，第二页包含 `proportionality`，导入后限定检索 | 显示识别 2 段，检索结果显示 `proportionality` 和 `第2页` 定位 | 通过 |
| 刷新后状态 | 刷新浏览器页面，再加载案例记录和学者著作列表 | 案例标题和两本著作仍从后端重新加载 | 通过 |
| 完整研究流程 | 导入三段研究材料，填写含日期的复杂研究问题，保持外发关闭并提交 | 页面显示 S00–S09、逐项状态、S04 历史法源完成、3 条引用回查和研究草稿，请求体确认 `external_allowed=false` | 通过 |
| Word 报告章节和导出 | 点击研究结果中的“下载 Word”并读取下载的 DOCX | 文件可下载，报告按顺序包含研究问题、关键事实与证据、法源或资料、正反分析、初步判断、待核实与证据缺口、来源与原文定位，且含三段材料定位 | 通过 |
| 历史任务回查 | 刷新页面后从历史任务打开研究结果 | 研究步骤和引用回查重新显示 | 通过 |
| 案件隔离 | 建立案件甲和案件乙，分别导入不同姓名、金额及 `ALPHA_ONLY_TOKEN` / `BETA_ONLY_TOKEN` 私人材料并切换检索、历史任务和导出 | 当前案件只显示自己的资料和历史任务，另一案件姓名、金额和独有词均无命中，甲案回答和 Word 不含乙案内容 | 通过 |
| 外发材料清单 | 在案件甲填写问题并开启外发，点击“预览拟外发材料” | 清单只显示案件甲的 1 条私人材料、标题、位置、摘要和金额，不出现案件乙资料 | 通过 |
| 外部模型失败状态 | 开启外发并提交，测试模型返回 429 | 页面显示具体错误，历史任务为 `blocked`，S00/S01 已完成、S07 被阻断，引用和外发清单仍可回查，未自动重试 | 通过 |
| 备份下载和恢复 | 下载公开备份和包含当前案件的私人备份，在第二个真实后端页面选择文件恢复 | 公开备份排除私人资料，私人备份恢复后显示案件资料、历史任务、研究结果和引用回查 | 通过 |
| 引用回查 | 研究完成后逐条查看三条引用，刷新页面并从历史任务重新打开 | 每条引用仍显示标题、段落位置、原文摘要和待核状态 | 通过 |
| 备份整包完整性校验 | 下载带 `integrity.algorithm=sha256` 的备份后篡改资料标题，再尝试恢复 | 恢复前拒绝写入并显示校验失败，原资料保持不变 | 通过 |
| 会话和资料版本软删除 | 在同一资料的两个版本和一条历史任务上分别取消、确认删除 | 弹窗显示影响范围，版本删除保留其他版本，唯一版本隐藏资料条目，任务引用快照仍可回查 | 通过 |
| 历史任务筛选 | 在历史区输入关键词，分别选择今天和未来日期范围 | 关键词可找回指定会话，日期范围会包含结束当天，清除后恢复完整列表 | 通过 |
| macOS Chrome 原生完整联调 | 在 macOS 执行 `python -m unittest tests.test_macos_chrome_e2e -v`，由 `platform/launch.py` 启动分离前后端并打开本机 Google Chrome | 测试会验证后端状态、法律代码清单未配置状态、资料导入、原文检索、完整 S00–S09 研究流程、Word 导出、供应商配置、连接测试、外部模型调用、外发确认、重载后的资料持久化和前端 `backend` 参数。当前 Windows 环境安全跳过，未宣称原生 macOS 通过 | 待 macOS 环境执行 |

## 端到端 HTTP 证据

`tests/test_e2e_features.py` 额外在真实 HTTP 服务上完成法源注册、按日期查询、S04 时间效力、案例导入和检索、学者限定检索、备份下载以及恢复到第二个服务后再次查询。该测试与浏览器测试一起纳入 `unittest discover`。

## 兼容性说明

浏览器测试会从 Windows 常见 Chrome 或 Edge 路径、macOS 的 `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` 路径，以及常见 Linux 路径启动浏览器。前端使用相对静态资源路径和 URL 参数传入后端地址，未绑定 Windows 专属路径。启动器会对后端 URL 做编码，macOS Chrome 可直接使用同一启动命令。当前执行环境为 Windows，因此 macOS Chrome 需要在对应系统上按同一命令再次运行以获得原生运行证据。

`tests/test_macos_chrome_e2e.py` 会在 macOS 上设置临时 SQLite 路径，通过 `platform/launch.py` 启动真实分离的后端和静态前端，再使用本机 Chrome 应用打开页面并验证连接、法律代码清单初始状态、资料导入、原文检索、完整研究流程、Word 导出、供应商配置、连接测试、外部模型调用、外发确认以及重载后的资料持久化。外部调用使用本机确定性 OpenAI 兼容假服务，不依赖第三方密钥。当前 Windows 执行结果为安全跳过，未将路径兼容性检查计作 macOS 原生运行证据。

## 未通过项

本次运行没有失败项。macOS 原生 smoke test 因当前操作系统为 Windows 跳过。没有安装 Playwright 或没有可用 Chrome/Edge 的环境会跳过可选浏览器测试，后端和 HTTP 端到端测试仍可运行。模型成功调用、错误分类和超时证据使用本地确定性假服务，未连接真实第三方供应商。配置持久化只保存非敏感元数据和不含秘密的密钥引用，后端重启后需要重新输入 API 密钥。


## AI-01 to AI-05 evidence

- AI-01 editable research plan: browser test `test_browser_ai01_research_plan_can_be_edited_before_submit`, plus API tests for step editing and material passage scope.
- AI-02 selected material and call state: material manifests are rendered before external confirmation, and `answer_meta.model_call_status` records `not_requested`, `success`, or `failed`.
- AI-03 structured answer evidence: `answer_meta` separates `local_facts`, `sources`, `external_materials`, `claims`, and `missing_data`, and the result page displays the evidence status.
- AI-04 citation back-check: unbound claims are stored with `citation_status=pending` and remain visible for review.
- AI-05 unsupported fact guard: browser test `test_browser_ai05_unsupported_external_fact_is_blocked_with_evidence_status` verifies an invented amount becomes a blocked task while citations are preserved.


## AI-06 evidence

- Provider unit tests exercise HTTP failure, timeout, malformed JSON, and invalid `choices` response shapes.
- API tests verify each failure leaves the task `blocked`, preserves completed S00/S01 steps and citations, and performs one model call.
- Browser E2E test `test_browser_ai06_response_format_error_preserves_blocked_task_and_citations` verifies a malformed OpenAI-compatible response, blocked history, retained citation, and no retry.


## AC-12 evidence

The backend test `test_law_code_manifest_is_read_only_and_changes_when_source_changes` creates a temporary nested directory, verifies deterministic relative paths, file size, UTC modification time, per-file SHA-256 and aggregate digest, then changes a source file and verifies that only the next manifest digest changes. The test also reads the source directory after both calls to confirm that the adapter did not write or copy anything. An unset `LAW_CODE_DIR` is reported as `not_configured`.
The browser E2E test `test_browser_law_code_manifest_is_visible_and_read_only` refreshes a configured nested directory in the page, verifies the status and file rows, confirms that source content and absolute paths are not rendered, and checks that file size and modification time remain unchanged. Additional browser tests cover missing directories, partial file reads, and a failed refresh response with the surfaced error detail. The recovery test removes the temporary failure and verifies that a subsequent refresh returns to `ready` with the file row restored. Multi-file exception coverage verifies `skipped_files=3`, and the retry coverage verifies two transiently skipped files return to `ready` on the next refresh. Boundary tests cover `not_configured`, an invalid file path, and symlink exclusion. The symlink case is skipped when the Windows account lacks symlink creation permission.
