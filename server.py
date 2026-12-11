import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import closing
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

# Baza de date SQLite. Pe Render gratuit, setarea DB_PATH pe un disc persistent
# (ex. /var/data/users.db) păstrează datele între restart/redeploy; dacă nu există
# disc persistent, folosim users.db local.
DB_PATH = os.environ.get("DB_PATH", "users.db")

NAME_RE = re.compile(r"^[\w.\-]{3,20}$")  # litere (și diacritice), cifre, _ . -
ROOM_CODE_RE = re.compile(r"^[A-Z0-9\-]{4,20}$")
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

MIN_PASSWORD = 6
MAX_PASSWORD = 100
MAX_TEXT = 2000
MAX_DISPLAY_NAME = 32
MAX_STATUS_NOTE = 120
MAX_BIO = 300
MAX_AVATAR_B64 = 450_000
MAX_BANNER_B64 = 2_400_000
MAX_ATTACHMENT_B64 = 2_800_000
MAX_HISTORY_PER_ROOM = 300

DEFAULT_BANNER_COLOR = "#1f2430"
ALLOWED_GRADIENT_MODES = {"none", "static", "animated"}
ALLOWED_GRADIENT_EFFECTS = {"smooth", "pulse", "wave", "aurora"}

app = FastAPI(title="MultiChat Realtime Server", version="2.0.0")

# Conexiuni active: websocket -> {"name": str, "session_id": str, "rooms": set[str], "connected_at": float}
clients: Dict[WebSocket, Dict[str, Any]] = {}
# Token-uri valide: token -> {"name": str, "created": float}
tokens: Dict[str, Dict[str, Any]] = {}
# Throttle autenticare: key_lower -> (count, first_fail_ts)
failed_logins: Dict[str, tuple[int, float]] = {}
# Lock pentru sincronizare sigură în asyncio
state_lock = asyncio.Lock()


# ---------- Baza de date ----------

def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def init_db() -> None:
    db_dir = os.path.dirname(os.path.abspath(DB_PATH))
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    with closing(db()) as conn, conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                name_lower TEXT NOT NULL UNIQUE,
                salt BLOB NOT NULL,
                pw_hash BLOB NOT NULL,
                created REAL NOT NULL,
                display_name TEXT NOT NULL DEFAULT '',
                status_note TEXT NOT NULL DEFAULT 'Available',
                bio TEXT NOT NULL DEFAULT '',
                avatar_color TEXT NOT NULL DEFAULT '#5e6ad2',
                avatar_b64 TEXT,
                banner_color TEXT NOT NULL DEFAULT '#1f2430',
                banner_kind TEXT NOT NULL DEFAULT 'color',
                banner_b64 TEXT,
                gradient_mode TEXT NOT NULL DEFAULT 'none',
                gradient_effect TEXT NOT NULL DEFAULT 'smooth',
                gradient_colors_json TEXT NOT NULL DEFAULT '["#5e6ad2","#0ea5e9"]',
                updated_at REAL NOT NULL DEFAULT 0
            )"""
        )
        # Migrări automate dacă baza de date exista deja dintr-o versiune anterioară
        _ensure_column(conn, "users", "display_name", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "users", "status_note", "TEXT NOT NULL DEFAULT 'Available'")
        _ensure_column(conn, "users", "bio", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "users", "avatar_color", "TEXT NOT NULL DEFAULT '#5e6ad2'")
        _ensure_column(conn, "users", "avatar_b64", "TEXT")
        _ensure_column(conn, "users", "banner_color", "TEXT NOT NULL DEFAULT '#1f2430'")
        _ensure_column(conn, "users", "banner_kind", "TEXT NOT NULL DEFAULT 'color'")
        _ensure_column(conn, "users", "banner_b64", "TEXT")
        _ensure_column(conn, "users", "gradient_mode", "TEXT NOT NULL DEFAULT 'none'")
        _ensure_column(conn, "users", "gradient_effect", "TEXT NOT NULL DEFAULT 'smooth'")
        _ensure_column(conn, "users", "gradient_colors_json", "TEXT NOT NULL DEFAULT '[\"#5e6ad2\",\"#0ea5e9\"]'")
        _ensure_column(conn, "users", "updated_at", "REAL NOT NULL DEFAULT 0")

        conn.execute(
            """CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                room_code TEXT NOT NULL,
                sender_name TEXT NOT NULL,
                sender_lower TEXT NOT NULL,
                display_name TEXT NOT NULL,
                text TEXT NOT NULL,
                time_str TEXT NOT NULL,
                created_at REAL NOT NULL,
                edited_at REAL,
                attachment_json TEXT,
                mentions_json TEXT NOT NULL DEFAULT '[]',
                deleted INTEGER NOT NULL DEFAULT 0,
                deleted_by TEXT
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_room_time ON messages(room_code, created_at)")


init_db()


# ---------- Utilitare securitate și validare ----------

def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)


def clean_name(raw: str) -> str:
    name = (raw or "").strip()
    if not NAME_RE.match(name):
        raise HTTPException(
            400,
            "Numele trebuie să aibă 3–20 de caractere: litere, cifre, _ . - (fără spații).",
        )
    return name


