# 运行指南

## 离线检查

从技能根目录使用 PowerShell，或把脚本路径换成本技能内的绝对路径。需要 Windows 和 Python 3.11+，仅用标准库。以下命令使用虚构的图书查询示例，只读本机文件，无需启动服务。

```powershell
python -B -X utf8 scripts/runner.py inspect assets/demo.jmx
python -B -X utf8 scripts/runner.py plan assets/demo.jmx
python -B -X utf8 scripts/runner.py plan assets/demo.jmx --options assets/demo.json
```

第一条给出启用清单。第二条故意省略选项，返回缺项和退出码 2。第三条可见仅选中 T01，正式档 1 并发、3 秒，试跑和复验单列。示例中的本机端口可能被其他服务占用，练习到审阅即可。

`checked` 只表示完成检查。看 `inspection.issues` 和各项 `eligible`。位置 `/1/1/4` 表示从根按兄弟顺序取第 1、1、4 项，计入已禁用项。零样本时先查启用项、线程与循环、依赖和判断依据。仅一次循环会很快结束，不能据此断定零样本。

预检清单、计划、汇总和链接只展示由通用业务词组成的简短名称。其余名称按编号显示，例如“接口 T01”。通过编号和树位置在本机原件中核对请求。批次目录中的脚本名也按同一规则处理。汇总隐藏含未知词的诊断详情，请在本机核对原始记录。

支持标准线程组、简单控制器内独立的 HTTP(S) 请求、固定环境、HTTP 默认值、请求头、用户变量、脚本目录内 CSV、常量定时器、JSON 路径或响应正文业务断言。`dependencies` 逐项列出生效组件。常量定时器的静态延迟见 `delay_ms`，变量值不展开。CSV 按表头或指定变量名和引号设置核对每条记录的列数。

脚本函数、自定义代码、动态目标、代理、自动重定向、嵌入资源、额外文件写入和业务链需先处理。禁用的组件也可能被引擎反序列化。遇到不支持的结构，说明位置，请工程师处理后复查。

## 准备与核对计划

使用本机 UTF-8 JSON 对象，不允许字段重名。按清单编号选请求，所有相对文件路径按调用目录解析，JMX 内 CSV 仍相对原件目录。真实地址和文件名只写进本机私有输入。不要把地址放进聊天或命令参数。可按 `assets/demo.json` 结构准备自己的选项。

| 字段 | 含义 |
| --- | --- |
| `origin` | 必填。唯一 HTTP(S) 协议、主机与可选端口，须与生效环境一致。 |
| `selected`、`repeatable` | 必填。分别列出所选编号及明确允许重复调用的编号，后者覆盖前者。执行按树序。 |
| `start`、`end`、`step` | 起点与上限必填，正整数。建议步长 50，粗测次数有限时增大固定步长，末档补齐上限。 |
| `duration`、`ramp` | 正式档默认 180 秒，内含升压 10 秒。升压非负且小于总时长。 |
| `thresholds` | 公共上限 `p95_ms` 默认 2500，`error_pct` 默认 0.5，单位为百分数。可用十进制字符串。`min_samples` 可选正整数，默认不设，提示小样本风险。 |
| `overrides` | 逐项覆盖，例如 `{"T02":{"p95_ms":"1800","min_samples":100}}`。 |
| `limits` | 每项 `coarse`、`fine`、`repeat` 默认 5、3、2 次。可分别设 `target_runs`、`batch_runs` 正式档总次数上限，`target_seconds`、`batch_seconds` 是包含试跑和开销的时间上限。 |
| `overhead` | 秒数。`trial` 默认 30。每次启动另计 `prepare` 10、`wait` 5、`report` 15，试跑也计。 |
| `output` | 本机私有根目录，默认当前用户实际桌面的 `jmeter/runner`。避免共享、同步和过长路径。 |

`estimate` 按用满阶段额度估算，实际还受 `limits` 和 `remaining` 限制。默认每接口正式 10 次，共 1800 秒负载，另加试跑及各项开销，总计 2160 秒。每次启动按 `trial_cost` 或 `stage_cost` 监控进程（默认 60 秒或 210 秒），同时受单接口与整批剩余时间限制。超时不能作完整测量。时间或次数不足以保留试跑、首档和一次复验会拒绝计划。只够最低额度时，即便一次启动失败耗时也可能让恢复预算不足。

以下变量分别指向工程师的本机 JMX、选项文件和可选的新确认单文件。确认单只供本机核对实际地址及文件位置，使用已存在目录下的全新文件名。可省去 `--private-sheet` 及其参数，直接对照本机原件和选项。

```powershell
python -B -X utf8 scripts/runner.py plan "$source" --options "$options" --private-sheet "$sheet"
```

核对 `plan.sha256` 原件摘要、`digest` 计划版本、`origin_id` 与 `output_id` 指纹、`targets` 的编号和判据、`tiers`、`limits`、`estimate`、`warnings` 和 `protection`。未明确批准这批计划时，停在 `review`。

