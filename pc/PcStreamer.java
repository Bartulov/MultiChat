import io.socket.client.IO;
import io.socket.client.Socket;
import org.json.JSONObject;

import java.io.IOException;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

public class PcStreamer {

    private static final int STREAM_PORT = 5005;
    private static final int CONTROL_PORT = 5006;

    public static void main(String[] args) throws Exception {
        String renderUrl = args.length > 0 ? args[0] : "https://nume-proiect.onrender.com";
        String localIp = getLocalIpv4();

        AtomicBoolean streaming = new AtomicBoolean(true);
        AtomicInteger targetFps = new AtomicInteger(30);
        final InetAddress[] phoneAddr = { null };
        final int[] phoneStreamPort = { STREAM_PORT };

        DatagramSocket controlSocket = new DatagramSocket(CONTROL_PORT);
        DatagramSocket streamSocket = new DatagramSocket();

        Thread ctrlThread = new Thread(() -> {
            byte[] buf = new byte[1024];
            while (true) {
                try {
                    DatagramPacket pkt = new DatagramPacket(buf, buf.length);
                    controlSocket.receive(pkt);
                    String msg = new String(pkt.getData(), 0, pkt.getLength(), StandardCharsets.UTF_8).trim();

                    if (msg.startsWith("HELLO")) {
                        phoneAddr[0] = pkt.getAddress();
                        System.out.println("[PC] Telefon conectat din LAN: " + phoneAddr[0].getHostAddress());
                        sendUdp(controlSocket, pkt.getAddress(), pkt.getPort(), "WELCOME");
                    } else if (msg.startsWith("PING:")) {
                        sendUdp(controlSocket, pkt.getAddress(), pkt.getPort(), "PONG:" + msg.substring(5));
                    } else if (msg.startsWith("FPS:")) {
                        int fps = Math.max(1, Math.min(120, Integer.parseInt(msg.substring(4))));
                        targetFps.set(fps);
                        System.out.println("[PC] FPS setat la " + fps);
                    } else if ("STOP".equals(msg)) {
                        streaming.set(false);
                    } else if ("START".equals(msg)) {
                        streaming.set(true);
                    }
                } catch (Exception e) {
                    System.out.println("[PC] Eroare control: " + e.getMessage());
                }
            }
        });
        ctrlThread.setDaemon(true);
        ctrlThread.start();

        Socket socket = IO.socket(renderUrl);
        final String[] roomCode = { null };

        socket.on(Socket.EVENT_CONNECT, args1 -> {
            System.out.println("[PC] Conectat la Render, cer cod...");
            socket.emit("create-room");
        });

        socket.on("room-created", data -> {
            JSONObject obj = (JSONObject) data[0];
            roomCode[0] = obj.getString("code");
            System.out.println("=================================");
            System.out.println("COD PAIRING: " + roomCode[0]);
            System.out.println("IP LAN PC:   " + localIp);
            System.out.println("=================================");

            emitLanInfo(socket, roomCode[0], localIp);
        });

        socket.on("peer-joined", data -> {
            System.out.println("[PC] Telefonul a intrat în cameră pe Render!");
            if (roomCode[0] != null) {
                emitLanInfo(socket, roomCode[0], localIp);
            }
        });

        socket.connect();

        long frameId = 0;
        while (true) {
            int fps = targetFps.get();
            long sleepMs = 1000L / fps;

            if (streaming.get() && phoneAddr[0] != null) {
                String payload = "FRAME|" + (++frameId) + "|" + System.nanoTime();
                byte[] bytes = payload.getBytes(StandardCharsets.UTF_8);
                streamSocket.send(new DatagramPacket(bytes, bytes.length, phoneAddr[0], phoneStreamPort[0]));
            }
            Thread.sleep(sleepMs);
        }
    }

    private static void emitLanInfo(Socket socket, String code, String localIp) {
        try {
            JSONObject lan = new JSONObject();
            lan.put("code", code);
            lan.put("ip", localIp);
            lan.put("streamPort", STREAM_PORT);
            lan.put("controlPort", CONTROL_PORT);
            socket.emit("register-lan", lan);
        } catch (Exception ignored) {}
    }

    private static void sendUdp(DatagramSocket s, InetAddress addr, int port, String msg) throws IOException {
        byte[] b = msg.getBytes(StandardCharsets.UTF_8);
        s.send(new DatagramPacket(b, b.length, addr, port));
    }

    private static String getLocalIpv4() {
        try (DatagramSocket s = new DatagramSocket()) {
            s.connect(InetAddress.getByName("8.8.8.8"), 80);
            return s.getLocalAddress().getHostAddress();
        } catch (Exception e) {
            return "127.0.0.1";
        }
    }
}