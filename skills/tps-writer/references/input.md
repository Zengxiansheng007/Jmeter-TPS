# 浏览器输入与确认

每条 cURL 从新行开始，可在前一行写中文标题。支持 Bash 反斜线、Windows cmd 的 `^` 续行和 curl.exe。两列 Markdown 表格写标题和完整命令。链接作为别名时，必须能唯一对应同批的一条完整请求。链接文字本身是网址时，须与实际地址一致。同地址不同方法、业务头、正文、编码或查询次序均分别保留。有歧义时补贴完整命令。下面只用虚构地址和数据。

```text
查询订单
curl 'https://shop.example.invalid/orders?tag=a&tag=b' -H 'X-Client: demo'
[订单列表](https://shop.example.invalid/orders?tag=a&tag=b)

| 标题 | 请求 |
| --- | --- |
| 录入备注 | curl.exe ^"https://shop.example.invalid/notes?draft=1^" -H ^"Content-Type: text/plain; charset=UTF-8^" --data-raw ^"演示备注^" |
```

正文可用内联 JSON、URL 编码表单和纯文本。字符编码取 Content-Type 的 charset，缺省 UTF-8。支持 `-X`、`-H`、`-b`、`--url`、`-d`、`--data`、`--data-raw`、`--compressed`、`-L` 和 `--location`。仅明确要求时标记同源跳转。上传、二进制、动态签名和需额外凭据的内容应先澄清。抓包 Cookie 和 URL 查询 ctoken 不写入草稿。正文和普通参数会出现在脚本中，请先替换隐私内容。

按[逐目标确认与编辑断言](assertions.md)说明判据依据、核对正反例并处理实测差异。

## 已有授权会话

从技能目录执行。假定上例已保存为本机 batch.md，两个接口均约定 HTTP 2xx、有效 JSON、顶层布尔值 success 为 true 且无登录失效提示。T01 是访客，T02 需要已有会话。按实际约定设置每个目标。

```powershell
python -B -X utf8 scripts/writer.py --requests batch.md --out trials --guest-target T01 --login-target T02 --accounts local.tsv --rule T01=success --rule T02=success
```

- 账号文件采用 UTF-8，首行为 `cookie`，后续每行一份完整 Cookie。行号从 1 开始。也可用 `--accounts-stdin` 读取完整单行 Cookie 或同样格式的数据。纯访客无需账号。不要将真实值写进命令行、对话或仓库。
- 只有接口负责人明确确认数值 0 表示成功时，才将该项 `--rule` 替换为 `--confirmed-code-zero T02`。其他目标保持原判据。只有已有约定或实测证据要求查询令牌时，才加 `--ctoken-target T02 --ctokens 本机文件`，表头为 `ctoken`，行序与账号文件相同。
- 如遇同地址别名无法消歧、账号缺失或规则未定，按清单一次补齐，重新核对编号与身份映射。缺少 Java 或 JMeter 时只保留可还原内容的离线草稿。

## QuickPizza 预检

[本机虚构样例](loopback.md)只用于离线核对。使用 `--quickpizza` 时，限 QuickPizza 官方演示环境或本机受控环境的两个只读 GET 路径。语录要求非空字符串数组，评分允许空数组。两者均要求 HTTP 200、有效 JSON 且无明确登录失效提示。此配置使用约定好的身份和判据，预检不登录。

```powershell
python -B -X utf8 scripts/writer.py --requests references/loopback.md --out trials --quickpizza
```

可向授权人集中说明本次环境，询问“是否允许在该环境用两个不同演示账号分别登录，并执行一轮访客查语录 1 次、两账号各查评分 1 次，共 3 条业务样本，按清单逐项检查？”登录准备另计。

## 核对清单

`preflight.json` 记录本次目标、身份、规则、预计组合和范围摘要。授权后保持原有参数并追加 `--authorize 本次摘要`，再次核对相同范围时可改用 `--approval 上次已确认目录/preflight.json`。摘要仅用于核对本地材料是否变化，不能替代真实授权。若旧授权不适用，先去掉旧引用，展示更新后的清单并取得必要确认。

同一授权下的原清单、派生清单和执行轮都关联首次授权目录下的 `.private/`。只预检不会消耗授权，已知安全的同范围只读查询可以继续复用。并发执行、未完成、记录缺失或损坏时，先核实上次结果与重发风险，重新确认。保留该目录和各轮的私有引用，切勿分享。单选和整批都会核对同一目标的重发风险和重复故障。

`preflight.status` 为 `blocked` 时命令退出码为 2，`pending` 或 `approved` 时预检退出码为 0。预检不会生成业务样本。
