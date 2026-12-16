import java.util.HashMap;
import java.util.Map;
import java.util.prefs.AbstractPreferences;
import java.util.prefs.Preferences;
import java.util.prefs.PreferencesFactory;

/** Keep JMeter's non-GUI tree off the Windows user registry. One JVM per stage. */
public final class RunnerPreferences implements PreferencesFactory {
    private final Preferences user = new Node(null, "");
    private final Preferences system = new Node(null, "");

    public Preferences userRoot() { return user; }
    public Preferences systemRoot() { return system; }

    private static final class Node extends AbstractPreferences {
        private final Map<String, String> values = new HashMap<>();

        Node(AbstractPreferences parent, String name) { super(parent, name); }
        protected AbstractPreferences childSpi(String name) { return new Node(this, name); }
        protected String[] childrenNamesSpi() { return new String[0]; }
        protected String[] keysSpi() { return values.keySet().toArray(new String[0]); }
        protected String getSpi(String key) { return values.get(key); }
        protected void putSpi(String key, String value) { values.put(key, value); }
        protected void removeSpi(String key) { values.remove(key); }
        protected void removeNodeSpi() { values.clear(); }
        protected void syncSpi() {}
        protected void flushSpi() {}
    }
}
