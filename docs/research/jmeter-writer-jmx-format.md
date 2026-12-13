# Writer JMX 可读性评审 · 2026-11-22

Codex 按 research-guided 完整流程评审。目标为复核两份 JMeter 5.6.3 计划的 GUI 树、账号、断言、试运行设置与可复用布局。两名子代理分别静态解析附件和检索 Apache 文档。仅使用用户指定的本地文件、项目生成器、公开一手来源及虚构 JSON。没有运行附件或访问业务站点。

## 本地证据

| 检查项 | 用户手写 PC端.jmx | Writer 95ffffa 的实际 plan.jmx |
| --- | --- | --- |
| GUI 树 | 32 个组件。组首先放 HTTP 请求默认值和 CSV，其后平铺 8 个中文业务请求，启用 2 个。请求下有各自的头管理器、JSON 断言。组尾 3 个监听器，另一个停用请求下还有停用的查看结果树。 | 6 个组件。账号线程组内有绑定账号的 JSR223 取样器和 T01，T01 下有头管理器和 JSR223 断言。 |
| 输入与展示 | 两个启用的请求分别为 POST 和 GET。共用协议与主机写在默认值，请求保留各自路径。 | 此次生成所用的两条 cURL 均为相同 POST，得到一个目标。当前生成器只把 T 编号写入采样器名称，覆盖核对也使用标签，改名需同步调整核对。 |
| 账号 | CSV 为本机绝对路径，显式变量 cookie，所有线程共享，EOF 回卷，未跳过首行。两个启用请求的头管理器都没有 Cookie，计划中没有 HTTP Cookie Manager。仅凭 CSV 节点无法证明会话已发送。 | HTTP 头显式引用每线程绑定的账号 Cookie。账号编号参与分轮 JTL 核对。 |
| 执行 | 80 线程、循环 -1、调度 7200 秒、启用跟随重定向。 | 此样例循环一次，线程数可覆盖，关闭跟随重定向；同一份计划用于单账号和全账号。多目标生成器在第二个及后续目标附同步定时器。 |

## 公开证据与对照

检索主题为 JMeter scope、CSV Data Set Config sharing、SyncTimer、listeners 和 JSON Assertion 5.6.3。阅读 Apache 手册对应组件、最佳实践及两个断言类的发布源码。

