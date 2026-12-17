# 微信公众号与小红书舆情周报

每周四北京时间 15:00，Codex 在本机启动双平台检索，统计上周四至本周三。程序按主体进行 DeepSeek 语义分析，合并重复报道，生成 Excel，并通过腾讯 Agently Mail 发送至指定邮箱。

**[打开 DOC 文档目录](DOC/README.md)**　·　[技术架构](DOC/01-技术架构.md)　·　[分析与判断依据](DOC/02-分析流程与判断依据.md)　·　[完整提示词](DOC/03-提示词与输入输出.md)　·　[运行与恢复](DOC/04-运行与恢复.md)

## 首次部署到另一台 Windows 电脑

1. 使用 Python 3.13，执行 `python -m pip install -r requirements.txt` 和 `python -m playwright install chromium`，另需本机 Chrome。可用环境变量 `MONITOR_PYTHON` 指定解释器的完整路径。
2. 将受信任的小红书工具 `xiaohongshu-mcp.exe` 和 `xiaohongshu-login.exe` 放到 `xiaohongshu-mcp` 目录，在本机运行 login.cmd 完成授权。微信登录、验证及补采见[运行手册](DOC/04-运行与恢复.md)。
3. 在本机设置 `DEEPSEEK_API_KEY`。Excel 依赖 Codex 自带的 Node 和 @oai/artifact-tool。核对 `weekly/delivery.py` 中的 RUNTIME 路径，将 `weekly/excel/node_modules` 目录联接到该运行时的 node_modules。
4. 如需邮件，在 `.tools/mail` 中执行 `pnpm install --frozen-lockfile`，再按运行手册授权。启用前核实 `weekly/delivery.py` 的收件人和 `monitor.json` 中的主体。Codex 本机定时任务不会随 Git 仓库自动迁移。

## 常用操作

在工程根目录使用 PowerShell。以下命令均不会发送邮件。

~~~powershell
.\monitor.cmd show
.\monitor.cmd smoke --keyword "珠海华发集团"
.\monitor.cmd run --weekly
~~~

第一条核对名单。第二条在线抽查指定主体，不保存到长期名单。第三条执行整周采集并调用付费分析接口。正式自动化另加 `--mail`，请勿重复启动。

在对话中明确说明长期新增、删除或替换主体，Codex 会按 [项目约定](AGENTS.md) 更新 [monitor.json](monitor.json)。未修改时沿用上次配置。可在同一配置文件调整查询别名、匹配词与最低点赞数。

## 文件位置

| 位置 | 内容 |
|---|---|
| `weekly/` | 采集适配、规则、语义分析、归并、报告、补采及邮件 |
| `weixin-dev/`、`xiaohongshu-mcp/` | 平台采集组件、登录入口和本机运行依赖 |
| `tests/` | 离线回归测试，在项目根目录执行 `python -B -m unittest discover` |
| `reports/run/`、`reports/delivery/` | 每期数据快照、报告和防重复发送回执 |
| `outputs/` | 最终工作簿，含舆情总览、重点风险清单、合并明细和原文索引 |

本机应保持开机、联网且 Codex 可用。遇到小红书身份验证、分析失败或邮件状态不明时，按[运行与恢复](DOC/04-运行与恢复.md)核查。
