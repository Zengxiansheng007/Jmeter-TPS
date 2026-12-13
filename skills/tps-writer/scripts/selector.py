"""Build one shared native ForEach/Switch pair around editable, sibling HTTP targets."""

import xml.etree.ElementTree as ET

from jmx import element, setprop


def route(targets):
    # Only Writer-generated IDs are constants. User-edited labels are read at run time.
    code = """
        if (vars.iteration > 1) {
            ctx.thread.stop()
            return 'tps_empty'
        }
        if (vars.get('tps_route')) return vars.get('tps_route')
        vars.put('tps_route', 'tps_empty')
        def pick = vars.get('target') ?: ''
        def allow = 'ALLOWED'.tokenize()
        if (pick != 'ALL' && !(pick in allow)) {
            if (ctx.threadNum == 0) log.warn(pick ? 'TPS_INVALID 无效编号，零请求' : 'TPS_MISSING 未选择或空值，零请求')
            return 'tps_empty'
        }
        def scan = new org.apache.jorphan.collections.SearchByClass(org.apache.jmeter.protocol.http.sampler.HTTPSamplerProxy)
        ctx.thread.testTree.traverse(scan)
        def labels = scan.searchResults.collect { it.name }
        def ids = labels.collect { name -> allow.find { name.endsWith('['+it+']') } }
        if (ids.size() != allow.size() || !ids.containsAll(allow)) {
            if (ctx.threadNum == 0) log.warn('TPS_BAD_LAYOUT 请求编号重复或缺失')
            return 'tps_empty'
        }
        def guests = 'GUESTS'.tokenize()
        if (allow.size() > guests.size()) {
            def base = org.apache.jmeter.services.FileServer.fileServer.baseDir
            def readColumn = { name ->
                def data = new File(base, '.private/' + name + '.csv').bytes
                def expected = props.getProperty('tps.' + name + '.sha256')
                if (expected && java.security.MessageDigest.getInstance('SHA-256').digest(data).encodeHex().toString() != expected) {
                    log.warn('TPS_CHANGED 本地账号材料已变化')
                    return []
                }
                new String(data, 'UTF-8').readLines()
            }
            def rows = readColumn('accounts')
            def row = rows.indexOf(vars.get('tps_cookie'))
            if (row < 1 || rows.toSet().size() != rows.size()) {
                log.warn('TPS_BAD_ACCOUNTS 无法唯一匹配账号行')
                return 'tps_empty'
            }
            if (NEEDS_TOKENS) {
                def tokens = readColumn('ctokens')
                if (tokens.size() != rows.size() || !tokens[row]) return 'tps_empty'
                vars.put('tps_ctoken', java.net.URLEncoder.encode(tokens[row], 'UTF-8').replace('+', '%20'))
            }
            vars.putObject('tps_rows', rows)
        }
        int n = 0
        ids.eachWithIndex { id, i ->
            if ((pick == 'ALL' || pick == id) && (!(id in guests) || ctx.threadNum == 0)) vars.put('tps_send_'+(++n), labels[i])
        }
        vars.put('tps_route', 'tps_send')
        return 'tps_send'
    """
    code = code.replace("ALLOWED", " ".join(t.id for t in targets))
    code = code.replace("NEEDS_TOKENS", str(any(t.ctoken for t in targets)).lower())
    code = code.replace("GUESTS", " ".join(t.id for t in targets if t.identity == "guest"))
    return "${__groovy(" + code.replace(",", r"\,") + ")}"


def add_selector(plan, group, targets):
    args = plan.find("elementProp/collectionProp")
    field = ET.SubElement(args, "elementProp", name="target", elementType="Argument")
    setprop(field, "Argument.name", "target")
    setprop(field, "Argument.value", "${__P(target,)}")
    setprop(field, "Argument.metadata", "=")
    setprop(plan, "TestPlan.comments", "选择 target 为 ALL 或一个目标编号。未选择时零请求。")

    loop = element("ForeachController", "ForeachControlPanel", "遍历本次选择")
    setprop(loop, "ForeachController.inputVal", route(targets))
    setprop(loop, "ForeachController.returnVal", "tps_label")
    setprop(loop, "ForeachController.useSeparator", "true", "boolProp")
    switch = element("SwitchController", "SwitchControllerGui", "按请求名执行")
    setprop(switch, "SwitchController.value", "${tps_label}")
    branches = ET.Element("hashTree")
    subtree = ET.Element("hashTree")
    subtree.extend([switch, branches])
    group.extend([loop, subtree])
    return branches
