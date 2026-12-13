import org.apache.jmeter.util.JMeterUtils
import org.apache.jmeter.save.SaveService
import org.apache.jmeter.control.gui.TestPlanGui
import org.apache.jmeter.threads.gui.ThreadGroupGui
import org.apache.jmeter.testelement.TestPlan
import org.apache.jmeter.threads.ThreadGroup as JMeterThreadGroup
import org.apache.jmeter.protocol.http.control.HeaderManager
import org.apache.jmeter.protocol.http.sampler.HTTPSamplerProxy
import org.apache.jmeter.protocol.http.control.gui.HttpTestSampleGui
import org.apache.jmeter.protocol.http.config.gui.HttpDefaultsGui
import org.apache.jmeter.protocol.http.gui.HeaderPanel
import javax.swing.SwingUtilities

// Exercise real GUI property editors offline. No engine or visible window is started.
JMeterUtils.setJMeterHome(args[0])
JMeterUtils.loadJMeterProperties(args[0] + '/bin/jmeter.properties')
JMeterUtils.initLocale()
def tree = SaveService.loadTree(new File(args[1]))
def plan = tree.list().find { it instanceof TestPlan }
def group = tree.getTree(plan).list().find { it instanceof JMeterThreadGroup }
assert !group.isEnabled()
def children = tree.getTree(plan).getTree(group)
def defaults = children.list().find { it.name == 'HTTP 请求默认值' }
def requests = children.list().findAll { it instanceof HTTPSamplerProxy }
def ports = new groovy.json.JsonSlurper().parseText(args[3])
assert requests.size() == ports.size()
assert requests.take(2)*.getPath() == ['/api/quotes', '/api/ratings']
assert requests.every { it.getMethod() == 'GET' }
SwingUtilities.invokeAndWait {
    def defaultEditor = new HttpDefaultsGui()
    defaultEditor.configure(defaults)
    def edited = defaultEditor.createTestElement()
    assert edited.getPropertyAsString('HTTPSampler.domain') == '127.0.0.1'
    assert edited.getPropertyAsString('HTTPSampler.port') == args[2]
    new TestPlanGui().configure(plan)
    new ThreadGroupGui().configure(group)
    requests.eachWithIndex { request, i ->
        def editor = new HttpTestSampleGui()
        editor.configure(request)
        def copied = new HTTPSamplerProxy()
        editor.modifyTestElement(copied)
        assert copied.getPath() == request.getPath()
        assert copied.getPropertyAsString('HTTPSampler.port') == ports[i]
        assert copied.getMethod() == 'GET'
        def headers = children.getTree(request).list().findAll { it instanceof HeaderManager }
        assert headers.size() == 1
        new HeaderPanel().configure(headers[0])
        println 'GUI round-trip ' + copied.getName() + ' ' + copied.getPath()
    }
}
System.exit(0)
