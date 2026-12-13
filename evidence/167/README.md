# #167 回环验收

2026-11-22 在 Windows JMeter 5.6.3 以 bd7f192 为起点，用规格内的 Windows cmd 脱敏样例替换为回环地址并运行 Writer。接收端记录 4 次 POST。原样和单账号轮均为虚构账号 2，最终轮两个账号各一次。路径、指定业务头与 JSON 正文字节一致。三轮各自产生 JTL。最终 Dashboard 为 2 条、0 错误。

独立检查器发现 JMX 业务标签保留了原始列表序号“1、”，已反馈集成修复。该次回环只证明受控环境的传输、绑定与计数，不作为在线查询验收。

## 候选版与线上验收

edf632e 修正列表标题后通过了同形回环和本机混跑、令牌、故障、GUI 编辑与报告回归。随后在指定查询实发四次。原样和单账号轮均为账号 2，分别 667 ms、511 ms。最终轮两个线程同时启动，账号 1 为 457 ms，账号 2 为 458 ms。四次均 HTTP 200、顶层布尔真，无登录失效提示。最终原生 Dashboard 对应两条目标样本，错误数为零。两标题保留为同一目标，最终 JMX SHA-256 为 16ae3f04e3426c1233b16f944c2693933a17b4e01c203b69ea645bedff348301。

[原样 JTL](online-edf632e/raw.jtl) · [单账号 JTL](online-edf632e/pilot.jtl) · [最终 JTL](online-edf632e/full.jtl) · [Dashboard 统计](online-edf632e/statistics.json)

完整可编辑 JMX 和 Dashboard 保存在本机桌面 jmeter/v03-167-edf632e。使用 tests/check_167.py 对该目录进行只读复核。139 个交付目录文件中，四个实际会话字段原值匹配数为零。临时原始粘贴文本已移除。
