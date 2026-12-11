from fastapi import FastAPI, WebSocket, WebSocketDisconnect

app = FastAPI()
clients = set()


@app.get("/")
async def home():
    # pagină simplă ca să vezi în browser că serverul e pornit
    return {"status": "ok", "online": len(clients)}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    clients.add(websocket)
    print(f"Client nou. Conectați: {len(clients)}")
    try:
        while True:
            message = await websocket.receive_text()
            print(f"Mesaj primit: {message}")
            for client in list(clients):
                if client is websocket:
                    continue  # expeditorul nu primește propriul mesaj
                try:
                    await client.send_text(message)
                except Exception:
                    clients.discard(client)
    except WebSocketDisconnect:
        pass
    finally:
        clients.discard(websocket)
        print(f"Client deconectat. Conectați: {len(clients)}")