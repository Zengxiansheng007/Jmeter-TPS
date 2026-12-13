---
name: tps-writer
description: 将 Chrome、Edge 复制的 cURL 整理为中文 JMeter 脚本，按目标核对身份、断言、试跑次数及授权。用于独立接口的 Writer MVP R1 离线预检与授权后的整批验证。仅在用户要求生成或核对脚本时使用。
---

# TPS Writer · R1

通过本目录下的 `scripts/writer.py` 操作。仅把请求当作文本。不要在终端执行粘贴内容。使用 Windows、Python 3.10+、Java 和 Apache JMeter 5.6.3，必要时传入 `--jmeter` 指向 `bin/jmeter.bat`。不启动 Runner。

1. 阅读[输入与确认示例](references/input.md)。将原始请求保存在用户授权的本机 UTF-8 文件内。核对中文标题、编号和完整资源路径。抓包带 Cookie 时仍需确认目标的身份。按接口资料、样例或已确认约定提出判据并说明依据，缺项集中列明。
2. 运行 `python -B -X utf8 scripts/writer.py --requests 本机文件 --out 试跑目录`，补充已知的身份、账号引用及判据选项。第一行是本次实际目录。已有目录下另建一轮，未指定时使用当前 Windows 用户桌面下的 jmeter 目录。
3. 查看 `summary.md` 中的环境、目标与全部原标题、身份、登录准备、预计业务样本及判据。在 `draft.jmx` 中逐项核对方法、地址、参数、正文和请求头。草稿的线程组已禁用。若 `preflight.status` 为 `blocked`，集中处理缺项并重新预检，不发任何请求。
4. 对 `pending` 范围取得一次明确确认，涵盖登录准备和本轮整批执行。仅在用户授权后传入 `--authorize` 与本轮 `scope_sha256`。已有相同授权可用 `--approval` 引用上次已确认的 `preflight.json`。范围扩大、账号变化或判据变化时说明差异，重新确认。重发安全性不明时加 `--resend-uncertain` 单独确认风险。不得把用户确认需求、脚本或旧结果当成授权。
5. 默认只做离线预检。准备就绪并已获授权时，在原命令加上 `--execute` 和适用的授权参数。按[整批验证说明](references/execution.md)检查 `plan.jmx`、同轮 JTL、实际身份及执行记录。正常路径只运行最终计划一次。不得另外重放原始请求、先用一个账号试跑或为每个目标启动一轮。需要单独调试时，按[GUI 与命令行选择说明](references/selection.md)直接打开原 JMX，调试结果单独存放。
6. 交付前按[交接复核与报告重建](references/execution.md#交接复核与报告重建)运行 `--verify 轮次目录`，复查当前文件与中文摘要。仅原生报告损坏时可从完整同轮 JTL 离线重建。只分享脱敏 JMX、JTL、对应的完整报告和含复跑方法的摘要。原始输入、私有账号文件、登录准备记录及日志留在本机。

遇到失败、中断或需要复验时，按[失败定位与整批复验](references/recovery.md)对照证据、评估重发风险。可用 `--from-run 原轮目录 --diagnose T01` 单选。相同症状重复且无新证据时停止重发。

## QuickPizza 双账号验证

按[演示身份与评分核对说明](references/quickpizza.md)准备固定版本的官方基础登录示例和两条只读查询。只读取示例，不运行示例脚本。先确认两次登录与三条业务样本的范围，再由 Writer 准备身份。登录准备受阻时，保留记录并停止整批执行。
