# 浏览器 cURL 与 JMeter 逐账号试运行调研

**2026-11-21 · 适用范围为浏览器复制的 HTTP(S) 请求和单机 JMeter。** Codex 的三名研究子代理分别核查了请求转换、账号分配和试运行结果。本文以 Apache 下载页所列的 JMeter 5.6.3（Java 8+）为证据基线。示例均为需求验收设想。[Apache JMeter 下载页](https://jmeter.apache.org/download_jmeter.cgi)

## 浏览器复制的请求能还原到什么程度

1. Chrome 的 Network 面板可以复制选中请求的 cURL。Edge 在单条请求的菜单里区分 Bash 和 Windows cmd，也另有复制全部请求的入口。Chromium 针对两种 shell 分别转义，Cookie 可以写成 `-b`，正文可以写成 `--data-raw`。[Chrome DevTools](https://developer.chrome.com/docs/devtools/network/reference#copy) · [Edge DevTools](https://learn.microsoft.com/en-us/microsoft-edge/devtools/network/reference#copy-network-requests-to-the-clipboard) · [Chromium DevTools 复制代码](https://chromium.googlesource.com/devtools/devtools-frontend/+/553969206ce9e85d4f11dbe4756ddcfd1366e731/front_end/panels/network/NetworkLogView.ts)
2. Apache 文档给出的 cURL 导入入口在图形界面的 Tools 菜单，支持的参数有明确清单。官方 CLI 从已有 `.jmx` 启动。5.6.3 的导入器在生成 HTTP 采样器时启用跟随重定向，curl 通常需显式给出 `--location` 才会跟随。只复制一条查询请求时，跟随 302 可能把登录页的 200 带入结果。[JMeter cURL 导入](https://jmeter.apache.org/usermanual/curl.html) · [5.6.3 导入器源码](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/protocol/http/src/main/java/org/apache/jmeter/protocol/http/gui/action/ParseCurlCommandAction.java#L295-L321) · [curl 的重定向选项](https://curl.se/docs/manpage.html#-L) · [JMeter CLI](https://jmeter.apache.org/usermanual/get-started.html#non_gui)
3. `--data-raw` 会将开头的 `@` 作为正文字符。`--data-binary @文件` 表示读取文件字节。开源项目 curlconverter v4.12.0 的库支持 Bash 文本和已经拆分的参数，并能为转换返回警告。项目列出的输出格式中没有 JMX。可借鉴其区分来源语法和返回具体警告的做法，JMX 生成与 cmd 输入仍需分别验证。[curl 正文参数](https://curl.se/docs/manpage.html#--data-raw) · [curl 二进制数据](https://curl.se/docs/manpage.html#--data-binary) · [curlconverter v4.12.0](https://github.com/curlconverter/curlconverter/blob/v4.12.0/README.md#usage-as-a-library)

**设计建议。** 以测试端实际收到的方法、路径、重复查询参数、业务头和正文验收。把粘贴内容当作输入数据。遇到文件依赖、动态签名或会改变目标请求次数的选项，指出具体差异再决定如何处理。用一次返回 302 的测试接口检验默认重定向行为。

## 怎样证明每个账号各执行了一次

1. CSV Data Set Config 在每次测试迭代开始时取一行。同一个 JMeter 进程内，使用同一路径和共享读取位置的多个线程可分取不同行，分配顺序受线程调度影响。带表头时可将 `Variable Names` 留空。关闭 `Recycle on EOF` 并启用 `Stop thread on EOF` 可使线程读完后停止。[CSV Data Set Config](https://jmeter.apache.org/usermanual/component_reference.html#CSV_Data_Set_Config) · [5.6.3 CSVDataSet 源码](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/components/src/main/java/org/apache/jmeter/config/CSVDataSet.java#L150-L225)
2. CSV 某行缺列时，尾部变量可能沿用该线程上一行的值。JMeter 按线程保存服务器设置的 Cookie。手工配置的固定 Cookie 可以跨线程使用，清理每轮收到的 Cookie 也会保留这些固定值。[CSV 字段规则](https://jmeter.apache.org/usermanual/component_reference.html#CSV_Data_Set_Config) · [HTTP Cookie Manager](https://jmeter.apache.org/usermanual/component_reference.html#HTTP_Cookie_Manager)
3. JTL 支持用 `sample_variables` 把账号别名写入每条采样结果。HttpClient4 的请求重试次数可配置，默认是 0。跟随重定向可能产生额外网络请求。客户端超时时，服务端可能已处理请求。[JTL 采样变量](https://jmeter.apache.org/usermanual/listeners.html#sample_variables) · [HttpClient4 属性](https://jmeter.apache.org/usermanual/properties_reference.html#httpclient4) · [HTTP Request](https://jmeter.apache.org/usermanual/component_reference.html#HTTP_Request) · [RFC 9110 §9.2.2](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.2.2)

**设计建议。** 先检查账号别名唯一、行列完整及必填值，再分配账号。校验时比较本轮目标样本的账号集合与预期集合，同时统计每个别名的出现次数。比如 5 个账号、并发上限 2，应在同一轮取完 5 个账号。仅让两个线程各循环一次会漏掉 3 个。JTL 别名证明脚本选择了哪个账号，测试接口回显的用户字段或服务端记录可用于证明实际认证身份。

## 怎样判断试运行结果

1. JMeter 的命令行模式用 `-n` 执行，`-t` 指定计划，`-l` 保存 JTL，`-j` 指定引擎日志。5.6.3 默认将 200 至 399 视为成功的 HTTP 响应码，断言可以进一步核验期望状态或 JSON 字段，失败会将对应采样标记为失败。进程退出状态与逐条采样结果需要分别检查。[CLI 运行方式](https://jmeter.apache.org/usermanual/get-started.html#non_gui) · [HTTP 成功码源码](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/core/src/main/java/org/apache/jmeter/report/utils/MetricUtils.java#L50-L56) · [JSON Assertion](https://jmeter.apache.org/usermanual/component_reference.html#JSON_Assertion) · [5.6.3 断言处理源码](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/core/src/main/java/org/apache/jmeter/threads/JMeterThread.java#L884-L911)
2. 采样文件可保存标签、响应码、耗时和成功标志，也可增加账号别名。5.6.3 默认配置还会保存 URL 和断言失败文本。如果凭据在查询串中，或失败信息引用实际响应，这两个字段也可能带出敏感值。[JTL 字段](https://jmeter.apache.org/usermanual/listeners.html#sample_variables) · [5.6.3 输出配置](https://github.com/apache/jmeter/blob/rel/v5.6.3/bin/jmeter.properties#L449-L506)
3. 开源项目 Abstracta JMeter Java DSL 展示了对运行后的错误数做断言，以及使用 `saveAsJmx` 导出可在 JMeter 中打开的测试计划。其指南也说明部分 Java lambda 导出后的依赖。可借鉴独立校验运行结果和交付原生 JMX 的方式，是否引入 Java 构建工具留给实施阶段。[项目仓库](https://github.com/abstracta/jmeter-java-dsl) · [错误数断言示例](https://abstracta.github.io/jmeter-java-dsl/guide/#dsl-code-generation-from-jmx-file) · [JMX 导出](https://abstracta.github.io/jmeter-java-dsl/guide/#save-as-jmx)

**设计建议。** 分别报告运行状态、账号覆盖、HTTP 结果和有依据的业务断言。结果材料只保留核对用的字段，并用脱敏的原因解释异常。小样本试运行的耗时可以帮助定位个别异常，持续负载及性能阈值需另行定义。

## 一份脚本覆盖多个接口时怎样验收

本轮由三名 Codex 子代理分别查阅浏览器与 JMeter 手册、账号与采样规则、开源项目示例。以下事实和假设场景用于访谈 Q001 及其后续分支，示例中的数字都是预期值。

- **复制范围与步骤依赖。** Chrome 可以复制一个请求、全部请求或筛选后的请求，复制响应正文另有入口。批量复制得到的是一串 cURL。要把它们编成有依赖的业务流程，还需知道后一步使用前一步响应里的哪个值。JMeter 的 JSON Extractor 能从指定采样器的 JSON 响应中取值并存入变量。Abstracta 的开源示例演示了从创建响应提取 `id`，再用于后续请求的路径。假设两个账号分别创建了不同的订单，可核对各自查询的订单号是否来自该账号本轮的创建响应。[Chrome 的复制选项](https://developer.chrome.com/docs/devtools/network/reference#copy) · [Apache JMeter JSON Extractor](https://jmeter.apache.org/usermanual/component_reference.html#JSON_Extractor) · [Abstracta 的请求关联示例](https://abstracta.github.io/jmeter-java-dsl/guide/#json-extraction)
- **逐账号覆盖。** CSV 直接放在线程组下时，同一次迭代中的多个请求可使用同一行账号数据。JTL 支持逐样本保存账号别名。若将事务控制器设为生成父样本，CSV 结果会省略其中单个 HTTP 步骤。建议保留可逐条核对的目标请求记录，按“账号别名、目标接口”两个字段计数。假设甲乙丙各登录一次再查询一次，乙查询失败时，三人均有查询记录，两人查询成功。如果乙登录失败后跳过查询，只有两人有查询记录，乙的登录失败可以解释缺项。[CSV 取行规则](https://jmeter.apache.org/usermanual/component_reference.html#CSV_Data_Set_Config) · [JTL 自定义字段](https://jmeter.apache.org/usermanual/listeners.html#sample_variables) · [事务控制器结果格式](https://jmeter.apache.org/usermanual/component_reference.html#Transaction_Controller)
- **零条目标记录。** JMeter Maven Plugin 示例分别执行测试和检查结果。该项目记录过 3.4.0 在 CSV 仅含表头、成功和失败数均为零时仍报告构建成功的案例。3.5.0 增加了使空结果触发失败的选项。由此建议，若本轮预期执行目标请求，报告应点明缺少哪些目标记录。只有登录样本也属于这一情况。复核可重读同一份 JTL，避免为核对数字重复发送目标请求。[开源项目使用示例](https://github.com/jmeter-maven-plugin/jmeter-maven-plugin#basic-usage) · [原始问题及运行输出](https://github.com/jmeter-maven-plugin/jmeter-maven-plugin/issues/413) · [3.5.0 发布记录](https://github.com/jmeter-maven-plugin/jmeter-maven-plugin/blob/main/CHANGELOG.md#version-350-release-notes-9-october-2021)

## 2026-11-22　Jmeter-TPS-Writer 的编写与试运行

用户已选一份 JMX 包含多个独立目标，试跑使用现成会话凭据，正式压测交给 `jmeter-tps-runner`。本轮三名 Codex 子代理分别核查线程和取行、Cookie 与查询参数、响应断言与修复。下列“建议”用于确认需求。两次本机覆盖试验和一组失败对照使用 JMeter 5.6.3、Java 21、仅监听 `127.0.0.1` 的模拟服务和虚构身份。

### 浏览器请求如何转成可核对的脚本

Edge 的 Network 面板区分 Bash 和 Windows cmd 的复制格式，既能复制单条，也能复制一组。JMeter 的图形导入器支持一次输入多条 cURL，为请求创建 HTTP 采样器。它有明确的选项支持范围。开源项目 curlconverter 的解析和警告可以作为 Bash 输入的参考。[Edge 复制选项](https://learn.microsoft.com/en-us/microsoft-edge/devtools/network/reference#copy-network-requests-to-the-clipboard) · [Apache JMeter cURL 手册 §§24.1–24.2](https://jmeter.apache.org/usermanual/curl.html) · [curlconverter 项目](https://github.com/curlconverter/curlconverter)

**编写建议。** 先按来源格式把命令作为文本解析，区分引号、续行与正文中的字面字符。为每条输入保留编号，将方法、主机、路径、查询参数原有顺序与重复项、必要请求头和正文映射到原生 HTTP 采样器。编码或语义不确定时列出对应输入和选项。转换验收可用同一请求的两种复制格式核对测试端实收的方法、参数、业务头和正文字节。本轮本机试验覆盖线程和断言，未测试完整的 cURL 转换器。

### “一个 cURL 一个线程”有三种不同的执行结果

以下以两个目标、三个账号为例，限单机、一次常规试跑。JMeter 的线程模拟用户，HTTP 采样器描述请求；线程组规定线程数和循环次数。JMeter 5.6.3 启用“连续运行线程组”后，会等待前一组的线程结束再启动下一组。[测试计划的线程和采样器](https://jmeter.apache.org/usermanual/test_plan.html#thread_group) · [5.6.3 引擎的组间等待](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/core/src/main/java/org/apache/jmeter/engine/StandardJMeterEngine.java#L454-L469)

| 布局 | 三个账号如何跑两个目标 | 对并发的含义 |
| --- | --- | --- |
| 每条 cURL 一个线程组，每组一个采样器，三个线程，各循环一次。组间依次运行 | 先由三个账号各执行订单一次，再由三个账号各执行余额一次 | 单个目标最多三个账号并行。若两组同时启动，整份计划的线程上限会增至六个。 |
| 一个线程组，三个线程，组内两个采样器，循环一次 | 每个账号沿同一线程依次执行订单和余额 | 最多三个账号同时执行，某账号可以先于其他账号进入余额步骤。需要在两个目标间沿用更新后的会话时，这个布局便于保留线程 Cookie。 |
| 每条 cURL 字面上只配一个线程 | 一个线程需要轮流处理三个账号才能覆盖该目标 | 单个目标的账号串行。若一线程只取一行、只循环一次，会漏掉其余两个账号。 |

**账号分配。** 在第一种布局中，建议每组共用同一份本机账号文件，把共享模式设为“当前线程组”，关闭 EOF 回收，到 EOF 停线程。这样每组都有自己的读取位置，每个账号在组内领取一次。默认“所有线程”共用一个位置，第一组可能把全部账号读完。账号行分配给线程的先后次序随调度变化，核对使用账号别名与目标标识。[CSV Data Set Config](https://jmeter.apache.org/usermanual/component_reference.html#CSV_Data_Set_Config)

**本机结果。** 两个组依次运行，每组 3 个账号线程、1 秒启动周期、循环 1 次。模拟服务分别从 Cookie 识别出 A、B、C，并与请求中独立的实验别名对照。JTL 和服务端均得到 6 个不同组合，各一次。快速返回时，每条样本记录的活动线程数均为 1。第二次仅让模拟服务每次响应多等 1 秒，保留同样的线程设置；实测两个接口各自的在途请求峰值均为 3，仍是 6 个组合。配置线程数、覆盖账号数和实际在途并发都可以分别验收。[第一轮 JTL](evidence/2026-11-22/account-coverage.jtl) · [Cookie 身份与别名核对](evidence/2026-11-22/account-identity-check.json) · [服务端并发实测](evidence/2026-11-22/account-concurrency.json)

### Cookie 能通信时，怎样决定 `ctoken` 的处理方式

服务端可以依据 Cookie 中的会话标识找到登录状态。URI 规范定义查询串的语法，业务参数名 `ctoken` 的含义由应用约定。某些框架在会话之外另校验请求令牌，例如 Django 的 CSRF 保护使用 Cookie 与请求字段配合，字段形式和适用方法有自己的规则。没有资料表明用户的接口采用 Django 或相同做法。[RFC 6265 §8.4](https://www.rfc-editor.org/rfc/rfc6265.html#section-8.4) · [RFC 3986 §3.4](https://www.rfc-editor.org/rfc/rfc3986.html#section-3.4) · [Django 官方机制示例](https://docs.djangoproject.com/en/5.2/ref/csrf/#how-it-works)

如果上次只换了请求头中的 Cookie，URL 始终保留 `?ctoken=…`，每个请求实际上都发送了抓包里原有的查询参数。如果实际 URL 已去掉该字段，返回体符合成功约定且身份也对应预期账号，可确认那个方法、接口和会话下的结果。并发数本身不能决定 `ctoken` 是否必填。请求头中的 Cookie 只有名值，看不到签发时的 Domain、Path、Secure 等属性。JMeter 收到的服务器 Cookie 在线程内保留，手工硬编码在 Cookie Manager 中的同一值会被多线程共用。[RFC 6265 §§4.2.2、5.4](https://www.rfc-editor.org/rfc/rfc6265.html#section-4.2.2) · [HTTP Cookie Manager](https://jmeter.apache.org/usermanual/component_reference.html#HTTP_Cookie_Manager)

**数据与证据建议。** 复用既有会话时，本地账号数据可从 `account_alias,cookie` 两列开始，各 cURL 自己的公共参数留在自己的请求里。把账号 Cookie 限定在确认适用的目标主机及路径，凭据经本机注入，JMX、命令、JTL 和可分享摘要均需脱敏。契约明确可省时才省略 `ctoken`；明确为共享值、按会话签发或逐请求更新时，分别沿用对应配置。归属不清时向用户索取脱敏参数约定、处理代码或已有的服务端核验信息。若不同接口间必须继承服务端更新的 Cookie，需明确会话承接方式。模拟服务没有实现用户的 `ctoken` 逻辑，本轮没有验证该业务接口的契约。

### 怎样防止把假成功交给 Runner

JMeter 5.6.3 的 JMESPath 断言在比较期望值时会尝试文本相等。只取 `success` 再比较文本 `true` 可能同时接受布尔和字符串。建议在 JMESPath 表达式中先做类型敏感的比较 ``success == `true` ``，再要求表达式的值为真，并单独断言状态码匹配 `2[0-9][0-9]`。每份响应都检查业务结果。已知接口例外由该接口的契约指定。缺字段或格式不符时，报告字段是否存在、实际类型及必要的脱敏业务信息。[5.6.3 JMESPathAssertion 源码](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/components/src/main/java/org/apache/jmeter/assertions/jmespath/JMESPathAssertion.java#L163-L189) · [JMESPath 类型相等规则](https://jmespath.org/specification.html#equality-operators)

| 本机响应 | 严格断言的实测结果 |
| --- | --- |
| HTTP 200，`{"success":true}` | 通过 |
| HTTP 200，`{"success":false}` 或 `{"success":"true"}` | 均失败 |
| HTTP 200，`{"ok":true}` 或模拟 HTML 登录页 | 均失败 |
| HTTP 302，正文仍是 `{"success":true}` | 状态码检查失败 |

六个对照样本中有五个按预期失败，JMeter 进程仍以 0 退出。JTL 能逐条核对响应码和采样成功状态；引擎日志适合定位计划装载、函数及线程错误。JTL 默认错误消息可能引用正文片段，交付前需要脱敏。本机 JTL 中仅含虚构数据。[实际断言结果](evidence/2026-11-22/assertion-controls.jtl) · [Listeners §12.4](https://jmeter.apache.org/usermanual/listeners.html#csvlogformat) · [JMeter 错误报告](https://jmeter.apache.org/usermanual/build-test-plan.html#errors)

**修复与提问建议。** 对比输入 cURL 与实际生成的请求，用 JTL 定位账号和接口，用引擎日志或脱敏响应字段验证原因。每次修改应对应一个可检验的原因。能确认的映射或装载错误自行修正。缺会话规则、业务成功条件或重发依据时立即在对话中合并询问；同一症状复现且没有新证据时，结束猜测性修改。提问带上预期、观察到的事实、已排查的项和一个能决定下一步的问题。对于已发送且业务结果未知的非幂等请求，另行确认复验范围。全部预期组合覆盖且同版脚本的断言通过，方可标记可交付。另一台电脑当时的故障原因尚无证据。此处借鉴本机 `grill-me` 转调 `grilling` 的做法，以及基于假设的故障诊断。[Google SRE 故障诊断](https://sre.google/sre-book/effective-troubleshooting/) · [RFC 9110 §9.2.2](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.2.2)

当前已采纳的事项和待确认的设计选择见[访谈记录](../interviews/jmeter-curl-skill.md)。

## 第 3 轮答复后的核查 · 单线程组与浏览器请求样例

用户给出的三条内网请求用于确定支持类型。本节只记录它们共有的结构和用户要求的执行方式。公开检索使用 Apache、curl、RFC 与 CommonMark 文档。回环实验使用独立生成的地址、字段、正文和账号。

### 三条 JSON 查询代表什么输入

示例的三项业务名称分别是查权力目录、查应用、查搭投列表。它们都是独立目标，均有 URL、查询串、请求头、Cookie 和 JSON 分页正文。在这些参数组合中，`--data-raw` 会使 curl 发送 POST，`-H` 指定 JSON 的 Content-Type，`-b` 发送 Cookie 字段。转换时应保留 JSON 中的数字、数字字符串、空字符串和带空格的排序值。对于示例这种直接明文 HTTP 的传输，`--insecure` 没有可跳过的 TLS 证书校验。[curl 正文选项](https://curl.se/docs/manpage.html#--data-raw) · [curl 请求头](https://everything.curl.dev/http/modify/headers.html) · [curl Cookie](https://curl.se/docs/manpage.html#--cookie) · [curl 连接校验](https://curl.se/docs/manpage.html#--insecure)

在粘贴内容中，编号和表格可能标识接口名称。Markdown 的链接显示文字和目标是独立部分，正文中的反斜杠又可能属于 shell 转义、JSON 或原始数据。建议仅在外层排版能唯一还原时做转换，保留输入编号。链接矛盾或字符串边界有歧义时，请用户提供对应条目的原始脱敏 cURL。此建议在 Q024 待用户确认。[CommonMark 链接](https://spec.commonmark.org/0.31.2/#links) · [代码围栏的字面内容](https://spec.commonmark.org/0.31.2/#fenced-code-blocks)

### 同名字段可以出现在两个位置

用户样例中的 URL 查询串与 Cookie 均携带名为 `ctoken` 的字段。把某个账号的整串 Cookie 放入请求时，其中可包含多个名值对。请求中两个位置出现相同字段名，不能据此推定服务端校验哪一处或要求相等。只有业务成功响应、预期身份或服务端资料才能支持对特定请求的判断。登录页、普通业务失败和断言不符各有其他可能原因。[URI 查询部分](https://www.rfc-editor.org/rfc/rfc3986.html#section-3.4) · [RFC 6265 Cookie 请求头](https://www.rfc-editor.org/rfc/rfc6265.html#section-4.2)

本机用 curl 8.23.0 发送两条合成请求，直接把参数列表交给 curl。两个请求均为 POST，接收端逐字节核对了 JSON。第一次把虚构的 `variant` 放进查询串和 Cookie，第二次只保留 Cookie 中的同名项。接收端第二次看不到该查询项，仍收到同名 Cookie。此实验覆盖传输位置和请求正文，未执行用户的内网接口，也未验证富文本 cURL 转换器或服务端认证逻辑。[回环接收结果](evidence/2026-11-22/curl-query-and-cookie.json)

### 单个线程组内如何等全部账号完成上一个接口

用户在 Q017 确认，每个账号占一个线程，全组循环一次。各线程在同一轮沿用各自的账号行。对于第二个及后续目标，将独立同步定时器限定于相应 HTTP 采样器。每个线程在前一接口完成采样和断言后，才会走到后一接口的定时器。单机固定参与者都到齐时，后一个 HTTP 采样器才能开始。线程组选“继续”时，有结果的 HTTP 或业务失败同样可以到达下一等待点。客户端响应超时可结束本次客户端尝试，服务端实际处理结果仍未知。[JMeter 执行顺序](https://jmeter.apache.org/usermanual/test_plan.html#executionorder) · [5.6.3 的取样与断言顺序](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/core/src/main/java/org/apache/jmeter/threads/JMeterThread.java#L558-L616) · [同步定时器](https://jmeter.apache.org/usermanual/component_reference.html#Synchronizing_Timer)

同步定时器的正数超时会使等待结束。5.6.3 的实现在参与者不足或同步中断时可以返回零延迟，线程组计划结束时间也可能缩短等待。因此不能只设置一个正数超时来保证“缺席就终止、后续零请求”。若选择 Q028-A，整轮中止需要独立控制，并用缺席场景专门验收。若无限等待，无人能补上已经退出的账号线程时会一直等待。该行为与上一轮“每接口一个线程组”的对照实验采用不同的布局。[5.6.3 同步定时器实现](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/components/src/main/java/org/apache/jmeter/timers/SyncTimer.java#L172-L199) · [5.6.3 等待时间调整](https://github.com/apache/jmeter/blob/rel/v5.6.3/src/core/src/main/java/org/apache/jmeter/timers/TimerService.java#L95-L106)

**本机对照。** 两份 JMeter 5.6.3 计划都使用一个线程组、三个虚构账号、三个虚构 HTTP GET 目标、一次循环、采样失败后继续。两个目标刻意为不同账号延迟响应。第一份计划在第二和第三个采样器下分别设置一个三人同步定时器。第二份保持其他条件相同并移除同步定时器。请求使用回环地址和临时端口。每次各有 9 条目标记录，独立的模拟 Cookie 身份与账号别名逐条对应，9 个组合均恰好一次。其中一个响应故意返回 HTTP 200 和布尔 `success=false`，两轮都得到 8 条通过、1 条预期失败。这个账号都继续完成了第三个目标。[同步 JTL](evidence/2026-11-22/single-group-sync.jtl) · [无同步对照 JTL](evidence/2026-11-22/single-group-no-sync.jtl)

按 JTL 计算后一接口最早开始时间减去前一接口最后一个样本的结束时间。同步版的两个间隔分别为 +2 ms、+1 ms。无同步版为 −1722 ms、−1717 ms，表示两个阶段均发生重叠。服务端从收到请求到准备好响应的单调时钟记录也给出相同的先后判断。实验验证了全员都能到达等待点时的顺序和业务失败后的继续行为。参与线程意外退出、富文本转换和用户内网服务不在这两次实验的验证范围内。[账号、阶段和事件明细](evidence/2026-11-22/single-group-stages.json)
