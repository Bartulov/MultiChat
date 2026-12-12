import asyncio
import base64
import hashlib
import hmac
import json
import math
import os
import random
import re
import secrets
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

# ---------- Baza de date ----------
DATABASE_URL = (os.environ.get("DATABASE_URL") or "").strip()
USE_PG = bool(DATABASE_URL)
DB_PATH = os.environ.get("DB_PATH", "users.db")
PG_POOL_MIN = int(os.environ.get("PG_POOL_MIN", "2"))
PG_POOL_MAX = int(os.environ.get("PG_POOL_MAX", "10"))

if USE_PG:
    import psycopg2
    import psycopg2.pool

    DB_INTEGRITY_ERRORS: Tuple[type, ...] = (sqlite3.IntegrityError, psycopg2.IntegrityError)
else:
    DB_INTEGRITY_ERRORS = (sqlite3.IntegrityError,)


class _PgRow:
    __slots__ = ("_idx", "_vals")

    def __init__(self, idx: Dict[str, int], vals: Tuple[Any, ...]):
        self._idx = idx
        self._vals = tuple(bytes(v) if isinstance(v, memoryview) else v for v in vals)

    def __getitem__(self, key):
        if isinstance(key, str):
            return self._vals[self._idx[key]]
        return self._vals[key]

    def __iter__(self):
        return iter(self._vals)

    def __len__(self):
        return len(self._vals)

    def keys(self):
        return list(self._idx.keys())


class _PgCursor:
    def __init__(self, cur):
        self._cur = cur
        self._idx: Optional[Dict[str, int]] = None

    def _wrap(self, row):
        if self._idx is None:
            self._idx = {d[0]: i for i, d in enumerate(self._cur.description)}
        return _PgRow(self._idx, row)

    def fetchone(self):
        if self._cur.description is None:
            return None
        row = self._cur.fetchone()
        return None if row is None else self._wrap(row)

    def fetchall(self):
        if self._cur.description is None:
            return []
        return [self._wrap(r) for r in self._cur.fetchall()]

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount


_PG_POOL = None
_PG_POOL_LOCK = threading.Lock()
_PG_SLOTS = threading.BoundedSemaphore(PG_POOL_MAX)
_PG_LAST_USED: Dict[int, float] = {}


def _pg_pool():
    global _PG_POOL
    with _PG_POOL_LOCK:
        if _PG_POOL is None:
            _PG_POOL = psycopg2.pool.ThreadedConnectionPool(
                PG_POOL_MIN,
                PG_POOL_MAX,
                dsn=DATABASE_URL,
                connect_timeout=15,
                keepalives=1,
                keepalives_idle=30,
                keepalives_interval=10,
                keepalives_count=3,
            )
        return _PG_POOL


def _to_pg_sql(sql: str, has_params: bool) -> Optional[str]:
    q = sql.strip()
    if q.upper().startswith("PRAGMA"):
        return None
    ignore = False
    if re.match(r"(?i)^INSERT\s+OR\s+IGNORE\s+INTO\b", q):
        q = re.sub(r"(?i)^INSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", q)
        ignore = True
    q = re.sub(r"(?i)INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT", "BIGSERIAL PRIMARY KEY", q)
    q = re.sub(r"\bBLOB\b", "BYTEA", q)
    q = re.sub(r"\bREAL\b", "DOUBLE PRECISION", q)
    q = re.sub(r"\browid\b", "seq", q)
    if has_params:
        q = q.replace("%", "%%").replace("?", "%s")
    if ignore:
        q += " ON CONFLICT DO NOTHING"
    return q