## 获准后执行

确认本机已有可信 JMeter 5.6.3，`JAVA_HOME` 指向带 `java` 和 `javac` 的 JDK。可用 `--jmeter-home` 指定 JMeter 根目录，省略时依次使用 `JMETER_HOME` 或 PATH 中的 JMeter。运行需要本机写入权限和对应环境的调用许可。

按[主流程的批准规则](../SKILL.md)核对后，`$approved` 使用该次审阅结果顶层 `approval` 的完整值。该值随批次和恢复记录变化，不能替换为 `plan.digest`。

```powershell
python -B -X utf8 scripts/runner.py run "$source" --options "$options" --approve "$approved"
```

命令输出 UTF-8，每行一个 JSON。沿 `report` 相对路径在已确认根目录打开 `index.html`，刷新查看最新状态。`stage` 事件包含本档证据，`target` 和 `finish` 事件列出结论。每次执行留存 `plan.jmx`、`result.jtl`、`jmeter.log`、`console.log`、`stage.json` 及原生报告。核对 GUI 时只打开副本，避免在 GUI 另行运行。

- 完整正式档按本档原生目标行的 `throughput`、`errorPct`、`sampleCount` 和实际 P95 列判定，使用原值比较。禁止按 JTL 或命令行速率重算。
- 每档核对原生结束摘要与 JTL 记录数，已有报告还要核对原生目标行的样本数。计数仅用于核实完整性。只有整份报告缺失且证据完整时，才离线生成 `report-recovered`。已有报告缺关键值时暂停该接口。混入其他目标或批次归属不明时暂停整批。独立调用 `native.assess` 且无引擎日志时，调用方须先核实同档来源和全部样本，才能声明 `complete=True`。
- 由低到高粗测。普通超标后停止向上探测，在相邻合规档与超标档间取整数中点。全合规且中间峰值时可补测峰值两侧中点。共用细测额度。首次整档总 TPS 降序，同值优先高并发。每候选最多复验一次，两次合规且复验 TPS ≥ 首次的 90% 才入选。只有完整有效却未通过的复验可按余量递补。
- 正式档按约 10 秒的原生 `+` 区间保护。连续两条有效区间各自错误率 ≥ 10% 时中止该接口，连续 120 秒无有效区间时请求停止并暂停该接口。累计 `=` 行不计。用户停止和硬预算优先。
- 在批次目录创建名为 `STOP` 的空文件或按 Ctrl+C。核对停止请求时间与实际结束时间。共享问题或影响不明时暂停整批，保留上次完整页面。

退出码 0 表示离线成功或本批实际执行项全部复验通过。2 表示缺输入、未获匹配批准或操作出错。3 表示暂停、中止、部分完成或汇总更新失败。4 表示已执行完毕但存在无合规档或复验未通过项。以逐项状态及证据为准。

## 如何核对并发和时间

- 首页列出计划并发阶梯。每个接口的入选并发数指通过复验的候选档。未入选时留空，详情仍能逐档查看。
- 明细中的设置并发数来自该次运行的线程组。实际活跃线程数直接列出同档 JTL 的 `grpThreads` 观测值，按数值去重，超过四种时显示两端。它只代表采样时刻的线程数，不能推断全程并发。缺列或记录无效时显示“—”。
- 试跑固定单次。正式档的计划时长包含升压。采样开始时间和采样结束时间来自对应原生 HTML 的 Start Time 和 End Time，按生成报告的本机时区显示，精确到毫秒。缺少可核对的起止时间时显示“—”，不使用进程时间代填。
- 新 JTL 和报告使用 `yyyy-MM-dd HH:mm:ss.SSS`。缺报恢复时，对旧版毫秒时间戳只在私有临时副本中转换时间列，仍由 JMeter 离线生成报告。原件和已存在的报告保持原样。报告的性能指标始终直接读取 JMeter 原值。

## 恢复

保留输出根目录的 `.runner`、批次内 `batch.json` 和 `snapshot.json`。使用同一输出根目录与目标顺序，`$previous` 指向最近一次暂停、中止或部分完成的批次目录。先只运行审阅。

```powershell
python -B -X utf8 scripts/runner.py plan "$source" --options "$options" --resume "$previous"
```

对比 `previous_digest`、`changes`、`affected`、`selected`、`skipped`、`spent` 和 `remaining`。核对受变更影响的接口、待试跑项和跳过项。判据、请求或所用数据变更会把受影响的已完成项重新列入试跑。共享环境或负载条件变更影响全部接口。范围无法确认、记录不完整或预算不足时先排查，不得绕过恢复来重置额度。获准后把新批准值用于同一恢复计划。

```powershell
python -B -X utf8 scripts/runner.py run "$source" --options "$options" --resume "$previous" --approve "$newApproval"
```

新批次从受影响接口试跑开始，已消耗额度继续计入。先前结论在原批次核对，不跨批组合首次和复验。
