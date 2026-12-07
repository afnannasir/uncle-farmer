package unclefarmer.agent;

import java.nio.charset.Charset;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * The names the server sent for what is in sight, before the client's language pack.
 *
 * The client translates a name as the being is made (the constructor of game.B puts it through
 * game.Trans) and keeps the translation only, so a name in memory depends on the player's language
 * folder: one English pack shows the server's "Shard Marketplace" as "Shard Broker", another as it
 * came. What the server sent is only in the messages, read here as the client reads them (javap of
 * 2026-12-02):
 *
 *   IN op=32 (game.N.z)  a being or a thing on the ground appears: {@link Protocol#sentName}
 *   IN op=33 (game.N.A)  gone: pairs of id (4) and sound (2)
 *   IN op=34 (game.i.b)  attributes of a being: id, then (attribute, value) pairs; 31 is a new name
 *   IN op=6              another map: everything is forgotten
 */
final class Names {

    static final Charset GBK = Charset.forName("GBK");
    /** More than any map holds at once; past it the names start again from the next messages. */
    private static final int MOST = 8192;
    private static final int RENAMED = 31;

    private static final Map<Integer, String> SENT = new ConcurrentHashMap<Integer, String>();

    private Names() { }

    /** IN op=32. */
    static void appeared(byte[] m) {
        String name = Protocol.sentName(m);
        if (m.length < 7) return;
        Integer id = Integer.valueOf(Protocol.readInt(m, 1));
        if (name == null) {
            SENT.remove(id);          // the number has a new owner, whose name we can't read
            return;
        }
        if (SENT.size() >= MOST) SENT.clear();
        SENT.put(id, name);
    }

    /** IN op=33. */
    static void gone(byte[] m) {
        for (int p = 1; p + 6 <= m.length; p += 6) SENT.remove(Integer.valueOf(Protocol.readInt(m, p)));
    }

    /** IN op=34: only a new name matters here. The width of a value goes by its attribute's tens:
     *  1x two bytes, 2x one, the others four; a name takes the rest of the message. */
    static void changed(byte[] m) {
        if (m.length < 7) return;
        Integer id = Integer.valueOf(Protocol.readInt(m, 1));
        for (int p = 5; m.length - p >= 2; ) {
            int attribute = m[p++];
            int tens = attribute / 10;
            int width = tens == 1 ? 2 : tens == 2 ? 1 : 4;
            if (m.length - p < width) return;
            if (attribute == RENAMED) {
                String name = clean(new String(m, p, m.length - p, GBK));
                if (name != null && SENT.containsKey(id)) SENT.put(id, name);
                return;
            }
            p += width;
        }
    }

    /** IN op=6. */
    static void forget() {
        SENT.clear();
    }

    /** What the server called it, when that isn't what the client shows; else null. */
    static String other(int id, String shown) {
        String sent = SENT.get(Integer.valueOf(id));
        return sent == null || (shown != null && sent.equals(shown.trim())) ? null : sent;
    }

    /** A name without the marks the client splits it at ("Kind>><< name||| belongs to X"), or null
     *  when nothing is left. */
    static String clean(String s) {
        String name = s.replace(">><<", "").replace("|||", "").trim();
        return name.isEmpty() ? null : name;
    }
}
