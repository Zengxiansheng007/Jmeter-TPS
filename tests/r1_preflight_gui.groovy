import org.apache.jmeter.util.JMeterUtils
import org.apache.jmeter.save.SaveService
import org.apache.jmeter.control.gui.TestPlanGui
import org.apache.jmeter.threads.gui.ThreadGroupGui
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
def plan = tree.list().first()
def group = tree.getTree(plan).list().first()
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
        new HeaderPanel().configure(children.getTree(request).list().first())
        println 'GUI round-trip ' + copied.getName() + ' ' + copied.getPath()
    }
}
System.exit(0)
