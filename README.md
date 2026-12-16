# Jmeter-TPS

## 用手写 JMX 做逐接口压测

独立的 [jmeter-runner MVP](skills/jmeter-runner/SKILL.md) 接收工程师维护的脚本。先离线检查接口、文件依赖和业务断言，列出可测项及需要处理的问题。原件保持不变。每次执行只在副本里启用当前目标，按原来的层级保留参数、信息头和断言。

先试一句“用 `$jmeter-runner` 只检查我提供的 JMX，列出启用项和可能导致零样本的配置”。这一步不会启动压测。执行前核对测试环境、接口可重复调用许可、并发范围、预算、判据和停止条件。示例中的参数只用于说明，实际执行须获得明确许可。

获准后，Runner 逐接口试跑、粗测、细测和复验。中文离线汇总链接到各次原生报告。排名使用本档 JMeter 报告中包含失败请求的整档总 TPS，所有已有性能指标直接引用原值。入选档同时展示首次与复验读数，结论仅覆盖实际测过的档位。

[需求 v1.1](docs/requirements/jmeter-runner.md) · [执行附册](docs/requirements/agent/jmeter-runner.json) · [实施规格 #11](https://github.com/Zengxiansheng007/Jmeter-TPS/issues/11) · [验证记录](evidence/runner/README.md)

在 Windows 使用完整 JDK、JMeter 5.6.3 和 Python 3.11 或更高版本。Runner 的自动化测试仅使用合成数据和本机接收端。按技能说明设置运行环境后，可从项目根目录运行 `python -B -X utf8 -m unittest discover -s tests -p "test_runner_*.py" -v`。检查跳过项，分别记录离线、本机模拟和另行授权的实际环境证据。

## 用 cURL 编写验证脚本

[Writer MVP R1](skills/tps-writer/SKILL.md) 把 Chrome 或 Edge 复制的多条 cURL 整理成一份可编辑的中文 JMeter 测试计划。获准且身份准备完成后，Writer 显式选择 `ALL`，只运行最终 JMX 一轮，逐一核对每个目标和身份是否恰好尝试一次。脚本也能直接单选接口调试。

[查看 R1 验收记录](evidence/r1/README.md) · [需求规格](docs/requirements/jmeter-tps-writer-mvp.md) · [决策记录](docs/interviews/jmeter-tps-writer-mvp.md) · [项目术语](GLOSSARY.md)

**R1 验收通过**　2026-12-13，QuickPizza 公开站点两个不同的官方演示身份均登录成功。真实 JMeter 启动一次，访客查语录 1 次，两个账号各查评分 1 次，3 条业务样本全部通过。首次 401 与重新授权后的成功记录分开保留，详见[验收记录](evidence/r1/README.md)。

## 先离线预检

在 Windows 上准备 Python 3.10+、Java 和 Apache JMeter 5.6.3。下例从项目根目录用 PowerShell 运行，假设 `java` 和 `jmeter.bat` 在 PATH 中。也可用 `--jmeter` 指定 `bin/jmeter.bat` 的完整路径。

```powershell
python -B -X utf8 skills/tps-writer/scripts/writer.py --requests skills/tps-writer/references/loopback.md --quickpizza --out trials
```

这个[本机示例](skills/tps-writer/references/loopback.md)无需启动服务，不登录、不发送请求。打开输出首行所示目录，查看 `summary.md` 中的两个目标和预计的 3 条业务样本。用 JMeter 打开 `draft.jmx` 核对请求，草稿线程组已禁用。`preflight.status` 为 `pending` 表示等待授权，`blocked` 时先按清单补齐材料。

## 用自己的请求整批验证

1. 把浏览器 cURL 作为文本保存在本机 UTF-8 文件中，按[输入说明](skills/tps-writer/references/input.md)指定各目标的身份和判据。[QuickPizza 双账号验证](skills/tps-writer/references/quickpizza.md)使用两条官方查询和固定版本的基础登录示例重新预检。两条身份记录须对应不同账号，任一登录失败即停止。其他系统只使用已有授权会话。
2. 首次发送前确认环境、目标、身份、登录准备、预计次数和判据。获准后在对应预检命令上追加 `--authorize <scope_sha256> --execute`，摘要取自该次 `preflight.json`。
3. 同范围只读查询仍在授权内且可安全重发时，可用 `--approval <已批准的预检文件>` 代替 `--authorize` 和摘要。保留首次授权目录下的 `.private/approval-history` 及各轮私有引用。记录缺失、范围扩大、判据变化或重发风险不明时先重新确认。
4. 每轮独立保存，默认根目录为当前 Windows 用户实际桌面下的 `jmeter`，可用 `--out` 指定。按[交接说明](skills/tps-writer/references/execution.md)对实际整批目录运行 `python -B -X utf8 skills/tps-writer/scripts/writer.py --verify <轮次目录>`。检查 `plan.jmx` 的 SHA-256、`result/full.jtl` 中的实际身份与断言、`report/index.html` 中的逐目标统计及 `summary.md` 的交接结论。

仅原生报告损坏且同轮 JTL 完整时，可用 `--rebuild-report <轮次目录>` 离线重建。业务失败或脚本改动按[故障复验说明](skills/tps-writer/references/recovery.md)另开整批。单选成功不能补齐原轮。

## 用同一份 JMX 调试

仅在本次重发获准后启动。以两个账号各查一次评分为例，GUI 打开 `plan.jmx`，关闭“运行前自动保存”，在根节点把 `target` 改成 `T02`，将“接口试跑”的线程数改成 `2`，保持一次循环。退出时放弃编辑。命令行传 `-Jtarget=T02 -Jaccounts=2`，按[完整 PowerShell 示例](skills/tps-writer/references/selection.md)另存调试结果。

默认不选接口。未选、空值或无效编号均为零业务请求，原因见本机日志。纯访客计划无需账号文件。混合计划的原生 CSV 在线程启动时读取，即使只选访客 `T01` 也保留计划旁的 `.private/accounts.csv`。访客请求不带账号 Cookie。

## 测试与历史版本

在项目根目录运行以下命令。R1 测试使用本机接收端和虚构数据，GUI 测试需完整 JDK，建议使用 JDK 17。检查是否有因环境缺项跳过的测试。

```powershell
python -B -X utf8 -m unittest discover -s tests -p "test_*.py" -v
```

- [历史 Writer v0.3](skills/jmeter-tps-writer/SKILL.md) 沿用原样、单账号、最终验证三个阶段。[历史规格](docs/specs/)和[研究记录](docs/research/)保留当时的依据。正式压测和性能判定见本页的 jmeter-runner。
- 新规格和工单见 [Jmeter-TPS Issues](https://github.com/Zengxiansheng007/Jmeter-TPS/issues)。历史编号见 [POC 规格](https://github.com/Zengxiansheng007/coedx-home/issues/155)和 [v0.3 规格](https://github.com/Zengxiansheng007/coedx-home/issues/161)。
- 原始抓包、身份材料、准备记录和私有日志只留本机。分享前人工检查标题、参数、正文、错误信息和报告。仅分享脱敏的 JMX、JTL、完整 `report/` 和中文摘要。
