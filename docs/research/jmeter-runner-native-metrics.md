# JMeter 5.6.3 运行中的摘要和结束后的报告

核对日期为 2026-12-14。适用于 [jmeter-runner 访谈](../interviews/jmeter-runner.md) 的 Q10、Q17、Q20、Q23–Q24 及第三轮中止规则。只读核对了官方实现、本机配置和已有模拟记录，未启动新的 JMeter 任务。

## 在不重算指标的前提下，运行中能看到什么

1. JMeter 会把一段时间内的增量结果标成 `+`，把累计结果标成 `=`。两类记录可能在同一时刻出现。识别连续两次区间异常时，不能把一条增量和一条累计当成两个区间。结束时还可能输出最后一段和总计。依据见 [5.6.3 的增量与累计分支](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/core/src/main/java/org/apache/jmeter/reporters/Summariser.java#L158-L199)和[结束时的汇总](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/core/src/main/java/org/apache/jmeter/reporters/Summariser.java#L274-L297)。
2. 命令行摘要原生包含样本量、速率、平均值、最小值、最大值、错误数和错误百分比，没有 P95。读取原生错误百分比可作为中止信号之一。不能从摘要的平均值或最大值推断 P95。依据见 [5.6.3 摘要格式](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/core/src/main/java/org/apache/jmeter/reporters/Summariser.java#L316-L355)。
3. [官方属性手册第 19.26 节](https://jmeter.apache.org/usermanual/properties_reference.html#summariser)列出可设置的摘要间隔，默认 30 秒。本机 `bin/jmeter.properties` 第 851–864 行启用了名为 `summary` 的摘要，30 秒一行是注释中的默认设置。实际以本次运行参数为准。输出取决于样本事件和时钟边界，配置间隔不保证每次都准时出现新行。见 [5.6.3 的触发条件](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/core/src/main/java/org/apache/jmeter/reporters/Summariser.java#L158-L199)。收不到摘要不代表错误率为零。运行超时和用户要求停止应另行处理。
4. [官方报告说明第 14.1 节](https://jmeter.apache.org/usermanual/generating-dashboard.html#overview)说明可以在结束后或按需生成报告。统计表有三个可配置的百分位。判定 P95 前必须确认本档实际列名与配置，不能仅凭百分位字段的顺序推断。

## 本机原始值的对照

在 2026-12-13 23:25:13 写入的同一次本机模拟记录中，`Writer-local-fix/verified-rerun/verified/result/console.private.log` 的累计摘要有 3 个样本，速率为 `0.9/s`。同目录下 `report/statistics.json` 的 `Total` 行也是 3 个样本，`throughput` 为 `3.8071065989847717`。两值皆直接摘录，未作换算。记录说明两处数值可能不同，未验证具体差异原因。该记录仅用于核对数据来源，与用户的 PC 端脚本无关。

## 对需求的影响

- 已确认的 Q23 要求用同档报告内的原始值排名和判断合规。运行中的摘要不替代报告，也不能在缺报告时拿来填补数据。
- 可选设计是用 JMeter 自己输出的区间错误百分比决定是否提前停止。何时中止、停止范围及超时条件由用户确认。具体间隔和阈值属于产品选项，官方资料没有为本项目给出通用合格值。
- 关于中断后仍有多少数据、输出缺失时怎样处置、能否及时停下，还需在后续有授权的验证中检查。本次没有验证自动中止功能。
