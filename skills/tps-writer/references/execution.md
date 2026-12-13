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
- 整批执行退出码 `0` 表示本轮满足交接条件，`1` 表示核对未通过，`2` 表示未执行整批。中断、超时或重发安全性不明时，保留原轮，先确认服务端结果和重发风险。

## 交接复核与报告重建

在保留本地证据的机器上，从技能目录运行以下命令。把目录名替换为 Writer 输出的实际目录。两种操作都不登录、不运行 JMX、不发送业务请求。

```powershell
python -B -X utf8 scripts/writer.py --verify 原轮目录
```

只读复核应退出 `0` 并显示“可交接”。Writer 从预检清单重新核对选择、启动次数、账号绑定和 JTL 组合，比较执行前、执行后、交付时与当前 JMX 的 SHA-256。它还核验摘要、原生报告目录、`statistics.json` 和网页实际显示的统计表。打开 `report/index.html`，确认每个目标的完整标签、样本数、错误数及合计。单选通过、脚本已修改或业务证据不全均不能交接。修正输入、身份或判据后，按更新的范围重新预检和整批复验。

仅原生报告损坏时，保留原文件，用 JMeter 5.6.3 的 `-g` 从 `result/full.jtl` 生成新报告。必要时加 `--jmeter` 指定安装路径。

```powershell
python -B -X utf8 scripts/writer.py --rebuild-report 原轮目录
python -B -X utf8 scripts/writer.py --verify 重建目录
```

成功时首行给出新建的 `rebuild-*` 目录。使用里面的 `summary.md` 与整个 `report/`，保留上级原轮的 `plan.jmx` 和 `result/full.jtl`。核对重建目录时仍需原轮记录。原目录的复核只检查旧报告，不会把新报告的结论写回原轮。

**分享范围**只包含以上四项。中文摘要含账号引用和[GUI 与命令行复跑说明](selection.md)。本地保留原始抓包、草稿、预检和登录准备记录、`.private/`、`result/execution.json` 和 `*.private.log`。分享前人工复查标题、业务参数、正文、错误信息和报告。自动检查只能识别已知凭据、字段及可区分的原值，无法判断任意业务文本是否保密。
