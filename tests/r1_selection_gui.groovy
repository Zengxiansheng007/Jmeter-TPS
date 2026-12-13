// Drive a hidden JMeter window on the Swing event thread. No run may save the plan.
import org.apache.jmeter.JMeter
import org.apache.jmeter.assertions.ResponseAssertion
import org.apache.jmeter.config.CSVDataSet
import org.apache.jmeter.control.gui.TestPlanGui
import org.apache.jmeter.engine.StandardJMeterEngine
import org.apache.jmeter.gui.*
import org.apache.jmeter.gui.action.*
import org.apache.jmeter.gui.tree.*
import org.apache.jmeter.protocol.http.control.HeaderManager
import org.apache.jmeter.protocol.http.sampler.HTTPSamplerProxy
import org.apache.jmeter.reporters.ResultCollector
import org.apache.jmeter.save.SaveService
import org.apache.jmeter.testelement.TestPlan
import org.apache.jmeter.threads.ThreadGroup as TG
import org.apache.jmeter.util.JMeterUtils

import java.awt.Container
import java.awt.event.ActionEvent
import java.security.MessageDigest
import java.time.Duration
import javax.swing.*
import javax.swing.tree.TreePath

def edt = { Closure action -> SwingUtilities.invokeAndWait(action as Runnable) }
def components
components = { c -> [c] + (c instanceof Container ? c.components.collectMany(components) : []) }

try {
    def file = new File(args[1]).canonicalFile
    def sha = { MessageDigest.getInstance('SHA-256').digest(file.bytes).encodeHex().toString() }
    def original = sha()
    JMeterUtils.setJMeterHome(args[0])
    JMeterUtils.loadJMeterProperties(args[0] + '/bin/jmeter.properties')
    JMeterUtils.initLocale()
    JMeterUtils.setLocale(Locale.SIMPLIFIED_CHINESE)
    JMeterUtils.setProperty('save_automatically_before_run', 'false')
    ['target', 'accounts'].each { JMeterUtils.getJMeterProperties().remove(it) }
    def plan = SaveService.loadTree(file)
    def gui, frame, node, editor, table, start, defaultValue, rating
    edt {
        assert !JMeter.isNonGUI()
        def action = ActionRouter.instance
        action.populateCommandMap()
        def model = new JMeterTreeModel()
        def listener = new JMeterTreeListener(model)
        listener.setActionHandler(action)
        GuiPackage.initInstance(listener, model)
        gui = GuiPackage.instance
        frame = new MainFrame(model, listener)
        gui.setMainFrame(frame)
        model.addSubTree(plan, model.root.getChildAt(0))
        gui.setTestPlanFile(file.path)
        assert !gui.shouldSaveBeforeRun() && !frame.visible
        node = model.getNodesOfType(TestPlan).first()
        def groups = model.getNodesOfType(TG)
        assert groups.size() == 1
        def group = groups.first().testElement
        assert !group.scheduler && group.samplerController.loops == 1
        assert !group.samplerController.getPropertyAsBoolean('LoopController.continue_forever', true)
        def csv = model.getNodesOfType(CSVDataSet)*.testElement
        assert csv.size() == 1 && csv[0].enabled && csv[0].getPropertyAsString('filename') == '.private/accounts.csv'
        assert !csv[0].getPropertyAsBoolean('recycle') && csv[0].getPropertyAsBoolean('stopThread')
        def reports = model.getNodesOfType(ResultCollector)*.testElement
        assert reports*.name.sort() == ['查看结果树', '汇总报告', '聚合报告'].sort()
        assert reports.every { !it.enabled }
        def samplers = model.getNodesOfType(HTTPSamplerProxy)
        assert samplers*.testElement*.name == ['查询披萨语录 [T01]', '查询我的评分 [T02]']
        rating = samplers.last().testElement
        samplers.each { s ->
            def children = s.children().toList()*.testElement
            assert children.count { it instanceof HeaderManager } == 1
            assert children.count { it instanceof ResponseAssertion } == 3
            ([s.testElement] + children).each { item ->
                def view = gui.getGui(item)
                view.clearGui()
                view.configure(item)
                def copy = item.clone()
                copy.clear()
                view.modifyTestElement(copy)
                assert copy.name == item.name
                if (item instanceof HTTPSamplerProxy) assert copy.path == item.path && copy.method == 'GET'
                if (item instanceof HeaderManager) assert copy.size() == item.size()
                if (item instanceof ResponseAssertion) assert copy.testStrings.size() == 1
            }
        }
        def threads = gui.getGui(group)
        threads.clearGui()
        threads.configure(group)
        def field = components(threads).find { it instanceof JTextField && it.text == '${__P(accounts,1)}' }
        assert field != null
        field.text = '2'
        threads.modifyTestElement(group)
        assert group.numThreads == 2
        frame.tree.setSelectionPath(new TreePath(node.path))
        editor = gui.getGui(node.testElement)
        assert editor instanceof TestPlanGui
        editor.clearGui()
        editor.configure(node.testElement)
        table = components(editor).find { it instanceof JTable && it.rowCount && it.getValueAt(0,0) == 'target' }
        assert table
        defaultValue = table.getValueAt(0,1)
        assert defaultValue == '${__P(target,)}'
        assert ['target', 'T01', 'T02', 'ALL', '自动保存'].every { node.testElement.comment.contains(it) }
        assert group.comment.contains('.private/accounts.csv')
        start = new Start()
    }
    def cases = [initial: null, all: 'ALL', blank: '', guest: 'T01', login: 'T02',
                 restored: defaultValue, invalid: 'T99', numeric: '0', again: 'ALL', cleared: '',
                 renamed: 'T02', duplicate: 'ALL', deselected: '']
    cases.each { tag, value ->
        new File('active').text = tag
        edt {
            if (tag == 'renamed') rating.name = '修改后的标题 [T02]'
            if (tag == 'duplicate') rating.name = '编号重复 [T01]'
            if (value != null) {
                assert table.editCellAt(0, 1)
                table.editorComponent.text = value
                assert table.cellEditor.stopCellEditing()
                editor.modifyTestElement(node.testElement)
                assert table.getValueAt(0, 1) == value
            }
            assert !gui.shouldSaveBeforeRun() && !frame.visible
            start.doAction(new ActionEvent(frame, ActionEvent.ACTION_PERFORMED, 'start'))
        }
        StandardJMeterEngine engine = start.engine
        engine.awaitTermination(Duration.ofSeconds(30))
        edt { assert !frame.visible }
        assert sha() == original
        println 'END ' + tag + ' ' + sha()
    }
    edt { frame.dispose() }
    System.exit(0)
} catch (Throwable error) {
    error.printStackTrace()
    System.exit(1)
}