- 请求下的头管理器作用于局部，共同协议、主机等可以由 HTTP 请求默认值继承。跨主机输入需要保留明确的主机差异。定时器在作用域内的采样器执行前生效。[作用域](https://jmeter.apache.org/usermanual/test_plan.html#scoping_rules) · [组件手册](https://jmeter.apache.org/usermanual/component_reference.html#HTTP_Request_Defaults)
- 共享 CSV 的取行由线程调度决定，不能从线程启动序号反推取到的行。相对路径以活动计划所在位置为基准。表头、回卷和 EOF 需和输入约定匹配。普通串行排列请求只保证单线程内顺序，跨账号等候需同步。[CSV](https://jmeter.apache.org/usermanual/component_reference.html#CSV_Data_Set_Config) · [同步定时器](https://jmeter.apache.org/usermanual/component_reference.html#Synchronizing_Timer)
- GUI 查看结果树适合少量调试样本，施压时应控制监听器开销。[Apache 最佳实践](https://jmeter.apache.org/usermanual/best-practices.html#lean_mean)
- 本机直接调用 JMeter 5.6.3 两个断言组件的 getResult，使用合成响应，启用期望值校验、关闭正则。样例的 JSONPath 为 `$.success`，期望为不加引号的 true；候选 JMESPath 在表达式内先做布尔比较，再校验结果为 true。[JSONPath 源码](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/components/src/main/java/org/apache/jmeter/assertions/JSONPathAssertion.java#L107-L167) · [JMESPath 组件](https://jmeter.apache.org/usermanual/component_reference.html#JSON_JMESPath_Assertion)

| 顶层 success 实际值 | 手写计划同配置 JSON 断言 | 原生 JMESPath 严格布尔比较 |
| --- | --- | --- |
| 布尔 true | 通过 | 通过 |
| 字符串 "true"、布尔 false、null 或缺字段 | 失败 | 失败 |
| 数组 [true] | 通过 | 失败 |

结论为采用手写计划的业务树布局；账号绑定、覆盖计数、严格业务校验和分阶段试跑沿用现有需求。针对原生断言数组行为做了一次定向补证，已有源码与本机对照，技术覆盖充分。以上是组件与文件评审，改版后的 GUI 手动试跑、JTL 兼容与迁移需在实施阶段验证。具体外观由用户决定。

## 本轮补充 · 从 cURL 导入后整理原生 JMX

**问题与范围。** 用户已选定一份 JMX 用于 GUI 单账号手试与 CLI 两轮试跑，要求评审其导入、会话处理、CSV、头管理器与公共地址五步。沿用 research-guided 完整路径，由 Codex 负责查证。优先级依次为账号是否真正发出、导入器是否引入额外请求、整理前后请求是否等价。核对基线为本机 Apache JMeter 5.6.3 和 Writer 95ffffa，仅用公开资料和虚构输入。

| 查证项 | 一手依据与读到的行为 | 对 Writer 的建议 |
| --- | --- | --- |
| 导入入口 | 工具菜单的 Import from cURL 接收文本或文件，创建 HTTP 采样器；未支持或忽略的选项可以在采样器注释中看到。5.6.3 的分词规则和 GUI 文本框处理不能代替 Windows cmd 语义核对。[Apache 导入手册](https://jmeter.apache.org/usermanual/curl.html) · [固定版本分词实现](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/protocol/http/src/main/java/org/apache/jmeter/protocol/http/curl/BasicCurlParser.java#L795-L851) | 手工导入时核对方法、原地址、请求头、GET 查询和正文。对于带 JSON 的 Windows 复制格式，须检查引号和续行还原。在自动路线保留 Bash/cmd 输入约定。 |
| 两种抓包 Cookie | 内联 `-b` 进入 Cookie Manager。解析 `-H 'Cookie: …'` 时单独摘出 Cookie；默认未勾选将该头加入管理器，普通 Header Manager 也没有这一行。勾选才将这一形式加入管理器。[头处理](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/protocol/http/src/main/java/org/apache/jmeter/protocol/http/curl/BasicCurlParser.java#L196-L215) · [导入选项](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/protocol/http/src/main/java/org/apache/jmeter/protocol/http/gui/action/ParseCurlCommandAction.java#L169-L176) · [写入管理器](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/protocol/http/src/main/java/org/apache/jmeter/protocol/http/gui/action/ParseCurlCommandAction.java#L349-L399) | 对已约定的独立接口，显式以当前 CSV 行提供完整 Cookie。清理该组或该请求作用域内的抓包固定值，只对原会话适用的目标绑定一个 Cookie 头。已有共用计划修改前先核对作用域。依赖服务器轮换会话且后续请求必须使用新 Cookie 时，须确认这种依赖后再决定保留或改用 Cookie Manager。[HTTP Cookie Manager](https://jmeter.apache.org/usermanual/component_reference.html#HTTP_Cookie_Manager) |
| 查询串 | HTTP Cookie 请求头和 URL 查询串是两个独立位置。以前用 curl 对照过，同名 Cookie 不随 URL 查询项的移除而消失。[Cookie 请求头](https://datatracker.ietf.org/doc/html/rfc6265#section-5.4) · [本地对照](evidence/2026-11-22/curl-query-and-cookie.json) | 仅省略目标 URL 名为 `ctoken` 的查询项。保留其他项的顺序、重复值和已有编码；POST 的 URL 查询仍留在 URL，正文沿用原格式。是否补回对应账号的查询值取决于实际失败证据或接口约定。 |
| 单列账号 | 指定变量名时，可以勾选跳过表头；变量名留空时，首行会被解释为列名。分隔符支持输入 `\t` 表示制表符。共享模式按迭代领取记录，线程先后由调度决定。相对文件名相对活动 JMX。[CSV 组件](https://jmeter.apache.org/usermanual/component_reference.html#CSV_Data_Set_Config) · [5.6.3 取行实现](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/components/src/main/java/org/apache/jmeter/config/CSVDataSet.java#L150-L208) | Writer 既有账号输入要求 UTF-8 单列、首行为 `cookie`。为便于照着 GUI 编写，建议显式填变量名 `cookie` 并勾选忽略首行。制表符分隔，每一数据行是完整 Cookie 值，保留内部的分号，行内不含制表符。所有线程共享，EOF 不回卷，到 EOF 停线程。CLI 先导、全量分轮选取账号，报告按来源行绑定，不能从线程号猜测行号。 |
| 公共地址 | 默认路径只在请求缺少完整路径时提供回退，不会自动拼前缀。采样器 Path 以绝对 HTTP(S) URL 开头时，会直接使用该 URL。[HTTP 请求默认值](https://jmeter.apache.org/usermanual/component_reference.html#HTTP_Request_Defaults) · [绝对 URL 优先的源码](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/protocol/http/src/main/java/org/apache/jmeter/protocol/http/sampler/HTTPSamplerBase.java#L1015-L1056) | 公共协议、服务器名称或 IP 以及一致的端口放在组首，默认路径和参数表留空。各请求清空已继承的同值字段，保留从 / 开始的完整资源路径、方法、业务参数、请求头及正文。不同主机、协议或端口保留覆盖，避免同一查询项在 Path 和参数表重复。 |
| 默认运行量与首跳 | 5.6.3 原生导入器新建整份计划时默认 10 线程、迭代 -1、调度 3600 秒，生成采样器时开启跟随重定向。[新建计划源码](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/protocol/http/src/main/java/org/apache/jmeter/protocol/http/gui/action/ParseCurlCommandAction.java#L208-L225) · [采样器源码](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/protocol/http/src/main/java/org/apache/jmeter/protocol/http/gui/action/ParseCurlCommandAction.java#L295-L321) | GUI 默认 1 线程、循环 1 次、关闭持续时间调度；原 cURL 没有显式跟随时关闭跟随重定向。CLI 保留已确定的两轮及逐接口等待语义。 |

**定向验证。** 两名子代理分别核对导入器和公共默认值、CSV 的边界。主代理使用本机 5.6.3 JAR 在内存调用原生导入器的解析、采样器创建和 Cookie 管理器配置方法，使用保留域名 `example.invalid` 和虚构 Cookie，仅创建对象，未发 HTTP 请求。随后用两个临时 UTF-8 单列文件直接调用原生 CSVDataSet 的迭代取行。本段属于组件级验证。

| 虚构输入 | 导入 Cookie 头到管理器选项 | 普通请求头里的 Cookie 行数 | 管理器的 Cookie 条数 | 采样器跟随重定向 |
| --- | --- | --- | --- | --- |
| 内联 -b | 关 / 开 | 0 / 0 | 1 / 1 | 开 / 开 |
| -H Cookie | 关 / 开 | 0 / 0 | 0 / 1 | 开 / 开 |

带表头的样例显式填入变量名 `cookie`。关闭“忽略首行”时第一次得到文字 `cookie`；打开时第一次得到完整的第一个虚构账号，含分号的多个键值对保留在同一个变量里。该对照覆盖表头和取值。改版验收仍须用回环接收端核对实际到达的账号和请求，并从同一份候选 JMX 验证 GUI 默认值与 CLI 两轮行为。

**覆盖结论。** 查阅项目现有账号格式、Apache 官方组件手册和固定版本源码，定向补证解决两种导入方式及 CSV 表头的事实缺口。五步中可直接落地的设置均有依据。业务接口是否需要查询令牌或轮换 Cookie 仍需逐接口证据。原生导入器是否须成为自动化的指定中间步骤，是用户偏好，见 [格式访谈](../interviews/jmeter-writer-jmx-format.md)。

## 从实际跑通的导入稿到最终脚本与原生 HTML 报告

**研究范围。** 本轮用户补充了选择原生导入的理由，也修改了输入和交付约定。Codex 与子代理核对 5.6.3 的导入入口、导入后首次执行、用于判定“通过”的证据、HTML 的统计范围和请求次数。查阅 Apache 的 Curl、Getting Started、Generating Dashboard 手册与固定版本源码，检索词包括 `Import from cURL`、`reportoutputfolder`、`sample_filter` 和 `series_filter`。对照已发布 Writer 的输入校验、两轮要求和可选 HTML 实现。以下本机试验均使用合成数据。

### 官方导入与第一次试跑

- JMeter 5.6.3 在 GUI 的“工具 → 从 cURL 导入”接收命令文本并创建 HTTP 请求；命令行选项表没有从 cURL 生成 JMX 的转换开关。`-n -t` 用于执行已经存在的计划。调用相同的解析器后自行拼装请求，只能据实称为复用了官方解析器。承诺原生导入时，应由 Writer 驱动原生导入流程、取得实际组件，然后执行导入稿，用户仍只需要粘贴 cURL。原生 GUI 代码会以 INFO 记录解析的命令，因此含会话的导入过程需要处理日志，成品只引用本地凭据。[导入入口](https://jmeter.apache.org/usermanual/curl.html) · [5.6.3 CLI 参数表](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/core/src/main/java/org/apache/jmeter/JMeter.java#L290-L322) · [5.6.3 导入流程及日志](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/protocol/http/src/main/java/org/apache/jmeter/protocol/http/gui/action/ParseCurlCommandAction.java#L610-L674)
- 验证原业务请求时先校正执行条件。固定 1 线程、循环 1 次并关闭定时，核对导入后的 Cookie、转义及跳转与抓包一致。原样基准保留 URL 中原有的 `ctoken` 及与之匹配的会话。若接口本身明确匿名，可用无 Cookie 输入。不得依据相同 URL 或一个 200 推断原样请求已经跑通。[导入后默认线程组](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/protocol/http/src/main/java/org/apache/jmeter/protocol/http/gui/action/ParseCurlCommandAction.java#L208-L225) · [Cookie 选项](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/protocol/http/src/main/java/org/apache/jmeter/protocol/http/gui/action/ParseCurlCommandAction.java#L373-L386)

**定向补证。** 上次对照验证了内存里的 Cookie 条数，这次验证本机接收端所见的 HTTP 请求。测试在 127.0.0.1 的临时查询服务上执行，每次只发一条请求。原始 curl.exe 和两份 JMX 使用相同 URL 和虚构请求头。JMX 的采样器和 Cookie 管理器分别由 5.6.3 原生导入器的方法创建，使用相同的一线程一次循环计划，随后由真实 JMeter CLI 执行。两个 JMX 之间只改变“将 Cookie 请求头导入 Cookie 管理器”选项。实验直接调用组件，没有操作 GUI。首次沙箱内 CLI 启动遇到 Windows Java Preferences 访问限制，表中为允许访问后读回的 JTL 与接收记录。

| 发送方式 | 接收端看到预期 Cookie | HTTP | 响应顶层 success |
| --- | --- | ---: | --- |
| 原始 curl.exe | 是 | 200 | true |
| 原生导入组件，选项默认关闭 | 否 | 401 | false |
| 同一导入，开启该选项 | 是 | 200 | true |

**设计判断。** 当目标是从上一个已知可用的版本定位改变请求的步骤，推荐以官方导入后的实跑作基准。若基准失败，可对受影响目标比较抓包与导入后的方法、URL、头、正文和响应，按需用同环境、同账号的原 cURL 作一次独立对照。若已通过的版本在只改一项后失败，将该项作为首要排查对象；复测旧版也失败时转查会话及服务状态。移除 Cookie 管理器、改用 CSV 和增加变量头应作为一次完整替换，避免用尚未接上凭据的中间态下结论。全量验证始终绑定最后交付的 JMX。诊断、原样基准和最终验证分别计数。

### 报告与验收

- `-n -t <JMX> -l <JTL> -e -o <目录>` 运行已有脚本，保存 CSV 格式的 JTL 并生成原生 HTML Dashboard。给每次执行新结果路径和新或空报告目录，交付整个目录，入口为 `index.html`。`-g <JTL> -o <新目录>` 能从既有结果重建报告，无需重发请求。用户示例中的“80”和“2h”在文件路径中，并非设置线程或时长的命令行参数。[Apache CLI 参数](https://jmeter.apache.org/usermanual/get-started.html#non_gui) · [Apache 报告生成](https://jmeter.apache.org/usermanual/generating-dashboard.html#report)
- 当前已发布版本要求账号文件，临时可选 HTML 将中文摘要包入 `<pre>`。新方案允许明确匿名的接口仅用 cURL，且把 JMeter 原生 Dashboard 改为标准交付。此为新需求，并非现版已有功能。受 Cookie 保护的接口可复用用户已提供的抓包会话，其他账号各提供完整 Cookie。缺少有关鉴权的事实时先澄清，不能将无 Cookie 输入自动归入匿名。[当前 Writer 入口](../../skills/jmeter-tps-writer/scripts/writer.py) · [当前技能说明](../../skills/jmeter-tps-writer/SKILL.md)
- 现版 CLI 适配器显式关闭 `response_message` 和 `assertion_results_failure_message`。Apache 将这两列列入原生 Dashboard 的 Save Service 配置。改版时应保留报告所需 CSV 字段并控制其中的诊断文案，实际打开 HTML 核对统计。示例命令的 `-n -t -l -e -o` 也没有设置账号数，GUI 默认 1 个线程时 CLI 必须按实有账号数显式传值。现有线程组已用 `threads` 属性接收该值。[现有启动参数](../../skills/jmeter-tps-writer/scripts/engine.py) · [官方 Dashboard 字段](https://jmeter.apache.org/usermanual/generating-dashboard.html#configuration_requirements)
- 子代理另用本机 5.6.3 的合成 JSR223 计划验证 `-e` 及 `-g`。故意让一条样本模拟 HTTP 200、业务断言失败。进程退出码为 0，JTL 的 `success=false`，HTML 同样统计了失败。一次运行记录有两个业务样本与一个辅助样本。直接生成或用 `-g` 重建均为 3 条、失败 1 条。计算前按业务标签筛选后为 2 条、失败 1 条。仅设置导出器的 `series_filter` 时总体仍为 3 条。三次重建后原 JTL 哈希和计划执行次数均未变。[Apache 统计与筛选](https://jmeter.apache.org/usermanual/generating-dashboard.html#configuration) · [5.6.3 统计实现](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/core/src/main/java/org/apache/jmeter/report/dashboard/ReportGenerator.java) · 本机合成实验原始记录仅在本地保存。
- 建议正式交付本轮实际通过的原生 JMX 和最终验证的 HTML 报告。JTL 即使不单独给用户，也必须用于验收。逐项核对必需业务样本、账号覆盖、业务断言和会话失效提示，报告可打开且统计能与业务样本对上。若报告失败，优先从已有 JTL 重建。匿名请求只判接口业务结果，正式持续压测仍交给 Runner。

**覆盖与限制。** 原生导入对同一个请求所得的 401/200 和 CLI 生成失败样本报告两处事实均得到本机验证。实际业务接口是否允许不带 Cookie、响应遵循什么业务断言及需要实跑哪些修改步骤，仍以用户的接口约定和 [访谈答复](../interviews/jmeter-writer-jmx-format.md) 为准。

## 免登录的含义与桌面根目录

- 访谈中的“免登录接口”按业务操作定义。访客无需提供账号凭据即可获得预期数据。浏览器可以根据域、路径等条件附带已存的 Cookie，因此带 Cookie 的成功样本本身不能判明该接口是否要求登录。浏览器当次是否发送 Cookie 和该业务是否要求身份是两个分别核对的事实。[RFC 6265 §5.4](https://datatracker.ietf.org/doc/html/rfc6265#section-5.4)
- Windows 将当前用户桌面定义为已知文件夹，可向系统查询其实际路径。本机默认输出根为当前用户实际桌面下的 `jmeter` 目录。用户提供自定义目录时按该目录解析三类产物。报告和采样的运行隔离沿用既有约定。[Microsoft 桌面已知文件夹](https://learn.microsoft.com/en-us/windows/win32/shell/knownfolderid#folderid_desktop) · [Microsoft 已知文件夹路径查询](https://learn.microsoft.com/en-us/windows/win32/api/shlobj_core/nf-shlobj_core-shgetknownfolderpath)
