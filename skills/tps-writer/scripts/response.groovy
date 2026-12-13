import com.fasterxml.jackson.databind.DeserializationFeature
import com.fasterxml.jackson.databind.ObjectMapper

// 每个样本先清空上次结果。只保留类型和结构，错误信息不含响应原文。
def fields = ['quotes', 'ratings', 'success', 'code']
fields.each { vars.put('tps_' + it, '无效 JSON') }
vars.put('tps_login', '未判定')
def parser = new ObjectMapper().enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
    .enable(DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS)
def root
try {
    root = parser.readTree(prev.getResponseData())
} catch (IOException ignored) {
    return
}
if (root == null || root.isMissingNode()) return

String shape(node, field) {
    if (node.isMissingNode()) return '缺失'
    if (node.isNull()) return 'null'
    if (node.isObject()) return '对象'
    if (node.isTextual()) return '字符串'
    if (node.isBoolean()) return '布尔值 ' + node.booleanValue()
    if (node.isNumber() && field == 'code') return node.decimalValue().signum() == 0 ? '数值 0' : '非零数值'
    if (node.isNumber()) return '数值'
    if (node.isEmpty()) return '空数组'
    if (field == 'quotes') return node.every { it.isTextual() } ? '非空字符串数组' : '含非字符串的数组'
    return '非空数组'
}
fields.each { vars.put('tps_' + it, shape(root.path(it), it)) }

// 遍历解码后的字符串值，包含嵌套对象与数组内的提示。
def expiry = ~/(?ix)
    (?:登[录入](?:状态|态|信息|凭证|会话)?|会话)(?:已|已经)?(?:失效|过期|超时)
    | 未登[录入] | 请(?:先|重新)登[录入]
    | \b(?:login|session|token)\s+(?:(?:has|is)\s+)?(?:expired|invalid|timed\s+out)\b
    | \b(?:expired|invalid|timed\s+out)\s+(?:(?:access|refresh)\s+)?(?:login|session|token)\b
    | \b(?:please\s+(?:log|sign)\s*in|not\s+logged\s+in|login\s+required)\b
/
boolean hasHint(node, pattern) {
    if (node.isTextual()) return pattern.matcher(node.textValue()).find()
    return node.isContainerNode() && node.any { hasHint(it, pattern) }
}
vars.put('tps_login', hasHint(root, expiry) ? '存在登录失效提示' : '无登录失效提示')