def new_token(name: str) -> str:
    token = secrets.token_urlsafe(32)
    tokens[token] = {"name": name, "created": time.time()}
    return token


def resolve_token(token: Optional[str]) -> Optional[str]:
    if not token or not isinstance(token, str):
        return None
    entry = tokens.get(token.strip())
    if not entry:
        return None
    return entry["name"]


def check_throttle(key: str) -> None:
    if key not in failed_logins:
        return
    count, start = failed_logins[key]
    if time.time() - start > 60:
        failed_logins.pop(key, None)
    elif count >= 5:
        raise HTTPException(429, "Prea multe încercări greșite. Așteaptă un minut.")


def record_fail(key: str) -> None:
    count, start = failed_logins.get(key, (0, time.time()))
    if time.time() - start > 60:
        count, start = 0, time.time()
    failed_logins[key] = (count + 1, start)


def _strip_data_uri(b64_str: str) -> str:
    s = b64_str.strip()
    if s.startswith("data:") and ";base64," in s:
        s = s.split(";base64,", 1)[1].strip()
    return s


def sanitize_media_b64(raw_b64: Any, max_len: int) -> Optional[str]:
    if not isinstance(raw_b64, str) or not raw_b64.strip():
        return None
    clean = _strip_data_uri(raw_b64)
    if len(clean) > max_len:
        return None
    try:
        decoded = base64.b64decode(clean, validate=False)
    except Exception:
        return None
    if not decoded:
        return None
    return clean


def sanitize_hex_color(raw_color: Any, fallback: str) -> str:
    if isinstance(raw_color, str) and HEX_COLOR_RE.match(raw_color.strip()):
        return raw_color.strip().lower()
    return fallback


def sanitize_gradient_colors(raw_colors: Any) -> List[str]:
    defaults = ["#5e6ad2", "#0ea5e9", "#a855f7"]
    if not isinstance(raw_colors, list):
        return defaults
    cleaned: List[str] = []
    for item in raw_colors[:6]:
        if isinstance(item, str) and HEX_COLOR_RE.match(item.strip()):
            cleaned.append(item.strip().lower())
    return cleaned if len(cleaned) >= 2 else defaults


def sanitize_attachment(raw_att: Any) -> Optional[Dict[str, str]]:
    if not isinstance(raw_att, dict):
        return None
    clean_b64 = sanitize_media_b64(raw_att.get("data_b64"), MAX_ATTACHMENT_B64)
    if not clean_b64:
        return None
    kind = raw_att.get("kind")
    if kind not in ("image", "gif"):
        kind = "image"
    att_name = raw_att.get("name")
    clean_name_str = att_name.strip()[:120] if isinstance(att_name, str) else ""
    return {
        "kind": kind,
        "name": clean_name_str,
        "data_b64": clean_b64,
    }


def extract_room_and_text(raw_text: str) -> tuple[str, str]:
    room_code = "GLOBAL-0001"
    clean_text = raw_text
    match = re.match(r"^\[ROOM:([A-Z0-9\-]{4,20})\]\s*(.*)$", raw_text, re.DOTALL)
    if match:
        room_code = match.group(1).upper()
        clean_text = match.group(2)
    return room_code, clean_text


def extract_mentions(text: str) -> List[str]:
    if not text:
        return []
    found: List[str] = []
    seen = set()
    for m in re.finditer(r"(?<![\w.\-])@([\w.\-]{3,20})", text):
        uname = m.group(1)
        low = uname.casefold()
        if low not in seen:
            seen.add(low)
            found.append(uname)
    return found


def _row_to_profile(row: sqlite3.Row) -> Dict[str, Any]:
    try:
        grad_colors = json.loads(row["gradient_colors_json"] or "[]")
    except Exception:
        grad_colors = ["#5e6ad2", "#0ea5e9"]
    grad_colors = sanitize_gradient_colors(grad_colors)

    g_mode = row["gradient_mode"] if row["gradient_mode"] in ALLOWED_GRADIENT_MODES else "none"
    g_effect = row["gradient_effect"] if row["gradient_effect"] in ALLOWED_GRADIENT_EFFECTS else "smooth"
    b_kind = row["banner_kind"] if row["banner_kind"] in ("color", "image", "gif") else "color"
    disp = (row["display_name"] or "").strip() or row["name"]

    return {
        "username": row["name"],
        "display_name": disp,
        "status_note": row["status_note"] if row["status_note"] is not None else "Available",
        "bio": row["bio"] if row["bio"] is not None else "",
        "avatar_color": sanitize_hex_color(row["avatar_color"], "#5e6ad2"),
        "avatar_b64": row["avatar_b64"],
        "banner_color": sanitize_hex_color(row["banner_color"], DEFAULT_BANNER_COLOR),
        "banner_kind": b_kind,
        "banner_b64": row["banner_b64"],
        "gradient": {
            "mode": g_mode,
            "effect": g_effect,
            "colors": grad_colors,
        },
        "updated_at": row["updated_at"] or 0,
    }


def get_user_profile(username: str) -> Optional[Dict[str, Any]]:
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE name_lower = ?",
            ((username or "").strip().casefold(),),
        ).fetchone()
    if not row:
        return None
    return _row_to_profile(row)


