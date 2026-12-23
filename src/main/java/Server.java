import org.java_websocket.WebSocket;
import org.java_websocket.handshake.ClientHandshake;
import org.java_websocket.server.WebSocketServer;
import java.net.InetSocketAddress;
import java.nio.ByteBuffer;
import java.security.SecureRandom;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/** Releu: HOST primeste un cod, VIEWER intra cu codul, HOST accepta, apoi trec cadrele. */
public class Server extends WebSocketServer {
    private static class Room {
        final String code;
        final WebSocket host;
        WebSocket viewer;
        boolean accepted;
        Room(String code, WebSocket host) { this.code = code; this.host = host; }
    }

    private final Map<String, Room> rooms = new ConcurrentHashMap<>();
    private final Map<WebSocket, Room> byConn = new ConcurrentHashMap<>();
    private final Map<WebSocket, Integer> failures = new ConcurrentHashMap<>();
    private final SecureRandom random = new SecureRandom();

    public Server(int port) { super(new InetSocketAddress("0.0.0.0", port)); }

    // Mesaje text: HOST | JOIN 123456 | ACCEPT | REJECT | PING
    @Override
    public synchronized void onMessage(WebSocket c, String msg) {
        Room room = byConn.get(c);
        if (msg.equals("HOST") && room == null) {
            String code;
            do { code = String.format("%06d", random.nextInt(1_000_000)); } while (rooms.containsKey(code));
            Room r = new Room(code, c);
            rooms.put(code, r);
            byConn.put(c, r);
            c.send("CODE " + code);
        } else if (msg.startsWith("JOIN ") && room == null) {
            Room r = rooms.get(msg.substring(5).trim());
            if (r == null || r.viewer != null) {
                c.send("ERROR cod invalid sau ocupat");
                if (failures.merge(c, 1, Integer::sum) >= 5) c.close();
                return;
            }
            r.viewer = c;
            byConn.put(c, r);
            r.host.send("REQUEST");
            c.send("WAIT");
        } else if (room != null && c == room.host && room.viewer != null) {
            if (msg.equals("ACCEPT")) {
                room.accepted = true;
                room.viewer.send("OK");
                room.host.send("OK");
            } else if (msg.equals("REJECT")) {
                room.viewer.send("ERROR refuzat");
                room.viewer.close();
            }
        }
    }

    // Cadrele JPEG merg doar de la HOST la VIEWER, dupa acceptare
    @Override
    public void onMessage(WebSocket c, ByteBuffer frame) {
        Room r = byConn.get(c);
        if (r == null || c != r.host || !r.accepted) return;
        WebSocket v = r.viewer;
        // daca privitorul e lent, sarim cadrul ca sa nu creasca intarzierea
        if (v != null && v.isOpen() && !v.hasBufferedData()) v.send(frame);
    }

    @Override
    public synchronized void onClose(WebSocket c, int code, String reason, boolean remote) {
        failures.remove(c);
        Room r = byConn.remove(c);
        if (r == null) return;
        if (c == r.host) {
            rooms.remove(r.code);
            if (r.viewer != null) { byConn.remove(r.viewer); r.viewer.close(); }
        } else {
            r.viewer = null;
            r.accepted = false;
            if (r.host.isOpen()) r.host.send("LEFT");
        }
    }

    @Override public void onOpen(WebSocket c, ClientHandshake h) { }
    @Override public void onError(WebSocket c, Exception e) { System.err.println("Eroare: " + e); }
    @Override public void onStart() {
        setConnectionLostTimeout(30);
        System.out.println("Server pornit pe portul " + getPort());
    }

    public static void main(String[] args) {
        new Server(Integer.parseInt(System.getenv().getOrDefault("PORT", "8080"))).start();
    }
}
