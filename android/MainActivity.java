package com.example.streamclient;

import android.os.Bundle;
import android.widget.Button;
import android.widget.EditText;
import android.widget.TextView;
import androidx.appcompat.app.AppCompatActivity;

import org.json.JSONObject;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicInteger;

import io.socket.client.IO;
import io.socket.client.Socket;

public class MainActivity extends AppCompatActivity {

    private static final String RENDER_URL = "https://nume-proiect.onrender.com";
    private Socket renderSocket;
    private volatile String pcIp = null;
    private volatile int controlPort = 5006;
    private volatile int streamPort = 5005;
    private final AtomicInteger framesReceived = new AtomicInteger(0);

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        EditText codeInput = findViewById(R.id.codeInput);
        Button connectBtn = findViewById(R.id.connectBtn);
        TextView statusText = findViewById(R.id.statusText);

        connectBtn.setOnClickListener(v -> {
            String code = codeInput.getText().toString().trim();
            if (code.length() != 6) {
                statusText.setText("Bagă un cod de 6 cifre.");
                return;
            }
            connectToRender(code, statusText);
        });

        startUdpReceiver();
    }

    private void connectToRender(String code, TextView statusText) {
        try {
            if (renderSocket != null) renderSocket.disconnect();
            renderSocket = IO.socket(RENDER_URL);

            renderSocket.on(Socket.EVENT_CONNECT, args -> {
                try {
                    JSONObject payload = new JSONObject();
                    payload.put("code", code);
                    renderSocket.emit("join-room", payload);
                } catch (Exception ignored) {}
            });

            renderSocket.on("room-joined", args -> {
                JSONObject obj = (JSONObject) args[0];
                JSONObject lan = obj.optJSONObject("lan");
                if (lan != null) applyLanInfo(lan, statusText);
            });

            renderSocket.on("lan-info", args -> applyLanInfo((JSONObject) args[0], statusText));

            renderSocket.on("join-error", args -> runOnUiThread(() -> statusText.setText("Cod invalid.")));

            renderSocket.connect();
            runOnUiThread(() -> statusText.setText("Mă conectez la Render..."));
        } catch (Exception e) {
            statusText.setText("Eroare: " + e.getMessage());
        }
    }

    private void applyLanInfo(JSONObject lan, TextView statusText) {
        pcIp = lan.optString("ip", null);
        streamPort = lan.optInt("streamPort", 5005);
        controlPort = lan.optInt("controlPort", 5006);
        runOnUiThread(() -> statusText.setText("PC LAN: " + pcIp + ":" + streamPort));
        sendControl("HELLO");
        startPingLoop(statusText);
    }

    private void sendControl(String msg) {
        if (pcIp == null) return;
        new Thread(() -> {
            try (DatagramSocket ds = new DatagramSocket()) {
                byte[] b = msg.getBytes(StandardCharsets.UTF_8);
                ds.send(new DatagramPacket(b, b.length, InetAddress.getByName(pcIp), controlPort));
            } catch (Exception ignored) {}
        }).start();
    }

    private void startPingLoop(TextView statusText) {
        new Thread(() -> {
            try (DatagramSocket ds = new DatagramSocket()) {
                ds.setSoTimeout(1000);
                InetAddress addr = InetAddress.getByName(pcIp);
                while (pcIp != null) {
                    long t0 = System.nanoTime();
                    byte[] ping = ("PING:" + t0).getBytes(StandardCharsets.UTF_8);
                    ds.send(new DatagramPacket(ping, ping.length, addr, controlPort));

                    byte[] buf = new byte[256];
                    DatagramPacket resp = new DatagramPacket(buf, buf.length);
                    try {
                        ds.receive(resp);
                        String s = new String(resp.getData(), 0, resp.getLength(), StandardCharsets.UTF_8);
                        if (s.startsWith("PONG:")) {
                            double rtt = (System.nanoTime() - Long.parseLong(s.substring(5))) / 1_000_000.0;
                            int count = framesReceived.get();
                            runOnUiThread(() -> statusText.setText(
                                    String.format("LAN %s | RTT: %.1f ms | Frame-uri: %d", pcIp, rtt, count)
                            ));
                        }
                    } catch (Exception ignored) {}
                    Thread.sleep(1000);
                }
            } catch (Exception ignored) {}
        }).start();
    }

    private void startUdpReceiver() {
        new Thread(() -> {
            byte[] buf = new byte[2048];
            try (DatagramSocket ds = new DatagramSocket(streamPort)) {
                while (true) {
                    DatagramPacket pkt = new DatagramPacket(buf, buf.length);
                    ds.receive(pkt);
                    framesReceived.incrementAndGet();
                }
            } catch (Exception ignored) {}
        }).start();
    }
}