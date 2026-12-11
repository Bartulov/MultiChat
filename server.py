import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

# Baza de date cu conturi. ATENȚIE: pe Render gratuit discul se șterge la fiecare
# restart/redeploy, deci conturile se pierd. Vezi nota despre baza de date permanentă.
DB_PATH = os.environ.get("DB_PATH", "users.db")

NAME_RE = re.compile(r"^[\w.\-]{3,20}$")  # litere (și diacritice), cifre, _ . -
MIN_PASSWORD = 6
MAX_PASSWORD = 100
MAX_TEXT = 1000
MAX_AVATAR_B64 = 350_000
MAX_ATTACHMENT_B64 = 2_600_000

app = FastAPI()
clients = {}   # websocket -> nume
tokens = {}    # token -> nume (se pierd la restart; clientul se loghează din nou)
failed = {}    # nume -> (număr încercări greșite, momentul primei încercări)


# ---------- baza de date ----------

def db():
    return sqlite3.connect(DB_PATH)


def init_db():
    with closing(db()) as conn, conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                name_lower TEXT NOT NULL UNIQUE,
                salt BLOB NOT NULL,
                pw_hash BLOB NOT NULL,
                created REAL NOT NULL
            )"""
        )


init_db()


def hash_password(password, salt):
    # scrypt e inclus în Python; parola nu se salvează niciodată în clar
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)


def clean_name(raw):
    name = raw.strip()
    if not NAME_RE.match(name):
        raise HTTPException(400, "Numele trebuie să aibă 3–20 de caractere: litere, cifre, _ . - (fără spații).")
    return name


def new_token(name):
    token = secrets.token_urlsafe(32)
    tokens[token] = name
    return token


# ---------- protecție împotriva ghicirii parolei ----------

def check_throttle(key):
    if key not in failed:
        return
    count, start = failed[key]
    if time.time() - start > 60:
        failed.pop(key, None)
    elif count >= 5:
        raise HTTPException(429, "Prea multe încercări greșite. Așteaptă un minut.")


def record_fail(key):
    count, start = failed.get(key, (0, time.time()))
    if time.time() - start > 60:
        count, start = 0, time.time()
    failed[key] = (count + 1, start)


# ---------- conturi ----------

class Credentials(BaseModel):
    name: str
    password: str


@app.get("/")
async def home():
    return {"status": "ok", "online": len(clients)}


@app.get("/check")
def check_name(name: str):
    """Clientul întreabă dacă un nume e liber, înainte să creeze contul."""
    name = name.strip()
    if not NAME_RE.match(name):
        return {"valid": False, "taken": False}
    with closing(db()) as conn:
        row = conn.execute("SELECT 1 FROM users WHERE name_lower = ?", (name.casefold(),)).fetchone()
    return {"valid": True, "taken": row is not None}


@app.post("/register")
def register(creds: Credentials):
    name = clean_name(creds.name)
    if not MIN_PASSWORD <= len(creds.password) <= MAX_PASSWORD:
        raise HTTPException(400, f"Parola trebuie să aibă între {MIN_PASSWORD} și {MAX_PASSWORD} caractere.")
    salt = os.urandom(16)
    pw_hash = hash_password(creds.password, salt)
    try:
        with closing(db()) as conn, conn:
            conn.execute(
                "INSERT INTO users (name, name_lower, salt, pw_hash, created) VALUES (?, ?, ?, ?, ?)",
                (name, name.casefold(), salt, pw_hash, time.time()),
            )
    except sqlite3.IntegrityError:
        # UNIQUE pe name_lower: nu pot exista "Ana" și "ana"
        raise HTTPException(409, "Numele este deja folosit.")
    return {"name": name, "token": new_token(name)}


@app.post("/login")
def login(creds: Credentials):
    key = creds.name.strip().casefold()
    check_throttle(key)
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT name, salt, pw_hash FROM users WHERE name_lower = ?", (key,)
        ).fetchone()
    # calculăm hash-ul și dacă utilizatorul nu există, ca să nu se vadă diferența de timp
    salt = row[1] if row else b"\x00" * 16
    candidate = hash_password(creds.password[:MAX_PASSWORD], salt)
    if row is None or not hmac.compare_digest(candidate, row[2]):
        record_fail(key)
        raise HTTPException(401, "Nume sau parolă greșită.")
    failed.pop(key, None)
    return {"name": row[0], "token": new_token(row[0])}


def sanitize_attachment(raw_att):
    if not isinstance(raw_att, dict):
        return None
    data_b64 = raw_att.get("data_b64")
    if not isinstance(data_b64, str) or not data_b64.strip():
        return None
    clean_b64 = data_b64.strip()
    if len(clean_b64) > MAX_ATTACHMENT_B64:
        return None
    kind = raw_att.get("kind")
    if kind not in ("image", "gif"):
        kind = "image"
    att_name = raw_att.get("name")
    if not isinstance(att_name, str):
        att_name = ""
    else:
        att_name = att_name.strip()[:120]
    return {
        "kind": kind,
        "name": att_name,
        "data_b64": clean_b64,
    }


# ---------- chat ----------

async def broadcast(message, exclude):
    async def send(client):
        try:
            await client.send_text(message)
        except Exception:
            clients.pop(client, None)

    targets = [c for c in list(clients) if c is not exclude]
    await asyncio.gather(*(send(c) for c in targets))


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, token: str = ""):
    name = tokens.get(token)
    if name is None:
        await websocket.close(code=1008)  # fără cont autentificat nu se intră
        return
    await websocket.accept()
    clients[websocket] = name
    print(f"{name} s-a conectat. Conectați: {len(clients)}")
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            raw_text = data.get("text")
            text = raw_text.strip()[:MAX_TEXT] if isinstance(raw_text, str) else ""
            attachment = sanitize_attachment(data.get("attachment"))
            # Permite mesaje doar cu poză (fără text) sau doar cu text
            if not text and not attachment:
                continue
            time_str = data.get("time")
            if not isinstance(time_str, str) or len(time_str) > 8:
                time_str = ""
            display_name = data.get("display_name")
            if not isinstance(display_name, str) or not display_name.strip():
                display_name = name
            else:
                display_name = display_name.strip()[:32]
            avatar_b64 = data.get("avatar_b64")
            if not isinstance(avatar_b64, str) or not avatar_b64.strip() or len(avatar_b64) > MAX_AVATAR_B64:
                avatar_b64 = None
            else:
                avatar_b64 = avatar_b64.strip()
            # numele vine din cont, nu din mesaj, deci nu poate fi falsificat
            payload_out = {
                "name": name,
                "display_name": display_name,
                "text": text,
                "time": time_str,
                "avatar_b64": avatar_b64,
            }
            if attachment is not None:
                payload_out["attachment"] = attachment
            message = json.dumps(payload_out, ensure_ascii=False)
            await broadcast(message, exclude=websocket)
    except WebSocketDisconnect:
        pass
    finally:
        clients.pop(websocket, None)
        print(f"{name} s-a deconectat. Conectați: {len(clients)}")
