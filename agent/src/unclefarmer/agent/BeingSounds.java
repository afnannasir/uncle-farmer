package unclefarmer.agent;

/**
 * Sounds the server plays on a being, and the plain sounds it plays for us alone: IN op=45 (int
 * being id | short sound | [byte how it mixes with the being's voice]: game.N.N, then game.i.a(ISI))
 * and the two-byte form of IN op=44 (short sound, no place: game.N.M, then game.ax.a(I)), kept here
 * with id 0. The longer op=44 is a sound at a place, kept by the game as a helper being: not here.
 *
 * Some skills of our own come with no cast report at all, only their sound on us (live 2026-12-08:
 * an Elf's Scorch 12675, Lava Armor 12674, Magic Shield 12678): the bot confirms them by it.
 * Read-only: kept in memory, never written anywhere, nothing sent.
 */
final class BeingSounds {

    private static final int KEEP = 256;
    private static final long[] AT = new long[KEEP];
    private static final int[] ID = new int[KEEP];
    private static final int[] SOUND = new int[KEEP];
    private static int next;              // ring position of the next one
    private static int count;

    private BeingSounds() { }

    /** op=45: [op][int id][short sound][byte mode, optional]. */
    static void onBeing(byte[] m) {
        if (m == null || m.length < 7) return;
        add(Protocol.readInt(m, 1), (short) Protocol.readShort(m, 5));     // signed, as the game reads it
    }

    /** op=44 of two bytes after the op: a sound with no place and no being (the game's own ax.a). */
    static void onPlain(byte[] m) {
        if (m == null || m.length != 3) return;
        add(0, (short) Protocol.readShort(m, 1));
    }

    private static synchronized void add(int id, int sound) {
        AT[next] = System.currentTimeMillis();
        ID[next] = id;
        SOUND[next] = sound;
        next = (next + 1) % KEEP;
        if (count < KEEP) count++;
    }

    /** {"now":ms,"sounds":[{"t":ms,"id":being,"sound":n}]}: the ones after since, oldest first. */
    static synchronized String since(long since) {
        StringBuilder sb = new StringBuilder(256);
        sb.append("{\"now\":").append(System.currentTimeMillis()).append(",\"sounds\":[");
        boolean first = true;
        for (int i = 0; i < count; i++) {
            int j = (next - count + i + KEEP) % KEEP;
            if (AT[j] <= since) continue;
            if (!first) sb.append(',');
            first = false;
            sb.append("{\"t\":").append(AT[j]).append(",\"id\":").append(ID[j])
                    .append(",\"sound\":").append(SOUND[j]).append('}');
        }
        return sb.append("]}").toString();
    }

    /** For the agent's own tests: forget everything. */
    static synchronized void clear() {
        next = 0;
        count = 0;
    }
}