class _PgConn:
    def __init__(self) -> None:
        _PG_SLOTS.acquire()
        try:
            self._raw = self._checkout()
        except BaseException:
            _PG_SLOTS.release()
            raise
        self._closed = False

    @staticmethod
    def _checkout():
        pool = _pg_pool()
        for _ in range(4):
            raw = pool.getconn()
            ok = not raw.closed
            if ok and time.monotonic() - _PG_LAST_USED.get(id(raw), 0.0) > 20:
                try:
                    cur = raw.cursor()
                    cur.execute("SELECT 1")
                    cur.close()
                    raw.rollback()
                except Exception:
                    ok = False
            if ok:
                return raw
            try:
                pool.putconn(raw, close=True)
            except Exception:
                pass
        raise RuntimeError("Nu m-am putut conecta la baza de date Postgres.")

    def execute(self, sql: str, params=()):
        cur = self._raw.cursor()
        q = _to_pg_sql(sql, bool(params))
        if q is not None:
            cur.execute(q, tuple(params) if params else None)
        return _PgCursor(cur)

    def commit(self) -> None:
        self._raw.commit()

    def rollback(self) -> None:
        self._raw.rollback()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self._raw.commit()
        else:
            try:
                self._raw.rollback()
            except Exception:
                pass
        return False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        raw = self._raw
        try:
            if not raw.closed:
                raw.rollback()
        except Exception:
            pass
        _PG_LAST_USED[id(raw)] = time.monotonic()
        try:
            _pg_pool().putconn(raw, close=bool(raw.closed))
        except Exception:
            pass
        finally:
            _PG_SLOTS.release()


NAME_RE = re.compile(r"^[\w.\-]{3,20}$")
ROOM_CODE_RE = re.compile(r"^[A-Z0-9\-]{4,20}$")
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

MIN_PASSWORD = 6
MAX_PASSWORD = 100
MAX_DISPLAY_NAME = 24
MAX_AVATAR_B64 = 450_000
TOKEN_TTL_SECONDS = 60 * 60 * 24 * 30

# =====================================================================
# CONSTANTE JOC (AGAR.IO / BLOB EAT ARENA)
# =====================================================================
WORLD_SIZE = 2400.0
START_MASS = 25.0
MAX_FOOD_PER_ROOM = 160
FOOD_COLORS = [
    "#38bdf8", "#22c55e", "#facc15", "#f43f5e",
    "#a855f7", "#fb923c", "#2dd4bf", "#e879f9",
]

app = FastAPI(title="BlobEat.io Multiplayer Server", version="4.0.0")

clients: Dict[WebSocket, Dict[str, Any]] = {}
state_lock = asyncio.Lock()

# Stare live pe cameră:
# room_code -> {
#   "players": {user_lower: {"username": str, "display_name": str, "x": float, "y": float, "vx": float, "vy": float, "mass": float, "color": str}},
#   "foods": {food_id: {"id": str, "x": float, "y": float, "mass": float, "color": str, "ejected": bool}}
# }
arenas: Dict[str, Dict[str, Any]] = {}


def mass_to_radius(mass: float) -> float:
    return math.sqrt(max(10.0, mass)) * 4.2


def _spawn_food(ejected: bool = False, x: Optional[float] = None, y: Optional[float] = None, color: Optional[str] = None, mass: float = 2.0) -> Dict[str, Any]:
    return {
        "id": uuid.uuid4().hex[:8],
        "x": round(x if x is not None else random.uniform(40.0, WORLD_SIZE - 40.0), 1),
        "y": round(y if y is not None else random.uniform(40.0, WORLD_SIZE - 40.0), 1),
        "mass": round(mass, 1),
        "color": color or random.choice(FOOD_COLORS),
        "ejected": ejected,
    }


def _get_or_create_arena(room_code: str) -> Dict[str, Any]:
    code = room_code.upper()
    arena = arenas.get(code)
    if arena is None:
        foods = {}
        for _ in range(MAX_FOOD_PER_ROOM):
            f = _spawn_food()
            foods[f["id"]] = f
        arena = {"players": {}, "foods": foods}
        arenas[code] = arena
    return arena


def _safe_spawn_point(players: Dict[str, Dict[str, Any]]) -> Tuple[float, float]:
    for _ in range(15):
        sx = random.uniform(140.0, WORLD_SIZE - 140.0)
        sy = random.uniform(140.0, WORLD_SIZE - 140.0)
        ok = True
        for p in players.values():
            pr = mass_to_radius(float(p.get("mass", START_MASS)))
            if math.hypot(sx - float(p["x"]), sy - float(p["y"])) < pr + 120.0:
                ok = False
                break
        if ok:
            return round(sx, 1), round(sy, 1)
    return round(random.uniform(140.0, WORLD_SIZE - 140.0), 1), round(random.uniform(140.0, WORLD_SIZE - 140.0), 1)


