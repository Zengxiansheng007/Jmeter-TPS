// Keep the JMeter GUI test isolated from the current user's Java preferences.
import java.util.*;
import java.util.prefs.*;
public final class MemoryPreferences implements PreferencesFactory {
  private final Preferences user = new Node(null,"");
  private final Preferences system = new Node(null,"");
  @Override public Preferences userRoot() { return user; }
  @Override public Preferences systemRoot() { return system; }
  private static final class Node extends AbstractPreferences {
    private final Map<String,String> data = new HashMap<>();
    private final Map<String,Node> children = new HashMap<>();
    Node(Node parent,String name) { super(parent,name); }
    protected void putSpi(String k,String v) { data.put(k,v); }
    protected String getSpi(String k) { return data.get(k); }
    protected void removeSpi(String k) { data.remove(k); }
    protected void removeNodeSpi() { ((Node)parent()).children.remove(name()); }
    protected String[] keysSpi() { return data.keySet().toArray(String[]::new); }
    protected String[] childrenNamesSpi() { return children.keySet().toArray(String[]::new); }
    protected Node childSpi(String name) { return children.computeIfAbsent(name,k->new Node(this,k)); }
    protected void syncSpi() {}
    protected void flushSpi() {}
  }
}
