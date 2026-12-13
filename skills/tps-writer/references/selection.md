# 直接调试已验证的 plan.jmx

只在本次重发已获授权且风险明确时启动。用 `Get-FileHash .\plan.jmx -Algorithm SHA256` 核对交付摘要，调试结束后再核一次。单选直接打开原文件，无需禁用其他请求或另存副本。

## 选择什么，谁来执行

以“查询披萨语录 [T01]”和“查询我的评分 [T02]”为例，实际编号见本轮计划。编号区分大小写，不带方括号。

| target | 线程数为 2 时的实发范围 |
| --- | --- |
| `ALL` | 访客访问 T01 一次，两个账号各访问 T02 一次 |
| `T01` | 只有访客访问 T01 一次，不带账号 Cookie |
| `T02` | 只有两个账号各访问 T02 一次 |
| 未指定、空值、未知编号或纯数字 | 零业务请求 |

默认线程数为 1，登录目标使用第一行账号。设为 N 时，使用本地账号文件的前 N 行数据，表头不计。每个目标的结果按实发 Cookie 回查行号。保持一轮一次循环，关闭持续时间调度。

含登录目标时，保留本轮计划同目录下的 `.private/accounts.csv`，即使本次只调试访客。原生 CSV 数据文件设置在线程启动时读取文件。需要查询值的目标还需同行对应的 `.private/ctokens.csv`。纯访客计划不需要账号文件。账号材料只留在获授权的本机，不要把会话值粘贴到 JMX。

## 在 JMeter 5.6.3 图形界面运行

1. 打开 `plan.jmx`，先检查“选项”里的“运行前自动保存”确实未勾选。已有 Java 偏好可能覆盖启动参数。请记下原设置，调试完关闭文件并按需恢复设置。
2. 点根节点，在“用户定义的变量”表中把 `target` 的值改成 `ALL` 或一个接口编号，按回车提交。保留默认的 `${__P(target,)}` 且未传启动属性时不发送，清空也不发送。
3. 如需两个账号，点“接口试跑”把“线程数”改为 `2`。保持循环次数为 `1`。点“启动”。查看“选项 → 日志查看”，必要时仅在本机临时启用“查看结果树”，其中可能含账号信息。
4. 结束后可改选其他已授权目标再次启动。关闭测试计划时放弃本次编辑，不覆盖交付文件。

“HTTP 请求默认值”里是公共地址。展开“遍历本次选择 → 按请求名执行”，点中文请求查看方法、例外地址、路径、查询参数和正文。请求下可单独编辑请求头、HTTP 状态、业务和登录失效断言。改标题时保留末尾的唯一编号。修改计划内容后须另作新版本整批复验。

## 在 PowerShell 运行

在 `plan.jmx` 所在目录执行。下面一次只运行所选目标，例中选 T02 和两个账号。全选用 `ALL`，单选访客用 `T01`。每次调试保存到新的本机目录，避免混入本轮 `result/full.jtl`、报告和交接结论。

```powershell
$target = 'T02'
$accounts = 2
$debugDir = New-Item -ItemType Directory -Path ("debug-" + [guid]::NewGuid().ToString('N'))
jmeter.bat -n -t .\plan.jmx "-Jtarget=$target" "-Jaccounts=$accounts" `
  '-Jsample_variables=account_no' '-Jjmeter.save.saveservice.url=false' '-Jhttpclient4.retrycount=0' `
  -l (Join-Path $debugDir.FullName 'debug.jtl') -j (Join-Path $debugDir.FullName 'debug.private.log')
```

在本机日志查找 `TPS_MISSING`（未选或空值）、`TPS_INVALID`（编号无效）、`TPS_BAD_LAYOUT`（编号重复或缺失）、`TPS_BAD_ACCOUNTS`（账号行或线程数异常）或 `TPS_BAD_TOKENS`（查询值缺失）。若出现 `accounts.csv must exist and be readable`，先检查相对路径和文件可读性。不要用空账号或重复行填补缺项。

调试记录仅说明本次选择的结果。即使手工选择 `ALL`，也不能替代 Writer 的整批核对。需要交接时，按[整批验证说明](execution.md)重新核对授权和范围，在独立轮次运行 Writer。
