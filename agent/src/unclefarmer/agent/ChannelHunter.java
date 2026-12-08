package unclefarmer.agent;

import java.lang.instrument.Instrumentation;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.Iterator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Finds the game's netty Channel and splices a passive tap into its pipeline.
 *
 * The Channel is not reachable through any public API, so every loaded application class is checked
 * for a static field that leads, within a couple of hops, to a live Channel. The connection only
 * exists after login, hence the polling.
 */
final class ChannelHunter implements Runnable {

    private static final int NODE_BUDGET = 40000;

    /** Full scans of every loaded class: often while nothing is connected, rarely once it is. */
    private static final long FULL_SCAN_IDLE_MS = 2000L;
    private static final long FULL_SCAN_LIVE_MS = 30000L;

    /**
     * Checks of just the fields that led to a Channel before. Every login opens a new connection,
     * and the client sends the login and the character choice within a second or two of opening it;
     * a tap that arrives later misses which character is being played, and anything said in between.
     */
    private static final long QUICK_IDLE_MS = 50L;
    private static final long QUICK_LIVE_MS = 1000L;

    /** Where the client keeps its connection to the server and its voice socket: the one game.N, in its
     *  static field j, and the one game.x, in its static field a, have them in a field (javap of
     *  2026-12-02). Known from the start, the first login of a game is joined as fast as the later ones.
     *  Found by the full scan alone it was joined 2 s late, and what the server had sent by then was
     *  missed: the names of everyone in sight (Names, live 2026-12-02). */
    static final String[][] KNOWN = {{"game.N", "j"}, {"game.x", "a"}};
    /** Who loads the game's own classes: the agent's loader, the application's. Never netty's: the game
     *  ships netty inside its Java (rt.jar), whose loader is null and knows no class of the game. Asked
     *  there, neither known place was ever found (live 2026-12-04), nor the current voice socket. */
    static final ClassLoader GAME = ChannelHunter.class.getClassLoader();
    /** A full scan slower than this is told in the log: nothing is joined while it runs. */
    private static final long SLOW_SCAN_MS = 200L;

    /** The channels tapped and open at the last look, for the threads that aren't this one's. */
    private static volatile List<Object> open = Collections.emptyList();

    private final Instrumentation inst;
    private final Set<Object> tapped =
            Collections.newSetFromMap(new IdentityHashMap<Object, Boolean>());
    /** Static fields a Channel has been reached from; the game reuses them for each new connection. */
    private final Set<Field> roots = new LinkedHashSet<Field>();
    /** Shuts down what the game leaves running of each closed connection. */
    private final DeadLinks links = new DeadLinks();
    private final Tries tries = new Tries();
    private Field currentRoot;
    private Class<?> channelClass;
    private int nodes;

    /** Channels the tap couldn't be put into. A pipeline still being built is tried again at the next
     *  looks; one that keeps refusing (another game version) only now and then: each try writes the
     *  pipeline and the error to the log. */
    static final class Tries {
        static final int AT_ONCE = 5;
        static final long THEN_EVERY_MS = 2000L;
        private final Map<Object, long[]> failed = new IdentityHashMap<Object, long[]>();   // {times, the last}

        boolean due(Object channel, long now) {
            long[] f = failed.get(channel);
            return f == null || f[0] < AT_ONCE || now - f[1] >= THEN_EVERY_MS;
        }

        void failed(Object channel, long now) {
            long[] f = failed.get(channel);
            failed.put(channel, new long[] {f == null ? 1 : f[0] + 1, now});
        }

        void forgetClosed() {
            for (Iterator<Object> i = failed.keySet().iterator(); i.hasNext(); ) {
                if (!DeadLinks.active(i.next())) i.remove();
            }
        }
    }

    ChannelHunter(Instrumentation inst) {
        this.inst = inst;
    }

    @Override
    public void run() {
        boolean announced = false;
        boolean looked = false;
        long lastFull = 0;
        while (true) {
            boolean live = false;
            try {
                if (channelClass == null) channelClass = findLoaded("io.netty.channel.Channel");
                if (channelClass != null) {
                    if (!announced) {
                        Log.info("netty is loaded, scanning for the Channel");
                        announced = true;
                    }
                    if (!looked) {
                        looked = true;
                        for (String[] k : KNOWN) {
                            Field known = knownRoot(GAME, k[0], k[1]);
                            if (known != null) roots.add(known);
                        }
                        // The first full scan waits its turn: netty is loaded as the first login begins, and
                        // this thread can't look at the known fields while it goes through every class.
                        if (!roots.isEmpty()) lastFull = System.currentTimeMillis();
                        Log.info("known places of the connection: " + roots.size() + " of " + KNOWN.length);
                    }
                    if (!roots.isEmpty()) quickScan();
                    live = pruneAndCheckLive();
                    long now = System.currentTimeMillis();
                    if (now - lastFull >= (live ? FULL_SCAN_LIVE_MS : FULL_SCAN_IDLE_MS)) {
                        scan();
                        long took = System.currentTimeMillis() - now;
                        if (took >= SLOW_SCAN_MS) Log.info("full scan took " + took + " ms");
                        lastFull = now;
                        live = pruneAndCheckLive();
                    }
                }
            } catch (Throwable t) {
                Log.error("hunt", t);
            }
            try {
                Thread.sleep(live ? QUICK_LIVE_MS : QUICK_IDLE_MS);
            } catch (InterruptedException e) {
                return;
            }
        }
    }

