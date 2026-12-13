# QuickPizza 双账号整批验证

## Agent 准备输入

在用户允许访问的范围内，按 [Grafana 官方练习示例](https://github.com/grafana/quickpizza/blob/3877d1afb0b446df042b0e88dcc6c783b7f9a8d5/k6/foundations/17.login-action.js) 准备下列两个只读请求，保存为本机文件 `queries.md`。仅作为 Writer 输入。

```text
查询披萨语录
curl 'https://quickpizza.grafana.com/api/quotes' -H 'Accept: application/json'

查询我的评分
curl 'https://quickpizza.grafana.com/api/ratings' -H 'Accept: application/json'
```

Agent 通过已获授权的只读渠道把[固定版本的练习数据原文件](https://raw.githubusercontent.com/grafana/quickpizza/3877d1afb0b446df042b0e88dcc6c783b7f9a8d5/k6/foundations/data/users.json)按原始字节保存到本机私有目录，例如 `.private/users.json`。不要展示内容、粘贴进命令或提交文件。Writer 按 Git blob `681411efe4bfc390aa639732f618bd11bc90b876` 校验完整文件，只取前两条，按原顺序编号。文件缺失、版本不符、身份缺失或重复均应先补齐。不要改试其他账号、注册新用户或要求用户提供 Cookie。官方评分查询不得改用通用账号文件。单独提供官方语录查询时，使用访客和 `quotes` 判据。

## 确认与执行

从技能目录运行预检，检查实际输出目录内的 `summary.md` 和 `preflight.json`。仅带 `--quickpizza` 可以离线查看约定。要执行双账号验证，先带上练习数据重新预检，以便授权范围包含本轮所选身份、顺序和登录地址。

```powershell
python -B -X utf8 scripts/writer.py --requests queries.md --quickpizza --quickpizza-users .private/users.json --out trials
```

首次发送前确认官方环境、两次 `POST /api/users/token/login` 和一轮业务范围。访客查询语录 1 次，两个账号分别查询自己的评分各 1 次。核对[逐目标判据](assertions.md)后，按已确认的同一范围在上述命令末尾增加 `--authorize 本次范围摘要 --execute`，也可按[输入说明](input.md)复用适用的既有授权。不要预先重放或自动重试。

- 每次[登录](https://github.com/grafana/quickpizza/blob/3877d1afb0b446df042b0e88dcc6c783b7f9a8d5/pkg/http/http.go#L1065-L1125)要求 HTTP 200 和有效的 JSON 会话。官方站按[接口定义](https://github.com/grafana/quickpizza/blob/3877d1afb0b446df042b0e88dcc6c783b7f9a8d5/quickpizza-openapi.yaml#L1250-L1254)及[服务端检查](https://github.com/grafana/quickpizza/blob/3877d1afb0b446df042b0e88dcc6c783b7f9a8d5/pkg/http/http.go#L218-L231)核验 16 字符的 `qp_user_token`。只按账号编号记录每次准备结果和本机会话行。两次登录返回同一会话、响应无法核实或准备中断时，保留 `preparation.json` 和摘要，停止整批执行。先核实异常与重发风险。
- 成功后，按 `preparation.json` 的账号编号和会话行追到 `result/full.jtl`。T01 为 `guest`，不发送 Cookie。T02 每条样本的 `intended_account_no` 是指定行，`account_no` 按实际请求中的 Cookie 唯一匹配本机行。两者必须一致且分别覆盖 1、2 各一次。核对 `result/execution.json` 的 `bindings_verified` 及[整批验证记录](execution.md)。登录准备不进入业务 JTL 或原生报告。响应先后与相同空评分均不证明身份。
- 练习数据、`.private/`、预检与调试原件仅留本机。仅分享经检查的脱敏结果。官方环境不可用时记录“受阻，未完成实测”。

## 受控验证

使用独立的本机测试服务，两个请求改为同一个 `http://127.0.0.1:端口`，把参数 `--quickpizza-users` 换为 `--quickpizza-test-users`，提供本机虚构数据。JSON 顶层 `users` 为数组，每项有 `username` 和 `password`，虚构用户名以 `synthetic_` 开头。禁止在本机模拟时使用官方数据。此结果只证明受控流程，不能代替公开站点实测。其他站点使用[已有授权会话](input.md)，不启用 QuickPizza 选项。
