package unclefarmer.agent;

/**
 * The menus the server sent (IN op=62) and what the client does with each.
 *
 * The client drops some of them without a sound or a word, by the menus already open: an NPC's
 * second menu "that never came" may have come and been dropped. Which ones is the client's own rule
 * (javap of 2026-12-02: game.N.U, then game.i.a(game.y, short)):
 *
 *   message: op, sound (2), mode (1), npc id (4, game.y.a), window flags (1, y.b), service (1, y.c), text
 *   - mode bit 4: only shown when no menu is open
 *   - fewer than 12 bytes after the op: no menu, it closes the open ones
 *   - what is left of the mode (less 4, and 8 for UTF-8 text) is 2: the open ones are closed first
 *   - the top menu has flag 8: only the same service, or a menu with flag 16, may open over it
 *   - the top menu has flag 16 and the one under it has flag 8 and another service: dropped
 *     (with nothing under it the client reads past the list's start, and loses the menu to that)
 *   - an open menu of the same service has flag 4: dropped
 *
 * What is noted is what those rules say of the menus open as the message arrives, just before the
 * client handles it. Kept in memory, the newest {@link #KEEP}; a dropped one also goes to the
 * agent's log. Only numbers: no text of a menu is kept.
 */
final class MenuLog {

    static final int KEEP = 40;
    static final String SHOWN = "shown";
    static final String CLOSES = "closes the open menus";

    private static final java.util.ArrayDeque<String> ROWS = new java.util.ArrayDeque<String>();

    private MenuLog() { }

    /** IN op=62, unless it is a sheet of ours kept from the game. */
    static void inbound(byte[] m) {
        if (m.length < 10) return;
        int[][] open = null;
        try {
            open = Dialogs.openMenus();
        } catch (Memory.Unavailable ignored) {
            // not logged in: what is open can't be read, the menu is noted all the same
        }
        note(m, open, System.currentTimeMillis());
    }

    static void note(byte[] m, int[][] open, long now) {
        int npc = Protocol.readInt(m, 4);
        int flags = m[8];
        int service = m[9];
        String fate = open == null ? "unknown" : fate(m[3], flags, service, m.length - 1, open);
        StringBuilder sb = new StringBuilder(128);
        sb.append(now).append("|{\"t\":").append(now).append(",\"npc\":").append(npc)
          .append(",\"service\":").append(service).append(",\"kind\":").append(flags)
          .append(",\"open\":").append(open == null ? -1 : open.length)
          .append(",\"fate\":\"").append(fate).append("\"}");
        synchronized (ROWS) {
            ROWS.addLast(sb.toString());
            while (ROWS.size() > KEEP) ROWS.removeFirst();
        }
        if (fate.startsWith("dropped")) Log.info("menu from " + npc + ", service " + service + ": " + fate);
    }

    /** What the client does with a menu. open: {window flags, service} of each open one, top last. */
    static String fate(int mode, int flags, int service, int payload, int[][] open) {
        if ((mode & 4) != 0 && open.length > 0) return "dropped: only shown with no menu open";
        if (payload < 12) return CLOSES;
        if ((mode & ~12) == 2) return SHOWN;
        if (open.length > 0) {
            int[] top = open[open.length - 1];
            if ((top[0] & 8) != 0 && top[1] != service && (flags & 16) == 0) {
                return "dropped: the open menu of service " + top[1] + " lets no other over it";
            }
            if ((top[0] & 16) != 0) {
                if (open.length < 2) return "dropped: the client failed on the passing menu that is up alone";
                int[] under = open[open.length - 2];
                if ((under[0] & 8) != 0 && under[1] != service) {
                    return "dropped: the menu of service " + under[1] + " under the passing one lets no other over it";
                }
            }
        }
        // The client takes out the older menus of the service as it goes (unless the new one has flag
        // 32), and passes over the one after each it took out: that one's flag 4 counts for nothing.
        for (int i = 0; i < open.length; i++) {
            if (open[i][1] != service) continue;
            if ((open[i][0] & 4) != 0) return "dropped: one of service " + service + " is open already";
            if ((flags & 32) == 0) i++;
        }
        return SHOWN;
    }

    /** {"now":ms,"menus":[{"t","npc","service","kind","open","fate"}]} newer than since (ms). */
    static String since(long since) {
        StringBuilder sb = new StringBuilder(256);
        sb.append("{\"now\":").append(System.currentTimeMillis()).append(",\"menus\":[");
        boolean first = true;
        synchronized (ROWS) {
            for (String row : ROWS) {
                int bar = row.indexOf('|');
                if (Long.parseLong(row.substring(0, bar)) <= since) continue;
                if (!first) sb.append(',');
                first = false;
                sb.append(row, bar + 1, row.length());
            }
        }
        return sb.append("]}").toString();
    }
}
