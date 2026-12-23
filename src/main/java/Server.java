import org.java_websocket.WebSocket;
import org.java_websocket.handshake.ClientHandshake;
import org.java_websocket.server.WebSocketServer;
import java.net.InetSocketAddress;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;

/** HELLO secret -> CODE; JOIN cod -> REQUEST; ACCEPT/REJECT; SHARE/VIEW; STOP -> END. */
public class Server extends WebSocketServer {
    private static class Peer {
        String code; Peer other; boolean sharing, viewing; int tries;
        final WebSocket ws;
        Peer(WebSocket ws) { this.ws = ws; }
    }
    private final Map<String, Peer> online = new HashMap<>();

    Server(int port) { super(new InetSocketAddress("0.0.0.0", port)); }

    // codul vine din secretul dispozitivului: ramane acelasi si nu poate fi ales de altcineva
    static String codeFor(String secret) throws Exception {
        byte[] h = MessageDigest.getInstance("SHA-256").digest(secret.getBytes(StandardCharsets.UTF_8));
        return String.format("%09d", Math.floorMod(ByteBuffer.wrap(h).getLong(), 1_000_000_000L));
    }

    @Override public void onOpen(WebSocket ws, ClientHandshake h) { ws.setAttachment(new Peer(ws)); }

    @Override public synchronized void onMessage(WebSocket ws, String m) {
        Peer p = ws.getAttachment();
        if (m.startsWith("HELLO ") && p.code == null) {
            try { p.code = codeFor(m.substring(6)); } catch (Exception e) { ws.close(); return; }
            Peer old = online.put(p.code, p);
            if (old != null) old.ws.close();
            ws.send("CODE " + p.code);
        } else if (p.code == null) {
            return;
        } else if (m.startsWith("JOIN ") && p.other == null) {
            Peer t = online.get(m.substring(5));
            if (t == null || t == p || t.other != null) {
                ws.send("ERROR Cod offline sau ocupat");
                if (++p.tries >= 10) ws.close();
                return;
            }
            p.other = t; t.other = p; p.viewing = true;
            t.ws.send("REQUEST " + p.code);
            ws.send("WAIT");
        } else if (m.equals("ACCEPT") && p.other != null && !p.viewing) {
            p.sharing = true;
            ws.send("SHARE");
            p.other.ws.send("VIEW");
        } else if (m.equals("REJECT") || m.equals("STOP")) {
            end(p);
        }
    }

    private void end(Peer p) {
        Peer o = p.other;
        if (o == null) return;
        for (Peer x : new Peer[]{p, o}) {
            x.other = null; x.sharing = false; x.viewing = false;
            if (x.ws.isOpen()) x.ws.send("END");
        }
    }

    @Override public void onMessage(WebSocket ws, ByteBuffer frame) {
        Peer p = ws.getAttachment();
        Peer o = p.other;
        if (p.sharing && o != null && o.ws.isOpen() && !o.ws.hasBufferedData()) o.ws.send(frame);
    }

    @Override public synchronized void onClose(WebSocket ws, int c, String r, boolean remote) {
        Peer p = ws.getAttachment();
        if (p == null) return;
        end(p);
        if (p.code != null) online.remove(p.code, p);
    }

    @Override public void onError(WebSocket ws, Exception e) { System.err.println("Eroare: " + e); }
    @Override public void onStart() { System.out.println("Server pornit pe portul " + getPort()); }

    public static void main(String[] a) {
        new Server(Integer.parseInt(System.getenv().getOrDefault("PORT", "8080"))).start();
    }
}
