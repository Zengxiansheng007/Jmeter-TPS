# 原样试跑

已执行，预期 1 条，实际 1 条。

账号 1 · T01 · 预期 1，实际 1（完整）

T01 · 对照抓包=matched，原样实发方法=GET，URL 含 ctoken=true，请求含 Cookie=true。

# 单账号试跑

已执行，预期 1 条，实际 1 条。

账号 1 · Token [T01] · 预期 1，实际 1（完整）

账号 1 · Token [T01] · HTTP 200 · 65 ms · 失败 · success=absent，登录提示=false

账号 1 · Token [T01] · HTTP 200 · 响应类型 json-object · success=absent · 登录提示=false

请求观测：方法 GET，URL 含 ctoken=false，请求含 Cookie=true；响应字段 message。

排查依据：本轮 plan.jmx、分轮 JTL 与本地引擎日志；请求含义请对照原始 cURL。

T01 明确要求查询令牌。请在本地用 --ctokens 提供对应账号的值，配合 --ctoken-target T01 另轮复验。

全账号验证未执行。
