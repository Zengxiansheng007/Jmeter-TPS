# 单账号试跑

已执行，预期 2 条，实际 2 条。

账号 1 · T01 · 预期 1，实际 1（完整）

账号 1 · T02 · 预期 1，实际 1（完整）

账号 1 · T01 · HTTP 200 · 40 ms · 通过 · success=true，登录提示=false

账号 1 · T02 · HTTP 200 · 178 ms · 通过 · success=true，登录提示=false

跟随跳转（子请求） · 302

# 全账号验证

已执行，预期 6 条，实际 6 条。

账号 1 · T01 · 预期 1，实际 1（完整）

账号 1 · T02 · 预期 1，实际 1（完整）

账号 2 · T01 · 预期 1，实际 1（完整）

账号 2 · T02 · 预期 1，实际 1（完整）

账号 3 · T01 · 预期 1，实际 1（完整）

账号 3 · T02 · 预期 1，实际 1（完整）

账号 1 · T01 · HTTP 200 · 35 ms · 通过 · success=true，登录提示=false

账号 2 · T01 · HTTP 200 · 35 ms · 失败 · success=false，登录提示=false

账号 3 · T01 · HTTP Non HTTP response code: java.net.SocketTimeoutException · 15034 ms · 失败 · success=absent，登录提示=false

客户端超时，本次计一次，服务端结果未知。

账号 1 · T02 · HTTP 200 · 93 ms · 通过 · success=true，登录提示=false

跟随跳转（子请求） · 302

账号 2 · T02 · HTTP 200 · 93 ms · 通过 · success=true，登录提示=false

跟随跳转（子请求） · 302

账号 3 · T02 · HTTP 200 · 94 ms · 通过 · success=true，登录提示=false

跟随跳转（子请求） · 302

账号 2 · T01 · HTTP 200 · 响应类型 json-object · success=false · 登录提示=false

账号 3 · T01 · HTTP 传输异常，服务端结果未知 · 响应类型 other · success=absent · 登录提示=false

排查依据：本轮 plan.jmx、分轮 JTL 与本地引擎日志；请求含义请对照原始 cURL。