def _message_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    deleted = bool(row["deleted"])
    att = None
    if not deleted and row["attachment_json"]:
        try:
            att = json.loads(row["attachment_json"])
        except Exception:
            att = None
    try:
        mentions = json.loads(row["mentions_json"] or "[]")
    except Exception:
        mentions = []
    if not isinstance(mentions, list):
        mentions = []

    return {
        "id": row["id"],
        "room_code": row["room_code"],
        "name": row["sender_name"],
        "username": row["sender_name"],
        "display_name": row["display_name"],
        "text": "" if deleted else row["text"],
        "time": row["time_str"],
        "created_at": row["created_at"],
        "edited_at": row["edited_at"],
        "attachment": att,
        "mentions": mentions,
        "deleted": deleted,
        "deleted_by": row["deleted_by"],
    }


def _prune_room_history(conn: sqlite3.Connection, room_code: str) -> None:
    count_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM messages WHERE room_code = ?",
        (room_code,),
    ).fetchone()
    total = int(count_row["cnt"]) if count_row else 0
    if total > MAX_HISTORY_PER_ROOM:
        excess = total - MAX_HISTORY_PER_ROOM
        conn.execute(
            """DELETE FROM messages
               WHERE id IN (
                   SELECT id FROM messages
                   WHERE room_code = ?
                   ORDER BY created_at ASC, rowid ASC
                   LIMIT ?
               )""",
            (room_code, excess),
        )


# ---------- Modele Pydantic ----------

class Credentials(BaseModel):
    name: str
    password: str


class ProfileUpdatePayload(BaseModel):
    token: str
    display_name: Optional[str] = None
    status_note: Optional[str] = None
    bio: Optional[str] = None
    avatar_color: Optional[str] = None
    avatar_b64: Optional[str] = None
    clear_avatar: bool = False
    banner_color: Optional[str] = None
    banner_kind: Optional[str] = None
    banner_b64: Optional[str] = None
    clear_banner: bool = False
    gradient_mode: Optional[str] = None
    gradient_effect: Optional[str] = None
    gradient_colors: Optional[List[str]] = None


class DeleteMessagePayload(BaseModel):
    token: str
    message_id: str
    room_code: Optional[str] = None


class PingPayload(BaseModel):
    token: str
    room_code: str = "GLOBAL-0001"
    target_username: Optional[str] = None
    note: Optional[str] = None


# ---------- Broadcast & Notificări WebSocket ----------

async def _send_safe(ws: WebSocket, payload: Dict[str, Any]) -> bool:
    try:
        await ws.send_text(json.dumps(payload, ensure_ascii=False))
        return True
    except Exception:
        return False


async def broadcast_all(payload: Dict[str, Any], exclude: Optional[WebSocket] = None) -> None:
    async with state_lock:
        targets = [ws for ws in list(clients.keys()) if ws is not exclude]
    stale: List[WebSocket] = []
    for ws in targets:
        ok = await _send_safe(ws, payload)
        if not ok:
            stale.append(ws)
    if stale:
        async with state_lock:
            for ws in stale:
                clients.pop(ws, None)


async def send_to_user(target_username: str, payload: Dict[str, Any]) -> int:
    low = (target_username or "").strip().casefold()
    if not low:
        return 0
    async with state_lock:
        targets = [
            ws for ws, meta in clients.items()
            if str(meta.get("name", "")).casefold() == low
        ]
    sent = 0
    stale: List[WebSocket] = []
    for ws in targets:
        if await _send_safe(ws, payload):
            sent += 1
        else:
            stale.append(ws)
    if stale:
        async with state_lock:
            for ws in stale:
                clients.pop(ws, None)
    return sent


async def _online_usernames_snapshot() -> List[str]:
    async with state_lock:
        unique = {}
        for meta in clients.values():
            uname = str(meta.get("name") or "")
            if uname:
                unique[uname.casefold()] = uname
        return sorted(unique.values(), key=lambda s: s.casefold())


async def _broadcast_presence() -> None:
    online_users = await _online_usernames_snapshot()
    await broadcast_all({
        "type": "presence_update",
        "online_count": len(online_users),
        "online_users": online_users,
    })


# ---------- Endpoint-uri HTTP ----------

@app.get("/")
async def home():
    online_users = await _online_usernames_snapshot()
    return {
        "status": "ok",
        "version": "2.0.0",
        "online": len(online_users),
        "active_sockets": len(clients),
        "online_users": online_users,
    }


@app.get("/health")
async def health():
    return {"status": "healthy", "timestamp": time.time()}


@app.get("/check")
def check_name(name: str):
    """Verifică dacă un nume de utilizator este valid și deja înregistrat."""
    clean = (name or "").strip()
    if not NAME_RE.match(clean):
        return {"valid": False, "taken": False}
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT 1 FROM users WHERE name_lower = ?",
            (clean.casefold(),),
        ).fetchone()
    return {"valid": True, "taken": row is not None}