    /**
     * Forgets closed channels and reports whether the game connection is up. The voice channel is
     * UDP and does not count: it can outlive a logout, and it is not where logins happen.
     */
    private boolean pruneAndCheckLive() {
        boolean live = false;
        long now = System.currentTimeMillis();
        links.closeOldVoice(tapped, currentVoice());
        for (Iterator<Object> it = tapped.iterator(); it.hasNext(); ) {
            Object channel = it.next();
            if (!isActive(channel)) {
                it.remove();
                links.closed(channel, now);
            } else if (channel.getClass().getName().indexOf("Datagram") < 0) {
                live = true;
            }
        }
        links.reap(tapped, now);
        tries.forgetClosed();
        open = new ArrayList<Object>(tapped);
        return live;
    }

    /**
     * Closes the server connections the game has forgotten: every tapped one but `current` (null: every
     * one). Switch account tells the server and drops its Channel without closing it (game.N, command
     * 1001); a server that is dead never does either, and when that old connection breaks at last, game.o
     * wipes whatever world is up by then and logs in a second time. How many were closed.
     */
    static int closeForgotten(Object current) {
        return closeForgotten(open, current);
    }

    static int closeForgotten(List<Object> channels, Object current) {
        int closed = 0;
        for (Object channel : channels) {
            if (channel == current || DeadLinks.datagram(channel) || !DeadLinks.active(channel)) continue;
            if (DeadLinks.call(channel, "close") != null) closed++;
        }
        if (closed > 0) Log.info("closed " + closed + " connection(s) the game had left open");
        return closed;
    }

    /**
     * The voice socket the game sends through now: game.x.a(). Null when it can't be read (another
     * game version), and then no voice socket is ever closed.
     */
    private Object currentVoice() {
        try {
            Class<?> voice = Class.forName("game.x", false, GAME);
            Method a = voice.getMethod("a");
            if (!Modifier.isStatic(a.getModifiers()) || !channelClass.isAssignableFrom(a.getReturnType())) return null;
            Object channel = a.invoke(null);
            return channel != null && DeadLinks.datagram(channel) ? channel : null;
        } catch (Throwable t) {
            return null;
        }
    }

    /** That static field, which must hold the class's own instance; null when the client has none such
     *  (another version): the full scan finds the connection then, as before. */
    static Field knownRoot(ClassLoader loader, String cls, String name) {
        try {
            Class<?> c = Class.forName(cls, false, loader);
            Field f = c.getDeclaredField(name);
            if (!Modifier.isStatic(f.getModifiers()) || f.getType() != c) return null;
            f.setAccessible(true);
            return f;
        } catch (Throwable t) {
            return null;
        }
    }

    private void quickScan() {
        nodes = 0;
        Set<Object> seen = Collections.newSetFromMap(new IdentityHashMap<Object, Boolean>());
        for (Field f : roots) {
            try {
                currentRoot = f;
                walk(f.get(null), 0, seen);
            } catch (Throwable ignored) { }
        }
    }

    private Class<?> findLoaded(String name) {
        for (Class<?> c : inst.getAllLoadedClasses()) {
            if (name.equals(c.getName())) return c;
        }
        return null;
    }

    private void scan() {
        nodes = 0;
        Set<Object> seen = Collections.newSetFromMap(new IdentityHashMap<Object, Boolean>());
        for (Class<?> c : inst.getAllLoadedClasses()) {
            if (c.getClassLoader() == null || !interesting(c.getName())) continue;
            Field[] fields;
            try {
                fields = c.getDeclaredFields();
            } catch (Throwable t) {
                continue;
            }
            for (Field f : fields) {
                if (!Modifier.isStatic(f.getModifiers()) || f.getType().isPrimitive()) continue;
                try {
                    f.setAccessible(true);
                    currentRoot = f;
                    walk(f.get(null), 0, seen);
                } catch (Throwable ignored) {
                    // Unreadable field; the next one may still lead somewhere.
                }
            }
        }
    }

