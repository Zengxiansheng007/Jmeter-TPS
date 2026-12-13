# 整批验证

保留预检时的输入、目标身份、账号、规则和运行环境。确认本轮授权后，在同一条命令中指定 `--execute`。以下示例沿用[输入说明](input.md)的两个目标和已有授权会话。把 `已确认的范围摘要` 换成用户同意的那份清单中的 `scope_sha256`。已有适用的明确授权时，可以用 `--approval 上次已确认目录/preflight.json` 替换 `--authorize 已确认的范围摘要`。

```powershell
python -B -X utf8 scripts/writer.py --requests batch.md --out trials --guest-target T01 --login-target T02 --accounts local.tsv --rule T01=success --rule T02=success --execute --authorize 已确认的范围摘要
```

缺少授权、重复账号或无法匹配的数据行会阻止执行。每个账号占一行，首尾不要留空白。本轮使用 `.private/accounts.csv` 中的 UTF-8 副本。如已确认目标必须带查询值，另存 `.private/ctokens.csv`。两者按同一行号对应，运行期间保持内容与顺序不变。纯访客没有账号文件。不要把私有目录和引擎日志随计划分享。

## 核对本轮

- `preflight.json` 预先列出每个目标和访客或账号编号的组合。原始 cURL 只离线导入，停用的 `draft.jmx` 仅供核对。Writer 对 `plan.jmx` 显式选择 `ALL`，启动一次 JMeter。每个账号一个线程，每个登录目标各尝试一次。每个访客目标整批一次，不带账号 Cookie。
- `result/execution.json` 保存开始和结束时间、返回码、计划前后 SHA-256、预期组合、实际记录以及缺失、重复、意外组合。`result/full.jtl` 保存本轮业务样本，`account_no` 为 `guest` 或实际请求 Cookie 对应的数据行编号。身份不明时为 `unknown`，本轮失败。用本机 `result/full.private.log` 交叉核对引擎启动次数。
- 默认不预热、不重试、不下载页面资源。只有输入明确要求跟随时，才检查每次跳转的协议、主机和端口，跨源即停止。跳转状态序列另记在 `redirect_codes`，同源跳转链只统计为一个业务样本。
- 命令退出码 `2` 表示未执行，`1` 表示本轮未通过核对。执行模式下的 `0` 表示逐组合核对通过。仍需检查 `report/index.html` 的逐目标统计、版本及脱敏情况。中断、超时或重复发送风险不明时，保留原轮，核对影响并取得必要确认后才可重新运行。
