# 原样试跑

已执行，预期 2 条，实际 2 条。

账号 guest · T01 · 预期 1，实际 1（完整）

账号 guest · T02 · 预期 1，实际 1（完整）

T01 · 对照抓包=matched，原样实发方法=GET，URL 含 ctoken=false，请求含 Cookie=false。

T02 · 对照抓包=matched，原样实发方法=GET，URL 含 ctoken=false，请求含 Cookie=false。

账号 guest · T02 · HTTP 200 · 响应类型 json-object · success=absent · 登录提示=false

请求观测：方法 GET，URL 含 ctoken=false，请求含 Cookie=false；响应字段 code。

排查依据：本轮 plan.jmx、分轮 JTL 与本地引擎日志；请求含义请对照原始 cURL。

T02 顶层 code 为数值 0，缺少默认要求的布尔 success=true。该接口是否约定数值 0 表示成功？确认后仅对此目标使用 --confirmed-code-zero T02 另轮复验。

已知跳过：整理后单账号试跑和最终验证。