@app.post("/register")
async def register(creds: Credentials):
    name = clean_name(creds.name)
    if not MIN_PASSWORD <= len(creds.password) <= MAX_PASSWORD:
        raise HTTPException(
            400,
            f"Parola trebuie să aibă între {MIN_PASSWORD} și {MAX_PASSWORD} caractere.",
        )
    salt = os.urandom(16)
    pw_hash = hash_password(creds.password, salt)
    now = time.time()
    default_color = "#5e6ad2"
    try:
        with closing(db()) as conn, conn:
            conn.execute(
                """INSERT INTO users (
                    name, name_lower, salt, pw_hash, created,
                    display_name, status_note, bio, avatar_color,
                    banner_color, banner_kind, gradient_mode, gradient_effect,
                    gradient_colors_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'Available', '', ?, ?, 'color', 'none', 'smooth', ?, ?)""",
                (
                    name,
                    name.casefold(),
                    salt,
                    pw_hash,
                    now,
                    name,
                    default_color,
                    DEFAULT_BANNER_COLOR,
                    json.dumps([default_color, "#0ea5e9"]),
                    now,
                ),
            )
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Numele este deja folosit.")

    token = new_token(name)
    profile = get_user_profile(name)
    return {"name": name, "token": token, "profile": profile}


@app.post("/login")
def login(creds: Credentials):
    key = (creds.name or "").strip().casefold()
    check_throttle(key)
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE name_lower = ?",
            (key,),
        ).fetchone()
    salt = row["salt"] if row else b"\x00" * 16
    candidate = hash_password((creds.password or "")[:MAX_PASSWORD], salt)
    if row is None or not hmac.compare_digest(candidate, row["pw_hash"]):
        record_fail(key)
        raise HTTPException(401, "Nume sau parolă greșită.")
    failed_logins.pop(key, None)
    token = new_token(row["name"])
    return {"name": row["name"], "token": token, "profile": _row_to_profile(row)}


@app.get("/profile/{username}")
def read_profile(username: str):
    """Returnează profilul complet al unui utilizator (avatar, banner, gradient, bio, status)."""
    profile = get_user_profile(username)
    if not profile:
        raise HTTPException(404, "Utilizatorul nu a fost găsit.")
    return {"profile": profile}


@app.post("/profile/update")
async def update_profile(payload: ProfileUpdatePayload):
    """Actualizează profilul (nume afișat, status, bio, avatar, banner culoare/imagine/GIF, gradient)."""
    username = resolve_token(payload.token)
    if not username:
        raise HTTPException(401, "Token invalid sau expirat. Reconectează-te.")

    current = get_user_profile(username)
    if not current:
        raise HTTPException(404, "Contul nu există.")

    disp = current["display_name"]
    if payload.display_name is not None:
        cleaned_disp = payload.display_name.strip()[:MAX_DISPLAY_NAME]
        disp = cleaned_disp if cleaned_disp else username

    status_note = current["status_note"]
    if payload.status_note is not None:
        status_note = payload.status_note.strip()[:MAX_STATUS_NOTE]

    bio = current["bio"]
    if payload.bio is not None:
        bio = payload.bio.strip()[:MAX_BIO]

    avatar_color = current["avatar_color"]
    if payload.avatar_color is not None:
        avatar_color = sanitize_hex_color(payload.avatar_color, avatar_color)

    avatar_b64 = current["avatar_b64"]
    if payload.clear_avatar:
        avatar_b64 = None
    elif payload.avatar_b64 is not None:
        san_av = sanitize_media_b64(payload.avatar_b64, MAX_AVATAR_B64)
        if payload.avatar_b64.strip() and not san_av:
            raise HTTPException(400, "Imaginea de avatar este invalidă sau prea mare.")
        avatar_b64 = san_av

    banner_color = current["banner_color"]
    if payload.banner_color is not None:
        banner_color = sanitize_hex_color(payload.banner_color, DEFAULT_BANNER_COLOR)

    banner_b64 = current["banner_b64"]
    banner_kind = current["banner_kind"]
    if payload.clear_banner:
        banner_b64 = None
        banner_kind = "color"
    else:
        if payload.banner_b64 is not None:
            san_ban = sanitize_media_b64(payload.banner_b64, MAX_BANNER_B64)
            if payload.banner_b64.strip() and not san_ban:
                raise HTTPException(400, "Banner-ul (imagine/GIF) este invalid sau prea mare.")
            banner_b64 = san_ban
            if san_ban and payload.banner_kind in ("image", "gif"):
                banner_kind = payload.banner_kind
            elif san_ban:
                banner_kind = "image"
            elif not san_ban:
                banner_kind = "color"
        if payload.banner_kind in ("color", "image", "gif"):
            if payload.banner_kind == "color":
                banner_kind = "color"
            elif banner_b64:
                banner_kind = payload.banner_kind

    grad_mode = current["gradient"]["mode"]
    if payload.gradient_mode is not None:
        if payload.gradient_mode not in ALLOWED_GRADIENT_MODES:
            raise HTTPException(400, "Mod de gradient invalid.")
        grad_mode = payload.gradient_mode

    grad_effect = current["gradient"]["effect"]
    if payload.gradient_effect is not None:
        if payload.gradient_effect not in ALLOWED_GRADIENT_EFFECTS:
            raise HTTPException(400, "Efect de gradient invalid.")
        grad_effect = payload.gradient_effect

    grad_colors = current["gradient"]["colors"]
    if payload.gradient_colors is not None:
        grad_colors = sanitize_gradient_colors(payload.gradient_colors)

    now = time.time()
    with closing(db()) as conn, conn:
        conn.execute(
            """UPDATE users SET
                display_name = ?,
                status_note = ?,
                bio = ?,
                avatar_color = ?,
                avatar_b64 = ?,
                banner_color = ?,
                banner_kind = ?,
                banner_b64 = ?,
                gradient_mode = ?,
                gradient_effect = ?,
                gradient_colors_json = ?,
                updated_at = ?
            WHERE name_lower = ?""",
            (
                disp,
                status_note,
                bio,
                avatar_color,
                avatar_b64,
                banner_color,
                banner_kind,
                banner_b64,
                grad_mode,
                grad_effect,
                json.dumps(grad_colors),
                now,
                username.casefold(),
            ),
        )

    updated_profile = get_user_profile(username)
    await broadcast_all({
        "type": "profile_updated",
        "username": username,
        "profile": updated_profile,
    })
    return {"status": "ok", "profile": updated_profile}


