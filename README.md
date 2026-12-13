# Jmeter-TPS

从浏览器复制的 cURL 生成可编辑的 JMeter 测试计划，核对业务结果与测试身份，并保留可复核的运行证据。

## 当前进度

| 内容 | 状态 | 入口 |
| --- | --- | --- |
| JMeter TPS Writer | 现有 v0.3 实现，沿用原样、单账号、最终验证三个阶段 | [技能说明](skills/jmeter-tps-writer/SKILL.md) |
| Writer MVP R1 | 需求已确认，单轮整批验证、接口选择和 QuickPizza 双账号登录尚待实现与验收 | [需求规格](docs/requirements/jmeter-tps-writer-mvp.md) · [决策记录](docs/interviews/jmeter-tps-writer-mvp.md) |
| TPS Runner | 已确定职责，正式持续压测由后续独立技能承担 | [项目术语](GLOSSARY.md) |

## 项目导航

- [需求文档](docs/requirements/)和[访谈记录](docs/interviews/)说明业务范围及各次调整。
- [历史实施规格](docs/specs/)和[研究记录](docs/research/)保留设计依据。
- [测试](tests/)和[脱敏证据](evidence/)用于核对已有版本的行为。历史结果只适用于对应版本和场景。
- 新规格和工单统一进入 [Jmeter-TPS Issues](https://github.com/Zengxiansheng007/Jmeter-TPS/issues)。旧版编号可在 [POC 规格](https://github.com/Zengxiansheng007/coedx-home/issues/155)和 [v0.3 规格](https://github.com/Zengxiansheng007/coedx-home/issues/161)中查阅。

## 本地使用

Writer 的运行环境为 Windows、Python 3、Java 和 JMeter 5.6.3。使用前阅读[输入规则](skills/jmeter-tps-writer/references/input.md)和[故障复验说明](skills/jmeter-tps-writer/references/diagnostics.md)。只在授权范围内发送请求。

在项目根目录运行下列命令可检查离线单元测试。

```powershell
python -B -X utf8 -m unittest discover -s tests -p "test_*.py"
```

## 公开材料

公开副本中，历史测试地址及本机路径已替换为示例值或相对说明。请勿提交真实 cURL、Cookie、账号数据、私有日志、未经脱敏的 JMX 和报告。提交前请检查暂存文件，尤其是新增测试夹具及文档示例。
