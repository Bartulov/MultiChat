// Doar face legătura între telefon și PC. Video merge direct între ele (WebRTC).
const express = require('express'), http = require('http'), { WebSocketServer } = require('ws');
const app = express(); app.use(express.static('public'));
const server = http.createServer(app);
const camere = new Map();
new WebSocketServer({ server, maxPayload: 100000 }).on('connection', ws => {
  let cod, rol;
  const celalalt = () => camere.get(cod)?.[rol === 'pc' ? 'phone' : 'pc'];
  ws.on('message', d => {
    let m; try { m = JSON.parse(d); } catch { return; }
    if (m.type === 'join' && !cod) {
      if (!/^[A-Z2-9]{8}$/.test(m.code) || !['pc','phone'].includes(m.role)) return ws.close();
      let c = camere.get(m.code);
      if (m.role === 'phone' && !c) camere.set(m.code, c = {});
      if (!c || c[m.role]) { ws.send('{"type":"error","text":"Cod greșit sau folosit"}'); return ws.close(); }
      cod = m.code; rol = m.role; c[rol] = ws;
      if (c.pc && c.phone) c.phone.send('{"type":"ready"}');
    } else if (cod && (m.type === 'offer' || m.type === 'answer')) celalalt()?.send(JSON.stringify(m));
  });
  ws.on('close', () => {
    if (!cod) return;
    celalalt()?.close();
    camere.delete(cod);
  });
});
server.listen(process.env.PORT || 3000);
