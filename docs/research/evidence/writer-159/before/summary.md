# 单账号试跑

已执行，预期 1 条，实际 1 条。

账号 1 · T01 · 预期 1，实际 1（完整）

账号 1 · T01 · HTTP 200 · 56 ms · 失败 · success=absent，登录提示=false

账号 1 · T01 · HTTP 200 · 响应类型 json-object · success=absent · 登录提示=false

排查依据：本轮 plan.jmx、分轮 JTL 与本地引擎日志；请求含义请对照原始 cURL。

T01 顶层 code 为数值 0，缺少默认要求的布尔 success=true。该接口是否约定数值 0 表示成功？确认后仅对此目标使用 --confirmed-code-zero T01 另轮复验。

全账号验证未执行。
