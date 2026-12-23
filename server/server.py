"""Server de semnalizare: doar face legătura între PC și telefon. Video-ul NU trece pe aici."""
import asyncio, json, os, secrets, time
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

app = FastAPI()
hosts = {}    # cod -> websocket host
viewers = {}  # cod -> websocket viewer care așteaptă răspuns
fails = []    # momentele codurilor greșite (anti ghicire)

lan = {}      # cod -> IP-ul din rețeaua locală al PC-ului (pentru telefon)

@app.get("/")
def index():
    return {"ok": True}

@app.get("/lan/{code}")
async def get_lan(code: str):
    now = time.time()
    fails[:] = [t for t in fails if now - t < 60]
    if len(fails) >= 20 or code not in lan:
        fails.append(now)
        await asyncio.sleep(1)
        return {"ip": None}
    return {"ip": lan[code]}

@app.get("/ice")
def ice():
    servers = [{"urls": "stun:stun.l.google.com:19302"}]
    if os.getenv("TURN_URL"):
        servers.append({"urls": os.environ["TURN_URL"],
                        "username": os.getenv("TURN_USER", ""),
                        "credential": os.getenv("TURN_PASS", "")})
    return servers

@app.websocket("/ws/host")
async def ws_host(ws: WebSocket):
    await ws.accept()
    code = f"{secrets.randbelow(10**8):08d}"
    while code in hosts:
        code = f"{secrets.randbelow(10**8):08d}"
    hosts[code] = ws
    try:
        await ws.send_json({"type": "code", "code": code})
        while True:
            msg = json.loads(await ws.receive_text())
            if msg.get("type") == "lan":
                lan[code] = str(msg["ip"])
            if msg.get("type") in ("answer", "reject") and code in viewers:
                await viewers[code].send_json(msg)
    except WebSocketDisconnect:
        pass
    finally:
        hosts.pop(code, None)
        lan.pop(code, None)

@app.websocket("/ws/view/{code}")
async def ws_view(ws: WebSocket, code: str):
    await ws.accept()
    now = time.time()
    fails[:] = [t for t in fails if now - t < 60]
    if len(fails) >= 20:
        return await ws.close(4429)
    if code not in hosts or code in viewers:
        fails.append(now)
        await asyncio.sleep(1)
        await ws.send_json({"type": "reject", "reason": "Cod greșit sau PC ocupat"})
        return await ws.close()
    viewers[code] = ws
    try:
        offer = await ws.receive_json()
        if offer.get("type") == "offer":
            await hosts[code].send_json(offer)
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, KeyError):
        pass
    finally:
        viewers.pop(code, None)