@app.get("/messages/{room_code}")
def get_room_messages(
    room_code: str,
    limit: int = Query(default=100, ge=1, le=MAX_HISTORY_PER_ROOM),
    include_deleted: bool = Query(default=True),
):
    """Returnează istoricul mesajelor dintr-o cameră, inclusiv statusul mesajelor șterse."""
    code = (room_code or "").strip().upper()
    if not ROOM_CODE_RE.match(code):
        raise HTTPException(400, "Cod de cameră invalid.")
    with closing(db()) as conn:
        if include_deleted:
            rows = conn.execute(
                """SELECT * FROM messages
                   WHERE room_code = ?
                   ORDER BY created_at DESC, rowid DESC
                   LIMIT ?""",
                (code, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM messages
                   WHERE room_code = ? AND deleted = 0
                   ORDER BY created_at DESC, rowid DESC
                   LIMIT ?""",
                (code, limit),
            ).fetchall()
    items = [_message_row_to_dict(r) for r in reversed(rows)]
    return {"room_code": code, "messages": items}


@app.post("/messages/delete")
async def delete_message_http(payload: DeleteMessagePayload):
    """Șterge un mesaj după ID și anunță toți clienții conectați în timp real."""
    username = resolve_token(payload.token)
    if not username:
        raise HTTPException(401, "Token invalid sau expirat.")
    msg_id = (payload.message_id or "").strip()
    if not msg_id:
        raise HTTPException(400, "Lipsește message_id.")

    with closing(db()) as conn, conn:
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Mesajul nu a fost găsit.")
        if row["sender_lower"] != username.casefold():
            raise HTTPException(403, "Poți șterge doar propriile mesaje.")
        now = time.time()
        conn.execute(
            """UPDATE messages
               SET deleted = 1, deleted_by = ?, text = '', attachment_json = NULL, edited_at = ?
               WHERE id = ?""",
            (username, now, msg_id),
        )
        room_code = row["room_code"]

    event = {
        "type": "message_deleted",
        "message_id": msg_id,
        "room_code": room_code,
        "deleted_by": username,
        "deleted_at": now,
    }
    await broadcast_all(event)
    return {"status": "ok", **event}


@app.post("/ping")
async def send_ping_http(payload: PingPayload):
    """Trimite un ping într-o cameră sau către un anumit utilizator."""
    username = resolve_token(payload.token)
    if not username:
        raise HTTPException(401, "Token invalid sau expirat.")
    room_code = (payload.room_code or "GLOBAL-0001").strip().upper()
    if not ROOM_CODE_RE.match(room_code):
        room_code = "GLOBAL-0001"
    note = (payload.note or "").strip()[:200]
    target = (payload.target_username or "").strip() or None
    now = time.time()
    time_str = time.strftime("%H:%M", time.localtime(now))
    prof = get_user_profile(username)
    disp = prof["display_name"] if prof else username

    ping_event = {
        "type": "ping",
        "ping_id": uuid.uuid4().hex[:12],
        "room_code": room_code,
        "from_user": username,
        "from_display_name": disp,
        "target_username": target,
        "note": note,
        "time": time_str,
        "created_at": now,
    }
    if target:
        delivered = await send_to_user(target, ping_event)
    else:
        await broadcast_all(ping_event)
        delivered = len(clients)
    return {"status": "ok", "delivered_sockets": delivered, "ping": ping_event}


# ---------- WebSocket Realtime ----------



def _resolve_message_for_delete(
    conn: sqlite3.Connection,
    clean_id: str,
    sender_name: str,
    fallback_room: str,
    text_hint: str = "",
    time_hint: str = "",
):
    """Caută mesajul în SQLite după ID; dacă e un mesaj vechi fără ID sincronizat, încearcă fallback după conținut/expeditor."""
    row = conn.execute("SELECT * FROM messages WHERE id = ?", (clean_id,)).fetchone()
    if row:
        return row, False

    room_code = (fallback_room or "GLOBAL-0001").strip().upper()
    clean_hint = (text_hint or "").strip()
    clean_time = (time_hint or "").strip()

    if clean_hint:
        # Caută mesaje trimise de același expeditor în cameră (sau oriunde dacă room_code e fallback)
        if clean_time:
            candidates = conn.execute(
                """SELECT * FROM messages
                   WHERE sender_lower = ? AND deleted = 0 AND text = ? AND time_str = ?
                   ORDER BY created_at DESC, rowid DESC LIMIT 5""",
                (sender_name.casefold(), clean_hint, clean_time),
            ).fetchall()
        else:
            candidates = conn.execute(
                """SELECT * FROM messages
                   WHERE sender_lower = ? AND deleted = 0 AND text = ?
                   ORDER BY created_at DESC, rowid DESC LIMIT 5""",
                (sender_name.casefold(), clean_hint),
            ).fetchall()

        for cand in candidates:
            if room_code in ("", "GLOBAL-0001") or cand["room_code"] == room_code:
                return cand, True
        if candidates:
            return candidates[0], True

    return None, False

async def _handle_delete_message(
    websocket: WebSocket,
    sender_name: str,
    msg_id: str,
    fallback_room: str,
    text_hint: str = "",
    time_hint: str = "",
) -> None:
    clean_id = (msg_id or "").strip()
    room_code = (fallback_room or "GLOBAL-0001").strip().upper()
    now = time.time()
    found = False
    authorized = False
    matched_by_fallback = False
    resolved_id = clean_id or uuid.uuid4().hex[:14]

    with closing(db()) as conn, conn:
        row, matched_by_fallback = _resolve_message_for_delete(
            conn=conn,
            clean_id=clean_id,
            sender_name=sender_name,
            fallback_room=room_code,
            text_hint=text_hint,
            time_hint=time_hint,
        )
        if row:
            found = True
            resolved_id = row["id"]
            room_code = row["room_code"]
            if row["sender_lower"] == sender_name.casefold():
                authorized = True
                conn.execute(
                    """UPDATE messages
                       SET deleted = 1, deleted_by = ?, text = '', attachment_json = NULL, edited_at = ?
                       WHERE id = ?""",
                    (sender_name, now, resolved_id),
                )

    if not found:
        if not clean_id and not (text_hint or "").strip():
            return
        # Chiar dacă mesajul era doar local/efemer sau dinainte de sincronizare, transmitem evenimentul către clienți
        event_payload = {
            "type": "message_deleted",
            "message_id": resolved_id,
            "room_code": room_code,
            "deleted_by": sender_name,
            "deleted_at": now,
        }
        if clean_id:
            event_payload["requested_id"] = clean_id
        if (text_hint or "").strip():
            event_payload["text"] = text_hint.strip()
        if (time_hint or "").strip():
            event_payload["time"] = time_hint.strip()
        await broadcast_all(event_payload)
        return

    if not authorized:
        await _send_safe(websocket, {
            "type": "error",
            "code": "FORBIDDEN_DELETE",
            "message": "Poți șterge doar propriile mesaje.",
        })
        return

    event_payload = {
        "type": "message_deleted",
        "message_id": resolved_id,
        "room_code": room_code,
        "deleted_by": sender_name,
        "deleted_at": now,
    }
    if clean_id and clean_id != resolved_id:
        event_payload["requested_id"] = clean_id
    if matched_by_fallback and (text_hint or "").strip():
        event_payload["text"] = text_hint.strip()
    if (time_hint or "").strip():
        event_payload["time"] = time_hint.strip()

    await broadcast_all(event_payload)


async def _handle_ping_event(
    websocket: WebSocket,
    sender_name: str,
    data: Dict[str, Any],
) -> None:
    raw_room = str(data.get("room_code") or "GLOBAL-0001").strip().upper()
    room_code = raw_room if ROOM_CODE_RE.match(raw_room) else "GLOBAL-0001"
    target = str(data.get("target_username") or "").strip() or None
    note = str(data.get("note") or data.get("text") or "").strip()[:200]
    now = time.time()
    time_str = str(data.get("time") or time.strftime("%H:%M", time.localtime(now)))[:8]

    prof = get_user_profile(sender_name)
    disp = str(data.get("display_name") or "").strip()[:MAX_DISPLAY_NAME] or (
        prof["display_name"] if prof else sender_name
    )

    ping_payload = {
        "type": "ping",
        "ping_id": uuid.uuid4().hex[:12],
        "room_code": room_code,
        "from_user": sender_name,
        "from_display_name": disp,
        "target_username": target,
        "note": note,
        "time": time_str,
        "created_at": now,
    }

    if target:
        await send_to_user(target, ping_payload)
        # Confirmare către expeditor
        await _send_safe(websocket, ping_payload)
    else:
        await broadcast_all(ping_payload)


async def _handle_profile_sync_ws(
    websocket: WebSocket,
    sender_name: str,
    data: Dict[str, Any],
) -> None:
    """Permite actualizarea profilului direct prin WebSocket fără restart sau endpoint separat."""
    current = get_user_profile(sender_name)
    if not current:
        return

    disp = current["display_name"]
    if isinstance(data.get("display_name"), str) and data["display_name"].strip():
        disp = data["display_name"].strip()[:MAX_DISPLAY_NAME]

    status_note = (
        data["status_note"].strip()[:MAX_STATUS_NOTE]
        if isinstance(data.get("status_note"), str)
        else current["status_note"]
    )
    bio = (
        data["bio"].strip()[:MAX_BIO]
        if isinstance(data.get("bio"), str)
        else current["bio"]
    )
    avatar_color = sanitize_hex_color(data.get("avatar_color"), current["avatar_color"])

    if data.get("clear_avatar"):
        avatar_b64 = None
    elif "avatar_b64" in data:
        avatar_b64 = sanitize_media_b64(data.get("avatar_b64"), MAX_AVATAR_B64)
    else:
        avatar_b64 = current["avatar_b64"]

    banner_color = sanitize_hex_color(data.get("banner_color"), current["banner_color"])
    if data.get("clear_banner"):
        banner_b64 = None
        banner_kind = "color"
    elif "banner_b64" in data:
        banner_b64 = sanitize_media_b64(data.get("banner_b64"), MAX_BANNER_B64)
        requested_kind = data.get("banner_kind")
        if banner_b64 and requested_kind in ("image", "gif"):
            banner_kind = requested_kind
        elif banner_b64:
            banner_kind = "image"
        else:
            banner_kind = "color"
    else:
        banner_b64 = current["banner_b64"]
        banner_kind = (
            data["banner_kind"]
            if data.get("banner_kind") in ("color", "image", "gif")
            else current["banner_kind"]
        )

    grad_mode = (
        data["gradient_mode"]
        if data.get("gradient_mode") in ALLOWED_GRADIENT_MODES
        else current["gradient"]["mode"]
    )
    grad_effect = (
        data["gradient_effect"]
        if data.get("gradient_effect") in ALLOWED_GRADIENT_EFFECTS
        else current["gradient"]["effect"]
    )
    grad_colors = (
        sanitize_gradient_colors(data.get("gradient_colors"))
        if "gradient_colors" in data
        else current["gradient"]["colors"]
    )

    now = time.time()
    with closing(db()) as conn, conn:
        conn.execute(
            """UPDATE users SET
                display_name = ?,
                status_note = ?,
                bio = ?,
                avatar_color = ?,
                avatar_b64 = ?,
                banner_color = ?,
                banner_kind = ?,
                banner_b64 = ?,
                gradient_mode = ?,
                gradient_effect = ?,
                gradient_colors_json = ?,
                updated_at = ?
            WHERE name_lower = ?""",
            (
                disp,
                status_note,
                bio,
                avatar_color,
                avatar_b64,
                banner_color,
                banner_kind,
                banner_b64,
                grad_mode,
                grad_effect,
                json.dumps(grad_colors),
                now,
                sender_name.casefold(),
            ),
        )

    updated = get_user_profile(sender_name)
    await broadcast_all({
        "type": "profile_updated",
        "username": sender_name,
        "profile": updated,
    })
    await _send_safe(websocket, {"type": "profile_saved", "profile": updated})


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, token: str = ""):
    name = resolve_token(token)
    if name is None:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    session_id = uuid.uuid4().hex[:12]
    async with state_lock:
        clients[websocket] = {
            "name": name,
            "session_id": session_id,
            "rooms": {"GLOBAL-0001"},
            "connected_at": time.time(),
        }

    print(f"{name} s-a conectat ({session_id}). Sockets active: {len(clients)}")
    prof = get_user_profile(name)
    await _send_safe(websocket, {
        "type": "welcome",
        "username": name,
        "session_id": session_id,
        "profile": prof,
    })
    await _broadcast_presence()

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue

            msg_type = str(data.get("type") or "chat").strip()

            # 1. Ștergere mesaj în timp real
            if msg_type in ("delete_message", "message_delete"):
                msg_id = str(
                    data.get("message_id")
                    or data.get("id")
                    or data.get("deleted_id")
                    or ""
                ).strip()
                fb_room = str(data.get("room_code") or "GLOBAL-0001").strip().upper()
                text_hint = str(data.get("text") or data.get("clean_text") or "").strip()
                time_hint = str(data.get("time") or "").strip()
                await _handle_delete_message(
                    websocket,
                    name,
                    msg_id,
                    fb_room,
                    text_hint=text_hint,
                    time_hint=time_hint,
                )
                continue

            # 2. Ping pe chat sau către un utilizator
            if msg_type == "ping":
                await _handle_ping_event(websocket, name, data)
                continue

            # 3. Actualizare profil live prin WebSocket
            if msg_type in ("profile_update", "update_profile"):
                await _handle_profile_sync_ws(websocket, name, data)
                continue

            # 4. Cerere profil proaspăt pentru un utilizator
            if msg_type == "get_profile":
                target_u = str(data.get("username") or "").strip()
                target_prof = get_user_profile(target_u) if target_u else None
                await _send_safe(websocket, {
                    "type": "profile_response",
                    "username": target_u,
                    "profile": target_prof,
                })
                continue

            # 5. Mesaj normal de chat / semnale prietenie / ping din text
            raw_text = data.get("text")
            text = raw_text.strip()[:MAX_TEXT] if isinstance(raw_text, str) else ""
            attachment = sanitize_attachment(data.get("attachment"))
            if not text and not attachment:
                continue

            time_str = data.get("time")
            if not isinstance(time_str, str) or len(time_str) > 8:
                time_str = time.strftime("%H:%M")

            # Semnale de prietenie: rutare directă către destinatar
            friend_req_m = re.match(r"^\[FRIEND_REQ:([^\]]+)\]$", text)
            if friend_req_m:
                target_user = friend_req_m.group(1).strip()
                await send_to_user(target_user, {
                    "type": "chat",
                    "id": uuid.uuid4().hex[:14],
                    "name": name,
                    "display_name": name,
                    "text": text,
                    "time": time_str,
                })
                continue

            friend_acc_m = re.match(r"^\[FRIEND_ACC:([^\]]+)\]$", text)
            if friend_acc_m:
                target_user = friend_acc_m.group(1).strip()
                await send_to_user(target_user, {
                    "type": "chat",
                    "id": uuid.uuid4().hex[:14],
                    "name": name,
                    "display_name": name,
                    "text": text,
                    "time": time_str,
                })
                continue

            # Determinăm camera și textul curat
            explicit_room = data.get("room_code")
            parsed_room, clean_text = extract_room_and_text(text)
            if isinstance(explicit_room, str) and ROOM_CODE_RE.match(explicit_room.strip().upper()):
                room_code = explicit_room.strip().upper()
                if not text.startswith("[ROOM:"):
                    wire_text = clean_text if room_code == "GLOBAL-0001" else f"[ROOM:{room_code}] {clean_text}"
                else:
                    wire_text = text
            else:
                room_code = parsed_room
                wire_text = text

            async with state_lock:
                if websocket in clients:
                    clients[websocket]["rooms"].add(room_code)

            latest_prof = get_user_profile(name)
            display_name = data.get("display_name")
            if isinstance(display_name, str) and display_name.strip():
                display_name = display_name.strip()[:MAX_DISPLAY_NAME]
            elif latest_prof:
                display_name = latest_prof["display_name"]
            else:
                display_name = name

            avatar_b64 = sanitize_media_b64(data.get("avatar_b64"), MAX_AVATAR_B64)
            if avatar_b64 is None and latest_prof:
                avatar_b64 = latest_prof["avatar_b64"]

            msg_id = str(data.get("id") or data.get("message_id") or "").strip() or uuid.uuid4().hex[:14]
            now_ts = time.time()
            mentions = extract_mentions(clean_text)

            # Persistăm mesajul în SQLite pentru istoric & ștergere sincronizată
            with closing(db()) as conn, conn:
                conn.execute(
                    """INSERT OR REPLACE INTO messages (
                        id, room_code, sender_name, sender_lower, display_name,
                        text, time_str, created_at, edited_at, attachment_json,
                        mentions_json, deleted, deleted_by
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, 0, NULL)""",
                    (
                        msg_id,
                        room_code,
                        name,
                        name.casefold(),
                        display_name,
                        clean_text,
                        time_str,
                        now_ts,
                        json.dumps(attachment, ensure_ascii=False) if attachment else None,
                        json.dumps(mentions, ensure_ascii=False),
                    ),
                )
                _prune_room_history(conn, room_code)

            payload_out: Dict[str, Any] = {
                "type": "chat",
                "id": msg_id,
                "room_code": room_code,
                "name": name,
                "username": name,
                "display_name": display_name,
                "text": wire_text,
                "clean_text": clean_text,
                "time": time_str,
                "created_at": now_ts,
                "avatar_b64": avatar_b64,
                "mentions": mentions,
                "profile": latest_prof,
            }
            if attachment is not None:
                payload_out["attachment"] = attachment

            # Trimitem mesajul către toți ceilalți clienți conectați
            await broadcast_all(payload_out, exclude=websocket)
            # Confirmăm expeditorului message_id-ul oficial salvat pe server
            await _send_safe(websocket, {
                "type": "message_ack",
                "client_temp_id": data.get("client_temp_id"),
                "message_id": msg_id,
                "room_code": room_code,
                "created_at": now_ts,
            })

            # Dacă s-au folosit mențiuni @username, trimitem notificări dedicate de ping
            if mentions:
                for mentioned_user in mentions:
                    if mentioned_user.casefold() != name.casefold():
                        await send_to_user(mentioned_user, {
                            "type": "ping",
                            "ping_id": uuid.uuid4().hex[:12],
                            "room_code": room_code,
                            "message_id": msg_id,
                            "from_user": name,
                            "from_display_name": display_name,
                            "target_username": mentioned_user,
                            "note": clean_text[:200],
                            "time": time_str,
                            "created_at": now_ts,
                        })

    except WebSocketDisconnect:
        pass
    finally:
        async with state_lock:
            clients.pop(websocket, None)
        print(f"{name} s-a deconectat ({session_id}). Sockets active: {len(clients)}")
        await _broadcast_presence()
