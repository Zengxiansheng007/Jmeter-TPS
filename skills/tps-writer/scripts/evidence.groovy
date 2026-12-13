// Account numbers follow the Cookie actually sent, even when responses arrive out of order.
vars.put('account_no', 'unknown')
def cookies = (prev.requestHeaders ?: '').readLines().findAll { it ==~ /(?i)Cookie:.*/ }
        .collect { it.substring(it.indexOf(':') + 1).trim() }
if (prev.cookies) cookies.add(prev.cookies)
def rows = vars.getObject('tps_rows')
// Compare the selected CSV row with the actual Cookie without exposing either value.
def selected = rows?.indexOf(vars.get('tps_cookie')) ?: -1
def signedIn = sampler.headerManager?.getFirstHeaderNamed('Cookie') != null
vars.put('intended_account_no', !signedIn ? 'guest' : selected > 0 ? selected.toString() : 'unknown')
if (!cookies) {
    vars.put('account_no', 'guest')
} else if (rows && cookies.size() == 1) {
    def row = rows.indexOf(cookies.first())
    if (row > 0) vars.put('account_no', row.toString())
}
vars.put('wire_method', sampler.method)
def query = (prev.URL?.query ?: '').tokenize('&').findAll { it.startsWith('ctoken=') }
vars.put('wire_ctoken', query ? 'true' : 'false')
if (query && query != ['ctoken=' + vars.get('tps_ctoken')]) prev.successful = false

vars.put('redirect_codes', '')
// FOLLOW_SAME_ORIGIN

def timeout = (prev.responseCode + ' ' + prev.responseMessage) =~ /(?i)timeout|timed out/
vars.put('timeout_state', timeout ? 'server_unknown' : '')
// The HTTP reason phrase or exception message may contain private request values.
prev.responseMessage = prev.responseCode
