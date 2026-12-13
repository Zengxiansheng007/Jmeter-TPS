# #162 本机接收对照

Windows，JMeter 5.6.3，Java 21。仅使用回环服务和虚构 Cookie。

| Writer 入口测试 | 接收结果 |
| --- | --- |
| verify_157.py | 有歧义和上传项时整批 0 次。补全后原样、单账号和最终轮各 3 次。三轮均保留重复查询顺序、业务头、UTF-8 中文 JSON、编码表单和含 CRLF 的文本。 |
| verify_162.py | 将规格脱敏粘贴文本中的目标地址改为回环地址。两个原标题指向 T01。原样阶段 1 次 POST，保留 a=2、虚构 ctoken、a=1 的顺序及账号 2 的完整 Cookie。原样 JTL 中账号 2、T01、success=true。单账号 1 次，双账号最终轮 2 次，共 4 次。 |

使用 python -X utf8 tests/verify_157.py 和 python -X utf8 tests/verify_162.py 可复验。导入由 JMeter 的 ParseCurlCommandAction 创建真实采样器和管理器，临时目录在该轮结束时清除。GUI 未在本票中操作。