def db() -> Any:
    if USE_PG:
        return _PgConn()
    conn = sqlite3.connect(DB_PATH, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_db() -> None:
    if not USE_PG:
        db_dir = os.path.dirname(os.path.abspath(DB_PATH))
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
    with closing(db()) as conn, conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                name_lower TEXT NOT NULL UNIQUE,
                salt BLOB NOT NULL,
                pw_hash BLOB NOT NULL,
                created REAL NOT NULL,
                display_name TEXT NOT NULL DEFAULT '',
                avatar_color TEXT NOT NULL DEFAULT '#38bdf8',
                avatar_b64 TEXT,
                best_mass INTEGER NOT NULL DEFAULT 25
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_lower TEXT NOT NULL,
                username TEXT NOT NULL,
                created REAL NOT NULL,
                expires_at REAL NOT NULL
            )"""
        )


init_db()


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()


def clean_name(raw: str) -> str:
    name = (raw or "").strip()
    if not NAME_RE.match(name):
        raise HTTPException(400, "Numele trebuie să aibă 3–20 caractere (litere, cifre, _ . -).")
    return name


def new_token(name: str) -> str:
    token = secrets.token_urlsafe(32)
    t_hash = _hash_token(token)
    now = time.time()
    with closing(db()) as conn, conn:
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        conn.execute(
            "INSERT INTO sessions (token_hash, user_lower, username, created, expires_at) VALUES (?, ?, ?, ?, ?)",
            (t_hash, name.casefold(), name, now, now + TOKEN_TTL_SECONDS),
        )
    return token


def resolve_token(token: Optional[str]) -> Optional[str]:
    if not token or not isinstance(token, str):
        return None
    cleaned = token.strip()
    if not cleaned:
        return None
    t_hash = _hash_token(cleaned)
    now = time.time()
    with closing(db()) as conn, conn:
        row = conn.execute("SELECT username, expires_at FROM sessions WHERE token_hash = ?", (t_hash,)).fetchone()
        if not row:
            return None
        if float(row["expires_at"]) <= now:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (t_hash,))
            return None
        return str(row["username"])


def sanitize_hex_color(raw_color: Any, fallback: str = "#38bdf8") -> str:
    if isinstance(raw_color, str) and HEX_COLOR_RE.match(raw_color.strip()):
        return raw_color.strip().lower()
    return fallback


def sanitize_avatar_b64(raw_b64: Any) -> Optional[str]:
    if not isinstance(raw_b64, str) or not raw_b64.strip():
        return None
    s = raw_b64.strip()
    if s.startswith("data:") and ";base64," in s:
        s = s.split(";base64,", 1)[1].strip()
    compact = re.sub(r"\s+", "", s)
    if not compact or len(compact) > MAX_AVATAR_B64 or len(compact) % 4 != 0:
        return None
    try:
        decoded = base64.b64decode(compact, validate=True)
    except Exception:
        return None
    if len(decoded) < 12:
        return None
    if not (
        decoded.startswith(b"\x89PNG\r\n\x1a\n")
        or decoded.startswith(b"\xff\xd8\xff")
        or (decoded.startswith(b"RIFF") and decoded[8:12] == b"WEBP")
    ):
        return None
    return compact


def get_user_profile(username: str) -> Optional[Dict[str, Any]]:
    with closing(db()) as conn:
        row = conn.execute("SELECT * FROM users WHERE name_lower = ?", (username.casefold(),)).fetchone()
    if not row:
        return None
    disp = (row["display_name"] or "").strip() or row["name"]
    return {
        "username": row["name"],
        "display_name": disp,
        "avatar_color": sanitize_hex_color(row["avatar_color"], "#38bdf8"),
        "avatar_b64": row["avatar_b64"],
        "best_mass": int(row["best_mass"] or 25),
    }


def save_best_mass(username: str, mass: float) -> None:
    m_int = int(round(mass))
    if m_int <= 25:
        return
    with closing(db()) as conn, conn:
        conn.execute(
            "UPDATE users SET best_mass = MAX(best_mass, ?) WHERE name_lower = ?",
            (m_int, username.casefold()),
        )


class Credentials(BaseModel):
    name: str
    password: str


class TokenPayload(BaseModel):
    token: str


async def _send_safe(ws: WebSocket, payload: Dict[str, Any]) -> bool:
    try:
        await ws.send_text(json.dumps(payload, ensure_ascii=False))
        return True
    except Exception:
        return False


async def broadcast_room(room_code: str, payload: Dict[str, Any], exclude: Optional[WebSocket] = None) -> None:
    code = room_code.upper()
    async with state_lock:
        targets = [ws for ws, m in clients.items() if ws is not exclude and m.get("room") == code]
    stale: List[WebSocket] = []
    for ws in targets:
        if not await _send_safe(ws, payload):
            stale.append(ws)
    if stale:
        async with state_lock:
            for ws in stale:
                clients.pop(ws, None)


# ---------- HTTP Endpoints ----------

@app.get("/")
async def home():
    return {"status": "ok", "game": "BlobEat.io", "version": "4.0.0"}


@app.post("/register")
async def register(creds: Credentials):
    name = clean_name(creds.name)
    if not MIN_PASSWORD <= len(creds.password) <= MAX_PASSWORD:
        raise HTTPException(400, f"Parola trebuie să aibă {MIN_PASSWORD}–{MAX_PASSWORD} caractere.")

    def _create():
        salt = os.urandom(16)
        pw_hash = hash_password(creds.password, salt)
        color = random.choice(FOOD_COLORS)
        with closing(db()) as conn, conn:
            conn.execute(
                """INSERT INTO users (name, name_lower, salt, pw_hash, created, display_name, avatar_color, best_mass)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 25)""",
                (name, name.casefold(), salt, pw_hash, time.time(), name, color),
            )
        return new_token(name), get_user_profile(name)

    try:
        token, profile = await asyncio.to_thread(_create)
    except DB_INTEGRITY_ERRORS:
        raise HTTPException(409, "Numele este deja folosit.")
    return {"name": name, "token": token, "profile": profile}


@app.post("/login")
async def login(creds: Credentials):
    key = (creds.name or "").strip().casefold()

    def _verify():
        with closing(db()) as conn:
            row = conn.execute("SELECT * FROM users WHERE name_lower = ?", (key,)).fetchone()
        salt = row["salt"] if row else b"\x00" * 16
        cand = hash_password((creds.password or "")[:MAX_PASSWORD], salt)
        if row is None or not hmac.compare_digest(cand, row["pw_hash"]):
            return None
        return {"name": row["name"], "token": new_token(row["name"]), "profile": get_user_profile(row["name"])}

    res = await asyncio.to_thread(_verify)
    if not res:
        raise HTTPException(401, "Nume sau parolă greșită.")
    return res


@app.post("/logout")
async def logout(payload: TokenPayload):
    def _del():
        with closing(db()) as conn, conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(payload.token),))

    await asyncio.to_thread(_del)
    return {"status": "ok"}


# ---------- WebSocket Multiplayer Game Loop ----------

async def _leave_room(room_code: str, username: str) -> None:
    code = room_code.upper()
    u_low = username.casefold()
    removed = False
    async with state_lock:
        arena = arenas.get(code)
        if arena and u_low in arena["players"]:
            del arena["players"][u_low]
            removed = True
        if arena and not arena["players"] and code != "GLOBAL-0001":
            arenas.pop(code, None)
    if removed:
        await broadcast_room(code, {"type": "player_left", "room_code": code, "username": username})


@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket, token: str = ""):
    await websocket.accept()
    username = await asyncio.to_thread(resolve_token, token)
    if not username:
        await websocket.close(code=1008)
        return

    u_low = username.casefold()
    prof = await asyncio.to_thread(get_user_profile, username)

    async with state_lock:
        clients[websocket] = {"name": username, "room": None}

    await _send_safe(websocket, {"type": "welcome", "username": username, "profile": prof})

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue

            msg_type = str(data.get("type") or "")

            if msg_type == "join_room":
                rc = str(data.get("room_code") or "GLOBAL-0001").strip().upper()
                if not ROOM_CODE_RE.match(rc):
                    rc = "GLOBAL-0001"

                old_room = None
                async with state_lock:
                    if websocket in clients:
                        old_room = clients[websocket].get("room")
                        clients[websocket]["room"] = rc
                if old_room and old_room != rc:
                    await _leave_room(old_room, username)

                prof = await asyncio.to_thread(get_user_profile, username) or {}
                disp = (prof.get("display_name") or username)[:MAX_DISPLAY_NAME]
                col = sanitize_hex_color(prof.get("avatar_color"), "#38bdf8")

                async with state_lock:
                    arena = _get_or_create_arena(rc)
                    sx, sy = _safe_spawn_point(arena["players"])
                    player_obj = {
                        "username": username,
                        "display_name": disp,
                        "x": sx,
                        "y": sy,
                        "vx": 0.0,
                        "vy": 0.0,
                        "mass": START_MASS,
                        "color": col,
                    }
                    arena["players"][u_low] = player_obj
                    snap = {
                        "type": "room_state",
                        "room_code": rc,
                        "world_size": WORLD_SIZE,
                        "players": list(arena["players"].values()),
                        "foods": list(arena["foods"].values()),
                    }
                    room_usernames = [p["username"] for p in arena["players"].values()]

                await _send_safe(websocket, snap)
                await broadcast_room(rc, {"type": "player_joined", "room_code": rc, "player": player_obj}, exclude=websocket)

                # Trimitem avatarele jucătorilor din cameră
                for ru in room_usernames:
                    rp = await asyncio.to_thread(get_user_profile, ru)
                    if rp and rp.get("avatar_b64"):
                        await _send_safe(websocket, {
                            "type": "player_avatar",
                            "username": ru,
                            "avatar_b64": rp["avatar_b64"],
                        })
                continue

            if msg_type == "move":
                async with state_lock:
                    rc = clients.get(websocket, {}).get("room")
                if not rc:
                    continue
                try:
                    nx = max(10.0, min(WORLD_SIZE - 10.0, float(data.get("x", 500.0))))
                    ny = max(10.0, min(WORLD_SIZE - 10.0, float(data.get("y", 500.0))))
                    vx = float(data.get("vx", 0.0))
                    vy = float(data.get("vy", 0.0))
                except (TypeError, ValueError):
                    continue

                eaten_food_ids: List[str] = []
                new_foods: List[Dict[str, Any]] = []
                eaten_players: List[Dict[str, Any]] = []
                updated_mass: Optional[float] = None

                async with state_lock:
                    arena = arenas.get(rc)
                    if not arena or u_low not in arena["players"]:
                        continue
                    me = arena["players"][u_low]
                    me["x"] = round(nx, 1)
                    me["y"] = round(ny, 1)
                    me["vx"] = round(vx, 1)
                    me["vy"] = round(vy, 1)
                    my_mass = float(me["mass"])
                    my_r = mass_to_radius(my_mass)

                    # 1. Verificăm dacă mănâncă boabe de hrană
                    foods = arena["foods"]
                    for fid, f in list(foods.items()):
                        dist = math.hypot(me["x"] - float(f["x"]), me["y"] - float(f["y"]))
                        if dist <= my_r * 0.92:
                            my_mass += float(f.get("mass", 2.0))
                            my_r = mass_to_radius(my_mass)
                            eaten_food_ids.append(fid)
                            del foods[fid]
                            if len(foods) < MAX_FOOD_PER_ROOM:
                                nf = _spawn_food()
                                foods[nf["id"]] = nf
                                new_foods.append(nf)

                    # 2. Verificăm dacă mănâncă alți jucători mai mici (trebuie să fii cu >=15% mai mare)
                    for other_low, other in list(arena["players"].items()):
                        if other_low == u_low:
                            continue
                        other_mass = float(other["mass"])
                        if my_mass >= other_mass * 1.15:
                            dist_p = math.hypot(me["x"] - float(other["x"]), me["y"] - float(other["y"]))
                            if dist_p <= my_r - mass_to_radius(other_mass) * 0.35:
                                my_mass += other_mass * 0.85
                                my_r = mass_to_radius(my_mass)
                                sx, sy = _safe_spawn_point(arena["players"])
                                other["x"] = sx
                                other["y"] = sy
                                other["mass"] = START_MASS
                                eaten_players.append({
                                    "victim": other["username"],
                                    "new_x": sx,
                                    "new_y": sy,
                                    "new_mass": START_MASS,
                                })

                    if eaten_food_ids or eaten_players:
                        me["mass"] = round(my_mass, 1)
                        updated_mass = me["mass"]

                await broadcast_room(rc, {
                    "type": "player_moved",
                    "room_code": rc,
                    "username": username,
                    "x": round(nx, 1),
                    "y": round(ny, 1),
                    "vx": round(vx, 1),
                    "vy": round(vy, 1),
                }, exclude=websocket)

                if eaten_food_ids:
                    await broadcast_room(rc, {
                        "type": "food_eaten",
                        "room_code": rc,
                        "username": username,
                        "eaten_ids": eaten_food_ids,
                        "new_foods": new_foods,
                        "mass": updated_mass,
                    })

                for ep in eaten_players:
                    await broadcast_room(rc, {
                        "type": "player_eaten",
                        "room_code": rc,
                        "eater": username,
                        "eater_mass": updated_mass,
                        "victim": ep["victim"],
                        "victim_x": ep["new_x"],
                        "victim_y": ep["new_y"],
                        "victim_mass": ep["new_mass"],
                    })

                if updated_mass and updated_mass > START_MASS:
                    asyncio.create_task(asyncio.to_thread(save_best_mass, username, updated_mass))
                continue

            if msg_type == "eject":
                async with state_lock:
                    rc = clients.get(websocket, {}).get("room")
                if not rc:
                    continue
                try:
                    dir_x = float(data.get("dx", 1.0))
                    dir_y = float(data.get("dy", 0.0))
                except (TypeError, ValueError):
                    continue
                norm = math.hypot(dir_x, dir_y)
                if norm <= 0:
                    dir_x, dir_y = 1.0, 0.0
                else:
                    dir_x /= norm
                    dir_y /= norm

                async with state_lock:
                    arena = arenas.get(rc)
                    if not arena or u_low not in arena["players"]:
                        continue
                    me = arena["players"][u_low]
                    cur_mass = float(me["mass"])
                    if cur_mass < 38.0:
                        continue
                    eject_mass = 8.0
                    me["mass"] = round(cur_mass - eject_mass, 1)
                    r = mass_to_radius(me["mass"])
                    fx = max(25.0, min(WORLD_SIZE - 25.0, float(me["x"]) + dir_x * (r + 28.0)))
                    fy = max(25.0, min(WORLD_SIZE - 25.0, float(me["y"]) + dir_y * (r + 28.0)))
                    nf = _spawn_food(ejected=True, x=fx, y=fy, color=me["color"], mass=eject_mass)
                    arena["foods"][nf["id"]] = nf
                    new_mass = me["mass"]

                await broadcast_room(rc, {
                    "type": "mass_ejected",
                    "room_code": rc,
                    "username": username,
                    "mass": new_mass,
                    "food": nf,
                })
                continue

            if msg_type == "profile_update":
                disp = str(data.get("display_name") or username).strip()[:MAX_DISPLAY_NAME] or username
                col = sanitize_hex_color(data.get("avatar_color"), "#38bdf8")
                av_b64 = sanitize_avatar_b64(data.get("avatar_b64"))

                def _upd():
                    with closing(db()) as conn, conn:
                        if "avatar_b64" in data:
                            conn.execute(
                                "UPDATE users SET display_name = ?, avatar_color = ?, avatar_b64 = ? WHERE name_lower = ?",
                                (disp, col, av_b64, u_low),
                            )
                        else:
                            conn.execute(
                                "UPDATE users SET display_name = ?, avatar_color = ? WHERE name_lower = ?",
                                (disp, col, u_low),
                            )
                    return get_user_profile(username)

                new_prof = await asyncio.to_thread(_upd)
                async with state_lock:
                    rc = clients.get(websocket, {}).get("room")
                    if rc and rc in arenas and u_low in arenas[rc]["players"]:
                        arenas[rc]["players"][u_low]["display_name"] = disp
                        arenas[rc]["players"][u_low]["color"] = col
                if rc:
                    await broadcast_room(rc, {
                        "type": "player_updated",
                        "username": username,
                        "display_name": disp,
                        "color": col,
                        "avatar_b64": new_prof.get("avatar_b64") if new_prof else None,
                    })
                continue

    except WebSocketDisconnect:
        pass
    finally:
        old_room = None
        async with state_lock:
            meta = clients.pop(websocket, None)
            if meta:
                old_room = meta.get("room")
        if old_room:
            await _leave_room(old_room, username)