    private static boolean interesting(String name) {
        return !name.startsWith("java.") && !name.startsWith("sun.") && !name.startsWith("jdk.")
                && !name.startsWith("javax.") && !name.startsWith("com.sun.")
                && !name.startsWith("javafx.") && !name.startsWith(Agent.PKG + ".")
                && !name.startsWith("io.netty.");
    }

    /** Depth-limited search for a live Channel reachable from a static field. */
    private void walk(Object o, int depth, Set<Object> seen) {
        if (o == null || depth > 2 || ++nodes > NODE_BUDGET) return;
        if (!seen.add(o)) return;

        if (channelClass.isInstance(o)) {
            long now = System.currentTimeMillis();
            if (tapped.contains(o) || !isActive(o) || !tries.due(o, now)) return;
            // before its first message is read: a name in it is this server's, not the last one's
            if (!DeadLinks.datagram(o)) PrivateChat.onServer(AutomaticLogin.chosenServer());
            if (attach(o)) {
                tapped.add(o);
                links.tapped(o);
                if (currentRoot != null) roots.add(currentRoot);
            } else {
                tries.failed(o, now);
            }
            return;
        }

        Class<?> c = o.getClass();
        if (c.isArray() || isSimple(c)) return;

        if (o instanceof Collection) {
            for (Object e : (Collection<?>) o) walk(e, depth + 1, seen);
            return;
        }
        if (o instanceof Map) {
            for (Object e : ((Map<?, ?>) o).values()) walk(e, depth + 1, seen);
            return;
        }
        if (!interesting(c.getName())) return;

        for (Class<?> k = c; k != null && k != Object.class; k = k.getSuperclass()) {
            Field[] fields;
            try {
                fields = k.getDeclaredFields();
            } catch (Throwable t) {
                return;
            }
            for (Field f : fields) {
                if (Modifier.isStatic(f.getModifiers()) || f.getType().isPrimitive()) continue;
                try {
                    f.setAccessible(true);
                    walk(f.get(o), depth + 1, seen);
                } catch (Throwable ignored) { }
            }
        }
    }

    private static boolean isSimple(Class<?> c) {
        return c.isPrimitive() || c.isEnum() || c == String.class || c == Class.class
                || Number.class.isAssignableFrom(c) || c == Boolean.class || c == Character.class;
    }

    private boolean isActive(Object channel) {
        try {
            Method m = channel.getClass().getMethod("isActive");
            m.setAccessible(true);
            return Boolean.TRUE.equals(m.invoke(channel));
        } catch (Throwable t) {
            return false;
        }
    }

    /**
     * Splices the tap in just before the last handler: the one position where messages are fully
     * decoded but not yet consumed. Earlier positions carry only ciphertext, since the first
     * handler in the chain is what decrypts.
     */
    private boolean attach(Object channel) {
        try {
            ClassLoader cl = channel.getClass().getClassLoader();
            Object pipeline = channel.getClass().getMethod("pipeline").invoke(channel);
            Class<?> pipelineClass = pipeline.getClass();

            Map<?, ?> handlers = (Map<?, ?>) pipelineClass.getMethod("toMap").invoke(pipeline);
            Log.info("pipeline for " + channel + ":");
            List<String> names = new ArrayList<String>();
            for (Map.Entry<?, ?> e : handlers.entrySet()) {
                Object handler = e.getValue();
                Log.info("    " + e.getKey() + "  ->  "
                        + (handler == null ? "null" : handler.getClass().getName()));
                names.add(String.valueOf(e.getKey()));
            }

            Class<?> inbound = Class.forName("io.netty.channel.ChannelInboundHandler", false, cl);
            Class<?> outbound = Class.forName("io.netty.channel.ChannelOutboundHandler", false, cl);
            Class<?> handlerClass = Class.forName("io.netty.channel.ChannelHandler", false, cl);

            if (names.isEmpty()) {
                Object tap = Proxy.newProxyInstance(cl, new Class<?>[]{inbound, outbound},
                        new PipeTap("head"));
                pipelineClass.getMethod("addFirst", String.class, handlerClass)
                        .invoke(pipeline, Agent.PKG, tap);
                Log.info("tap installed at the head (empty pipeline)");
            } else {
                String last = names.get(names.size() - 1);
                Object tap = Proxy.newProxyInstance(cl, new Class<?>[]{inbound, outbound},
                        new PipeTap("before " + last));
                pipelineClass.getMethod("addBefore", String.class, String.class, handlerClass)
                        .invoke(pipeline, last, Agent.PKG, tap);
                Log.info("tap installed before " + last);
            }
            return true;
        } catch (Throwable t) {
            Log.error("attach", t);
            return false;
        }
    }
}
