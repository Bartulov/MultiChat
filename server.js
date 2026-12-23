const express = require('express');
const http = require('http');
const { Server } = require('socket.io');

const app = express();
const server = http.createServer(app);
const io = new Server(server, {
  cors: { origin: '*' }
});

// code -> { hostId, lan: { ip, streamPort, controlPort } | null }
const rooms = new Map();

function generateCode() {
  let code;
  do {
    code = Math.floor(100000 + Math.random() * 900000).toString();
  } while (rooms.has(code));
  return code;
}

app.get('/', (req, res) => {
  res.send('Serverul de pairing merge! 🚀');
});

io.on('connection', (socket) => {
  socket.on('create-room', () => {
    const code = generateCode();
    rooms.set(code, { hostId: socket.id, lan: null });
    socket.join(code);
    socket.data.roomCode = code;
    socket.emit('room-created', { code });
  });

  socket.on('register-lan', ({ code, ip, streamPort = 5005, controlPort = 5006 }) => {
    const room = rooms.get(code);
    if (!room || room.hostId !== socket.id) return;
    room.lan = { ip, streamPort, controlPort };
    socket.to(code).emit('lan-info', room.lan);
  });

  socket.on('join-room', ({ code }) => {
    const room = rooms.get(code);
    if (!room) {
      socket.emit('join-error', { message: 'Cod invalid sau expirat.' });
      return;
    }

    socket.join(code);
    socket.data.roomCode = code;

    socket.emit('room-joined', { code, lan: room.lan });
    io.to(room.hostId).emit('peer-joined', { peerId: socket.id });
  });

  socket.on('signal', ({ code, data }) => {
    socket.to(code).emit('signal', { from: socket.id, data });
  });

  socket.on('disconnect', () => {
    const code = socket.data.roomCode;
    if (!code) return;
    const room = rooms.get(code);
    if (room && room.hostId === socket.id) {
      rooms.delete(code);
      socket.to(code).emit('host-disconnected');
    }
  });
});

const PORT = process.env.PORT || 3000;
server.listen(PORT, () => {
  console.log(`Server pornit pe ${PORT}`);
});