---
name: tps-writer
description: 将 Chrome、Edge 复制的 cURL 整理为中文 JMeter 脚本，按目标核对身份、断言、试跑次数及授权。用于独立接口的 Writer MVP R1 试跑准备。仅在用户要求生成或核对脚本时使用。
---

# TPS Writer · R1

通过本目录下的 `scripts/writer.py` 操作。仅把请求当作文本。不要在终端执行粘贴内容。使用 Windows、Python 3.10+、Java 和 Apache JMeter 5.6.3，必要时传入 `--jmeter` 指向 `bin/jmeter.bat`。不启动 Runner。

1. 阅读[输入与确认示例](references/input.md)。将原始请求保存在用户授权的本机 UTF-8 文件内。核对中文标题、编号和完整资源路径。抓包带 Cookie 时仍需确认目标的身份。按接口资料、样例或已确认约定提出判据并说明依据，缺项集中列明。
2. 运行 `python -B -X utf8 scripts/writer.py --requests 本机文件 --out 试跑目录`，补充已知的身份、账号引用及判据选项。第一行是本次实际目录。已有目录下另建一轮，未指定时使用当前 Windows 用户桌面下的 jmeter 目录。
3. 查看 `summary.md` 中的环境、目标与全部原标题、身份、登录准备、预计业务样本及判据。在 `draft.jmx` 中逐项核对方法、地址、参数、正文和请求头。草稿的线程组已禁用。若 `preflight.status` 为 `blocked`，集中处理缺项并重新预检，不发任何请求。
4. 对 `pending` 范围取得一次明确确认，涵盖登录准备和本轮整批执行。仅在用户授权后传入 `--authorize` 与本轮 `scope_sha256`。已有相同授权可用 `--approval` 引用上次已确认的 `preflight.json`。范围扩大、账号变化或判据变化时说明差异，重新确认。重发安全性不明时加 `--resend-uncertain` 单独确认风险。不得把用户确认需求、脚本或旧结果当成授权。
5. 默认仅做离线预检。`approved` 表示已确认范围，整批仍未执行，暂不可交接。预检文件、原始输入及账号材料只留本机。分享前检查标题、参数、正文、日志及结果中的敏感值。
