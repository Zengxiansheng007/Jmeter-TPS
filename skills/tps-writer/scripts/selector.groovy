if (vars.iteration > 1) {
    ctx.thread.stop();
    return 'tps_empty';
};
if (vars.get('tps_route')) return vars.get('tps_route');
vars.put('tps_route', 'tps_empty');
def pick = vars.get('target') ?: '';
def allow = 'ALLOWED'.tokenize();
if (pick != 'ALL' && !(pick in allow)) {
    if (ctx.threadNum == 0) log.warn(pick ? 'TPS_INVALID 无效编号，零请求' : 'TPS_MISSING 未选择或空值，零请求');
    return 'tps_empty';
};
def scan = new org.apache.jorphan.collections.SearchByClass(org.apache.jmeter.protocol.http.sampler.HTTPSamplerProxy);
ctx.thread.testTree.traverse(scan);
def labels = scan.searchResults.collect { it.name };
def ids = labels.collect { name -> allow.find { name.endsWith('['+it+']') } };
if (ids.size() != allow.size() || !ids.containsAll(allow)) {
    if (ctx.threadNum == 0) log.warn('TPS_BAD_LAYOUT 请求编号重复或缺失');
    return 'tps_empty';
};
def guests = 'GUESTS'.tokenize();
def selected = pick == 'ALL' ? allow : [pick];
if (selected.any { !(it in guests) }) {
    def base = org.apache.jmeter.services.FileServer.fileServer.baseDir;
    def readColumn = { name ->
        def data;
        try {
            data = new File(base, '.private/' + name + '.csv').bytes;
        } catch (IOException e) {
            return [];
        };
        def expected = props.getProperty('tps.' + name + '.sha256');
        if (expected && java.security.MessageDigest.getInstance('SHA-256').digest(data).encodeHex().toString() != expected) {
            log.warn('TPS_CHANGED 本地账号材料已变化');
            return [];
        };
        try {
            def text = java.nio.charset.StandardCharsets.UTF_8.newDecoder().decode(java.nio.ByteBuffer.wrap(data));
            return text.toString().readLines();
        } catch (java.nio.charset.CharacterCodingException e) {
            return [];
        };
    };
    def rows = readColumn('accounts');
    def row = rows.indexOf(vars.get('tps_cookie'));
    def identities = rows.drop(1).collect { value ->
        if (value != value.strip() || value.contains('$' + '{')) return null;
        if (value.codePoints().anyMatch { it < 32 || it in [127, 133, 8232, 8233] }) return null;
        def fields = value.replaceAll(/[; ]+$/, '').split(';', -1).collect { it.trim() };
        if (fields.any { it.indexOf('=') < 1 || !it.matches('[!-~]+=.*') }) return null;
        return fields.sort();
    };
    if (row < 1 || rows.size() <= ctx.threadGroup.numThreads || rows[0] != 'cookie' ||
        identities.contains(null) || identities.toSet().size() != identities.size()) {
        log.warn('TPS_BAD_ACCOUNTS 请核对 .private/accounts.csv 与线程数，零请求');
        return 'tps_empty';
    };
    if (selected.any { it in 'TOKEN_IDS'.tokenize() }) {
        def tokens = readColumn('ctokens');
        if (tokens.size() != rows.size() || tokens[0] != 'ctoken' || tokens.any { it.isBlank() }) {
            if (ctx.threadNum == 0) log.warn('TPS_BAD_TOKENS 请核对 .private/ctokens.csv');
            return 'tps_empty';
        };
        vars.put('tps_ctoken', java.net.URLEncoder.encode(tokens[row], 'UTF-8').replace('+', '%20'));
    };
    vars.putObject('tps_rows', rows);
};
int n = 0;
ids.eachWithIndex { id, i ->
    if ((id in selected) && (!(id in guests) || ctx.threadNum == 0)) {
        vars.put('tps_send_'+(++n), labels[i]);
        def user = (id in guests) ? 'guest' : vars.getObject('tps_rows').indexOf(vars.get('tps_cookie'));
        vars.put('tps_pair_'+labels[i], id+'.'+user);
    };
};
vars.put('tps_route', 'tps_send');
return 'tps_send';
