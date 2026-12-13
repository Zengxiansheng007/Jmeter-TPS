# 单账号试跑

已执行，预期 2 条，实际 2 条。

账号 1 · T01 · 预期 1，实际 1（完整）

账号 1 · T02 · 预期 1，实际 1（完整）

账号 1 · T01 · HTTP 200 · 33 ms · 通过 · success=true，登录提示=false

账号 1 · T02 · HTTP 200 · 122 ms · 通过 · success=true，登录提示=false

跟随跳转（子请求） · 302

# 全账号验证

已执行，预期 6 条，实际 6 条。

账号 1 · T01 · 预期 1，实际 1（完整）

账号 1 · T02 · 预期 1，实际 1（完整）

账号 2 · T01 · 预期 1，实际 1（完整）

账号 2 · T02 · 预期 1，实际 1（完整）

账号 3 · T01 · 预期 1，实际 1（完整）

账号 3 · T02 · 预期 1，实际 1（完整）

账号 1 · T01 · HTTP 200 · 37 ms · 通过 · success=true，登录提示=false

账号 2 · T01 · HTTP 200 · 37 ms · 通过 · success=true，登录提示=false

账号 3 · T01 · HTTP 200 · 632 ms · 通过 · success=true，登录提示=false

账号 3 · T02 · HTTP 200 · 182 ms · 通过 · success=true，登录提示=false

跟随跳转（子请求） · 302

账号 2 · T02 · HTTP 200 · 189 ms · 通过 · success=true，登录提示=false

跟随跳转（子请求） · 302

账号 1 · T02 · HTTP 200 · 194 ms · 通过 · success=true，登录提示=false

跟随跳转（子请求） · 302

全账号验证通过，本轮所有账号登录态可用。计划 SHA-256：3da6d96f0cad3808e7e9bfd503ff62e5334b6c6bf514b0790737fc04b886b509
