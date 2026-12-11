import asyncio
import base64
import hashlib
import hmac
import json
import os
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
# PERSISTENTA CONTURILOR:
#  * Pe Render (plan gratuit) discul local se sterge la fiecare restart/redeploy, deci
#    un fisier SQLite local (users.db) pierde toate conturile.
#  * Solutia: seteaza variabila de mediu DATABASE_URL catre un Postgres extern
#    (Neon, Supabase etc.). Daca DATABASE_URL exista, serverul foloseste Postgres;
#    altfel foloseste SQLite local (DB_PATH) - bun doar pentru testare locala sau
#    pentru un disc persistent platit (ex. DB_PATH=/var/data/users.db).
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
    if os.environ.get("RENDER"):
        print(
            "ATENTIE: ruleaza pe Render fara DATABASE_URL -> conturile se pierd la restart! "
            "Seteaza DATABASE_URL (Postgres extern) sau DB_PATH pe un disc persistent."
        )


class _PgRow:
    """Rand compatibil cu sqlite3.Row: acces prin nume SAU index."""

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
    """Traduce SQL-ul scris pentru SQLite in dialect Postgres (None = comanda ignorata)."""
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
    """Conexiune Postgres din pool, cu aceeasi interfata folosita de restul codului
    (execute / with conn: commit / closing(conn))."""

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
                try:  # conexiunea a stat inactiva: verificam ca mai e vie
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
MAX_BANNER_B64 = 14_000_000
MAX_ATTACHMENT_B64 = 14_000_000
MAX_HISTORY_PER_ROOM = 300
TOKEN_TTL_SECONDS = 60 * 60 * 24 * 30  # 30 zile

DEFAULT_BANNER_COLOR = "#1f2430"
ALLOWED_GRADIENT_MODES = {"none", "static", "animated"}
ALLOWED_GRADIENT_EFFECTS = {"smooth", "pulse", "wave", "aurora"}

app = FastAPI(title="MultiChat Realtime Server", version="2.4.0")

# Conexiuni active: websocket -> {"name": str, "session_id": str, "rooms": set[str], "connected_at": float}
clients: Dict[WebSocket, Dict[str, Any]] = {}
# Rate limit WebSocket: user_lower -> {"chat": [timestamps], "ping": [timestamps], "profile": [timestamps]}
ws_rate_state: Dict[str, Dict[str, List[float]]] = {}
# Lock pentru sincronizare sigură în asyncio
state_lock = asyncio.Lock()


def db() -> Any:
    if USE_PG:
        return _PgConn()
    conn = sqlite3.connect(DB_PATH, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _ensure_column(conn: Any, table: str, column: str, ddl: str) -> None:
    if USE_PG:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {ddl}")
        return
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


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
        if USE_PG:
            # echivalent pentru rowid din SQLite (ordine stabila a mesajelor)
            conn.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS seq BIGSERIAL")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_room_time ON messages(room_code, created_at)")

        conn.execute(
            """CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_lower TEXT NOT NULL,
                username TEXT NOT NULL,
                created REAL NOT NULL,
                expires_at REAL NOT NULL
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_lower)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at)")

        conn.execute(
            """CREATE TABLE IF NOT EXISTS login_attempts (
                key_lower TEXT PRIMARY KEY,
                fail_count INTEGER NOT NULL DEFAULT 0,
                first_fail_ts REAL NOT NULL DEFAULT 0
            )"""
        )

        # Tabel nou pentru persistarea prieteniilor și cererilor offline
        conn.execute(
            """CREATE TABLE IF NOT EXISTS friendships (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                from_user TEXT NOT NULL,
                from_lower TEXT NOT NULL,
                to_user TEXT NOT NULL,
                to_lower TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                UNIQUE(from_lower, to_lower)
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_friendships_to ON friendships(to_lower, status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_friendships_from ON friendships(from_lower, status)")

        # Membri per cameră (sursa unică de adevăr pentru lista/numărul de membri)
        conn.execute(
            """CREATE TABLE IF NOT EXISTS room_members (
                room_code TEXT NOT NULL,
                user_lower TEXT NOT NULL,
                username TEXT NOT NULL,
                joined_at REAL NOT NULL,
                PRIMARY KEY (room_code, user_lower)
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_room_members_user ON room_members(user_lower)")

        # Creatorul camerei (singurul care poate schimba poza camerei)
        conn.execute(
            """CREATE TABLE IF NOT EXISTS room_owners (
                room_code TEXT PRIMARY KEY,
                owner TEXT NOT NULL,
                owner_lower TEXT NOT NULL,
                created_at REAL NOT NULL
            )"""
        )

        _ensure_column(conn, "room_owners", "owner_id", "INTEGER")

        # Camere sterse definitiv (codul nu mai poate fi refolosit)
        conn.execute(
            """CREATE TABLE IF NOT EXISTS deleted_rooms (
                room_code TEXT PRIMARY KEY,
                deleted_by TEXT,
                deleted_at REAL NOT NULL
            )"""
        )

        # Poza camerei (partajata de toti membrii)
        conn.execute(
            """CREATE TABLE IF NOT EXISTS room_avatars (
                room_code TEXT PRIMARY KEY,
                avatar_b64 TEXT NOT NULL,
                updated_by TEXT,
                updated_at REAL NOT NULL
            )"""
        )


init_db()


# ---------- Utilitare securitate și validare ----------

def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()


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
    t_hash = _hash_token(token)
    now = time.time()
    expires_at = now + TOKEN_TTL_SECONDS
    with closing(db()) as conn, conn:
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        conn.execute(
            """INSERT INTO sessions (token_hash, user_lower, username, created, expires_at)
               VALUES (?, ?, ?, ?, ?)""",
            (t_hash, name.casefold(), name, now, expires_at),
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
        row = conn.execute(
            "SELECT username, expires_at FROM sessions WHERE token_hash = ?",
            (t_hash,),
        ).fetchone()
        if not row:
            return None
        if float(row["expires_at"]) <= now:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (t_hash,))
            return None
        return str(row["username"])


def extract_bearer_or_query_token(authorization: Optional[str], query_token: Optional[str] = None) -> Optional[str]:
    if authorization and isinstance(authorization, str):
        parts = authorization.strip().split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()
    if query_token and isinstance(query_token, str) and query_token.strip():
        return query_token.strip()
    return None


def require_auth_user(authorization: Optional[str], query_token: Optional[str] = None) -> str:
    tok = extract_bearer_or_query_token(authorization, query_token)
    user = resolve_token(tok)
    if not user:
        raise HTTPException(401, "Autentificare necesară (token invalid sau expirat).")
    return user


def revoke_token(token: Optional[str]) -> None:
    if not token or not isinstance(token, str):
        return
    t_hash = _hash_token(token.strip())
    with closing(db()) as conn, conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (t_hash,))


def _check_single_throttle(conn: sqlite3.Connection, key: str, max_attempts: int, now: float) -> None:
    row = conn.execute(
        "SELECT fail_count, first_fail_ts FROM login_attempts WHERE key_lower = ?",
        (key,),
    ).fetchone()
    if not row:
        return
    count = int(row["fail_count"])
    start = float(row["first_fail_ts"])
    if now - start > 60:
        conn.execute("DELETE FROM login_attempts WHERE key_lower = ?", (key,))
    elif count >= max_attempts:
        raise HTTPException(429, "Prea multe încercări greșite. Așteaptă un minut.")


def check_throttle(user_key: str, client_ip: str = "") -> None:
    now = time.time()
    with closing(db()) as conn, conn:
        if user_key:
            _check_single_throttle(conn, f"u:{user_key}", 5, now)
        if client_ip:
            _check_single_throttle(conn, f"ip:{client_ip}", 15, now)


def _record_single_fail(conn: sqlite3.Connection, key: str, now: float) -> None:
    row = conn.execute(
        "SELECT fail_count, first_fail_ts FROM login_attempts WHERE key_lower = ?",
        (key,),
    ).fetchone()
    if not row or (now - float(row["first_fail_ts"]) > 60):
        count, start = 1, now
    else:
        count = int(row["fail_count"]) + 1
        start = float(row["first_fail_ts"])
    conn.execute(
        """INSERT INTO login_attempts (key_lower, fail_count, first_fail_ts)
           VALUES (?, ?, ?)
           ON CONFLICT(key_lower) DO UPDATE SET
               fail_count = excluded.fail_count,
               first_fail_ts = excluded.first_fail_ts""",
        (key, count, start),
    )


def record_fail(user_key: str, client_ip: str = "") -> None:
    now = time.time()
    with closing(db()) as conn, conn:
        if user_key:
            _record_single_fail(conn, f"u:{user_key}", now)
        if client_ip:
            _record_single_fail(conn, f"ip:{client_ip}", now)


def clear_fail(user_key: str) -> None:
    if not user_key:
        return
    with closing(db()) as conn, conn:
        conn.execute("DELETE FROM login_attempts WHERE key_lower = ?", (f"u:{user_key}",))


async def allow_ws_action(user_lower: str, bucket: str, max_calls: int, window_sec: float) -> bool:
    """Rate limiter în memorie pe utilizator și tip de acțiune WebSocket."""
    now = time.monotonic()
    async with state_lock:
        user_buckets = ws_rate_state.setdefault(user_lower, {})
        timestamps = user_buckets.get(bucket, [])
        fresh = [ts for ts in timestamps if now - ts <= window_sec]
        if len(fresh) >= max_calls:
            user_buckets[bucket] = fresh
            return False
        fresh.append(now)
        user_buckets[bucket] = fresh
        return True


def _strip_data_uri(b64_str: str) -> str:
    s = b64_str.strip()
    if s.startswith("data:") and ";base64," in s:
        s = s.split(";base64,", 1)[1].strip()
    return s


def detect_image_kind(data: bytes) -> Optional[str]:
    """Verifică semnătura binară (magic bytes) pentru PNG, JPEG, GIF și WebP."""
    if not data or len(data) < 12:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image"
    if data.startswith(b"\xff\xd8\xff"):
        return "image"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image"
    return None


def sanitize_media_b64(
    raw_b64: Any,
    max_len: int,
    allowed_kinds: Optional[Set[str]] = None,
) -> Optional[str]:
    if not isinstance(raw_b64, str) or not raw_b64.strip():
        return None
    clean = _strip_data_uri(raw_b64)
    if len(clean) > max_len:
        return None
    compact = re.sub(r"\s+", "", clean)
    if not compact or len(compact) % 4 != 0:
        return None
    if not re.fullmatch(r"[A-Za-z0-9+/=]+", compact):
        return None
    try:
        decoded = base64.b64decode(compact, validate=True)
    except Exception:
        return None
    if not decoded:
        return None
    detected_kind = detect_image_kind(decoded)
    if detected_kind is None:
        return None
    if allowed_kinds is not None and detected_kind not in allowed_kinds:
        return None
    return compact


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
    decoded_kind = detect_image_kind(base64.b64decode(clean_b64, validate=True))
    requested_kind = raw_att.get("kind")
    if decoded_kind == "gif" or requested_kind == "gif":
        kind = "gif" if decoded_kind == "gif" else "image"
    else:
        kind = "image"
    att_name = raw_att.get("name")
    clean_name_str = re.sub(r"[\x00-\x1f]", "", att_name.strip())[:120] if isinstance(att_name, str) else ""
    return {
        "kind": kind,
        "name": clean_name_str,
        "data_b64": clean_b64,
    }


def extract_room_and_text(raw_text: str) -> Tuple[str, str]:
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
        "updated_at": float(row["updated_at"] or 0),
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


def get_profiles_for_usernames(usernames: List[str]) -> List[Dict[str, Any]]:
    lowers = sorted({u.strip().casefold() for u in usernames if isinstance(u, str) and u.strip()})
    if not lowers:
        return []
    placeholders = ",".join("?" for _ in lowers)
    with closing(db()) as conn:
        rows = conn.execute(
            f"SELECT * FROM users WHERE name_lower IN ({placeholders}) ORDER BY name ASC",
            lowers,
        ).fetchall()
    return [_row_to_profile(r) for r in rows]


def _build_profile_event(username: str, profile: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "type": "profile_updated",
        "username": username,
        "display_name": profile["display_name"],
        "avatar_b64": profile["avatar_b64"],
        "profile": profile,
    }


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


# ---------- Membri camere (SQLite) ----------

def db_add_room_members(username: str, room_codes: List[str]) -> List[str]:
    """Adaugă utilizatorul ca membru în camere. Returnează camerele în care e membru NOU."""
    low = username.casefold()
    now = time.time()
    newly: List[str] = []
    with closing(db()) as conn, conn:
        gone = {str(r["room_code"]) for r in conn.execute("SELECT room_code FROM deleted_rooms").fetchall()}
        room_codes = [rc for rc in room_codes if rc not in gone]
        for rc in room_codes:
            cur = conn.execute(
                "INSERT OR IGNORE INTO room_members (room_code, user_lower, username, joined_at) VALUES (?, ?, ?, ?)",
                (rc, low, username, now),
            )
            if cur.rowcount > 0:
                newly.append(rc)
        for rc in room_codes:
            if rc != "GLOBAL-0001":
                _ensure_room_owner(conn, rc, username)
    return newly


def _ensure_room_owner(conn, room_code: str, username: str) -> str:
    """Creatorul = primul din camera: autorul celui mai vechi mesaj (camere vechi),
    altfel cel mai vechi membru (sau utilizatorul curent daca camera e noua)."""
    row = conn.execute("SELECT owner FROM room_owners WHERE room_code = ?", (room_code,)).fetchone()
    if row:
        return str(row["owner"])
    owner = None
    first_msg = conn.execute(
        "SELECT sender_name FROM messages WHERE room_code = ? ORDER BY created_at ASC LIMIT 1",
        (room_code,),
    ).fetchone()
    if first_msg:
        owner = str(first_msg["sender_name"])
    if not owner:
        first_member = conn.execute(
            "SELECT username FROM room_members WHERE room_code = ? ORDER BY joined_at ASC LIMIT 1",
            (room_code,),
        ).fetchone()
        owner = str(first_member["username"]) if first_member else username
    conn.execute(
        "INSERT OR IGNORE INTO room_owners (room_code, owner, owner_lower, created_at, owner_id) VALUES (?, ?, ?, ?, ?)",
        (room_code, owner, owner.casefold(), time.time(), _user_id_conn(conn, owner)),
    )
    row = conn.execute("SELECT owner FROM room_owners WHERE room_code = ?", (room_code,)).fetchone()
    return str(row["owner"]) if row else owner


def db_get_room_owner(room_code: str) -> Optional[str]:
    with closing(db()) as conn:
        row = conn.execute("SELECT owner FROM room_owners WHERE room_code = ?", (room_code,)).fetchone()
    return str(row["owner"]) if row else None


def _user_id_conn(conn, username: str) -> Optional[int]:
    row = conn.execute("SELECT id FROM users WHERE name_lower = ?", (username.casefold(),)).fetchone()
    return int(row["id"]) if row else None


def db_is_room_owner(room_code: str, username: str) -> bool:
    """True daca ID-ul utilizatorului este ID-ul creatorului camerei."""
    if room_code == "GLOBAL-0001":
        return False
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT owner_lower, owner_id FROM room_owners WHERE room_code = ?", (room_code,)
        ).fetchone()
        if not row:
            return False
        uid = _user_id_conn(conn, username)
    if row["owner_id"] is not None and uid is not None:
        return int(row["owner_id"]) == uid
    return str(row["owner_lower"]) == username.casefold()


def _delete_room_conn(conn, room_code: str, deleted_by: str) -> None:
    conn.execute("DELETE FROM messages WHERE room_code = ?", (room_code,))
    conn.execute("DELETE FROM room_members WHERE room_code = ?", (room_code,))
    conn.execute("DELETE FROM room_avatars WHERE room_code = ?", (room_code,))
    conn.execute("DELETE FROM room_owners WHERE room_code = ?", (room_code,))
    conn.execute(
        "INSERT OR IGNORE INTO deleted_rooms (room_code, deleted_by, deleted_at) VALUES (?, ?, ?)",
        (room_code, deleted_by, time.time()),
    )


def db_delete_room(room_code: str, deleted_by: str) -> None:
    with closing(db()) as conn, conn:
        _delete_room_conn(conn, room_code, deleted_by)


def db_deleted_rooms(room_codes: List[str]) -> List[str]:
    if not room_codes:
        return []
    with closing(db()) as conn:
        rows = conn.execute("SELECT room_code FROM deleted_rooms").fetchall()
    gone = {str(r["room_code"]) for r in rows}
    return [rc for rc in room_codes if rc in gone]


def db_leave_room(username: str, room_code: str) -> Dict[str, Any]:
    """Utilizatorul iese din camera. Daca e creatorul, proprietatea trece la cel mai vechi
    membru ramas; daca nu mai ramane nimeni, camera se sterge."""
    result: Dict[str, Any] = {"new_owner": None, "deleted": False}
    low = username.casefold()
    with closing(db()) as conn, conn:
        conn.execute("DELETE FROM room_members WHERE room_code = ? AND user_lower = ?", (room_code, low))
        row = conn.execute(
            "SELECT owner_lower, owner_id FROM room_owners WHERE room_code = ?", (room_code,)
        ).fetchone()
        if not row:
            return result
        uid = _user_id_conn(conn, username)
        was_owner = (
            int(row["owner_id"]) == uid
            if row["owner_id"] is not None and uid is not None
            else str(row["owner_lower"]) == low
        )
        if not was_owner:
            return result
        succ = conn.execute(
            "SELECT username FROM room_members WHERE room_code = ? ORDER BY joined_at ASC LIMIT 1",
            (room_code,),
        ).fetchone()
        if succ:
            new_owner = str(succ["username"])
            conn.execute(
                "UPDATE room_owners SET owner = ?, owner_lower = ?, owner_id = ? WHERE room_code = ?",
                (new_owner, new_owner.casefold(), _user_id_conn(conn, new_owner), room_code),
            )
            result["new_owner"] = new_owner
        else:
            _delete_room_conn(conn, room_code, username)
            result["deleted"] = True
    return result


def db_remove_room_member(username: str, room_code: str) -> None:
    with closing(db()) as conn, conn:
        conn.execute(
            "DELETE FROM room_members WHERE room_code = ? AND user_lower = ?",
            (room_code, username.casefold()),
        )


def db_get_room_members(room_code: str) -> List[str]:
    """Membri = cei înscriși în cameră + cei care au scris mesaje în ea (istoric existent)."""
    with closing(db()) as conn:
        rows = conn.execute(
            """SELECT user_lower, username FROM room_members WHERE room_code = ?
               UNION
               SELECT sender_lower, sender_name FROM messages WHERE room_code = ?""",
            (room_code, room_code),
        ).fetchall()
    unique: Dict[str, str] = {}
    for r in rows:
        unique.setdefault(str(r[0]), str(r[1]))
    return sorted(unique.values(), key=lambda x: x.casefold())


def db_get_room_avatar(room_code: str) -> Optional[str]:
    with closing(db()) as conn:
        row = conn.execute("SELECT avatar_b64 FROM room_avatars WHERE room_code = ?", (room_code,)).fetchone()
    return row["avatar_b64"] if row else None


def db_set_room_avatar(room_code: str, avatar_b64: Optional[str], username: str) -> None:
    with closing(db()) as conn:
        with conn:
            if avatar_b64:
                conn.execute(
                    "INSERT OR REPLACE INTO room_avatars (room_code, avatar_b64, updated_by, updated_at) VALUES (?, ?, ?, ?)",
                    (room_code, avatar_b64, username, time.time()),
                )
            else:
                conn.execute("DELETE FROM room_avatars WHERE room_code = ?", (room_code,))


async def _broadcast_room_deleted(room_code: str, by: str) -> None:
    await broadcast_to_room(room_code, {"type": "room_deleted", "room_code": room_code, "by": by})
    async with state_lock:
        for meta in clients.values():
            meta.get("rooms", set()).discard(room_code)


async def _announce_new_member(username: str, new_rooms: List[str]) -> None:
    for rc in new_rooms:
        await broadcast_to_room(rc, {"type": "room_member_joined", "room_code": rc, "username": username})


# ---------- Funcții Prietenii (SQLite) ----------

def get_user_social_state(username: str) -> Dict[str, List[str]]:
    u_low = username.casefold()
    friends: List[str] = []
    incoming: List[str] = []
    outgoing: List[str] = []
    with closing(db()) as conn:
        rows = conn.execute(
            """SELECT from_user, from_lower, to_user, to_lower, status
               FROM friendships
               WHERE from_lower = ? OR to_lower = ?""",
            (u_low, u_low),
        ).fetchall()
    for r in rows:
        st = r["status"]
        if st == "accepted":
            other = r["to_user"] if r["from_lower"] == u_low else r["from_user"]
            if other.casefold() != u_low:
                friends.append(other)
        elif st == "pending":
            if r["to_lower"] == u_low:
                incoming.append(r["from_user"])
            elif r["from_lower"] == u_low:
                outgoing.append(r["to_user"])
    return {
        "friends": sorted(set(friends), key=str.casefold),
        "incoming_requests": sorted(set(incoming), key=str.casefold),
        "outgoing_requests": sorted(set(outgoing), key=str.casefold),
    }


def db_send_friend_request(from_user: str, to_user_raw: str) -> Tuple[str, Optional[str]]:
    """Returnează (status_code, exact_target_username)."""
    f_low = from_user.casefold()
    t_low = to_user_raw.strip().casefold()
    if not t_low or f_low == t_low:
        return "invalid", None
    now = time.time()
    with closing(db()) as conn, conn:
        target_row = conn.execute(
            "SELECT name FROM users WHERE name_lower = ?",
            (t_low,),
        ).fetchone()
        if not target_row:
            return "not_found", None
        exact_target = str(target_row["name"])

        existing = conn.execute(
            """SELECT id, from_lower, to_lower, status FROM friendships
               WHERE (from_lower = ? AND to_lower = ?) OR (from_lower = ? AND to_lower = ?)""",
            (f_low, t_low, t_low, f_low),
        ).fetchone()

        if existing:
            if existing["status"] == "accepted":
                return "already_friends", exact_target
            if existing["from_lower"] == t_low and existing["to_lower"] == f_low:
                # Celălalt utilizator trimisese deja cerere -> acceptăm automat
                conn.execute(
                    "UPDATE friendships SET status = 'accepted', updated_at = ? WHERE id = ?",
                    (now, existing["id"]),
                )
                return "auto_accepted", exact_target
            return "already_pending", exact_target

        conn.execute(
            """INSERT INTO friendships (from_user, from_lower, to_user, to_lower, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, 'pending', ?, ?)""",
            (from_user, f_low, exact_target, t_low, now, now),
        )
        return "sent", exact_target


def db_respond_friend_request(current_user: str, sender_raw: str, accept: bool) -> Optional[str]:
    c_low = current_user.casefold()
    s_low = sender_raw.strip().casefold()
    now = time.time()
    with closing(db()) as conn, conn:
        row = conn.execute(
            """SELECT id, from_user FROM friendships
               WHERE from_lower = ? AND to_lower = ? AND status = 'pending'""",
            (s_low, c_low),
        ).fetchone()
        if not row:
            return None
        exact_sender = str(row["from_user"])
        if accept:
            conn.execute(
                "UPDATE friendships SET status = 'accepted', updated_at = ? WHERE id = ?",
                (now, row["id"]),
            )
        else:
            conn.execute("DELETE FROM friendships WHERE id = ?", (row["id"],))
        return exact_sender


def db_remove_friendship(current_user: str, other_raw: str) -> None:
    c_low = current_user.casefold()
    o_low = other_raw.strip().casefold()
    with closing(db()) as conn, conn:
        conn.execute(
            """DELETE FROM friendships
               WHERE (from_lower = ? AND to_lower = ?) OR (from_lower = ? AND to_lower = ?)""",
            (c_low, o_low, o_low, c_low),
        )


# ---------- Modele Pydantic ----------

class Credentials(BaseModel):
    name: str
    password: str


class TokenPayload(BaseModel):
    token: str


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


async def broadcast_all(payload: Dict[str, Any], exclude: Optional[WebSocket] = None) -> int:
    async with state_lock:
        targets = [ws for ws in list(clients.keys()) if ws is not exclude]
    stale: List[WebSocket] = []
    delivered = 0
    for ws in targets:
        if await _send_safe(ws, payload):
            delivered += 1
        else:
            stale.append(ws)
    if stale:
        async with state_lock:
            for ws in stale:
                clients.pop(ws, None)
    return delivered


async def broadcast_to_room(room_code: str, payload: Dict[str, Any], exclude: Optional[WebSocket] = None) -> int:
    """Trimite evenimentul DOAR către clienții abonați la camera respectivă."""
    code = (room_code or "GLOBAL-0001").strip().upper()
    async with state_lock:
        targets = [
            ws for ws, meta in clients.items()
            if ws is not exclude and code in meta.get("rooms", set())
        ]
    stale: List[WebSocket] = []
    delivered = 0
    for ws in targets:
        if await _send_safe(ws, payload):
            delivered += 1
        else:
            stale.append(ws)
    if stale:
        async with state_lock:
            for ws in stale:
                clients.pop(ws, None)
    return delivered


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


async def push_profile_to_user(target_username: str, about_username: str) -> None:
    """Trimite profilul (avatar, culoare, nume afisat) al lui `about_username` catre `target_username`,
    ca sa apara corect in cereri de prietenie / lista de prieteni."""
    if not target_username or not about_username:
        return
    prof = await asyncio.to_thread(get_user_profile, about_username)
    if not prof:
        return
    await send_to_user(target_username, {
        "type": "profile_response",
        "username": about_username,
        "profile": prof,
    })


async def _online_usernames_snapshot() -> List[str]:
    async with state_lock:
        unique: Dict[str, str] = {}
        for meta in clients.values():
            uname = str(meta.get("name") or "")
            if uname:
                unique[uname.casefold()] = uname
        return sorted(unique.values(), key=lambda s: s.casefold())


async def _active_sockets_count() -> int:
    async with state_lock:
        return len(clients)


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
    sockets_count = await _active_sockets_count()
    return {
        "status": "ok",
        "version": "2.3.0",
        "online": len(online_users),
        "active_sockets": sockets_count,
    }


@app.get("/health")
async def health():
    def _ping_db():
        with closing(db()) as conn:
            conn.execute("SELECT 1").fetchone()

    try:
        await asyncio.to_thread(_ping_db)
        return {"status": "healthy", "db": "postgres" if USE_PG else "sqlite", "timestamp": time.time()}
    except Exception as exc:
        raise HTTPException(503, f"Baza de date indisponibilă: {exc}")


@app.get("/check")
async def check_name(name: str):
    """Verifică dacă un nume de utilizator este valid și deja înregistrat."""
    clean = (name or "").strip()
    if not NAME_RE.match(clean):
        return {"valid": False, "taken": False}

    def _query():
        with closing(db()) as conn:
            return conn.execute(
                "SELECT 1 FROM users WHERE name_lower = ?",
                (clean.casefold(),),
            ).fetchone()

    row = await asyncio.to_thread(_query)
    return {"valid": True, "taken": row is not None}


@app.post("/register")
async def register(creds: Credentials, request: Request):
    client_ip = request.client.host if request.client else ""
    await asyncio.to_thread(check_throttle, "", client_ip)
    name = clean_name(creds.name)
    if not MIN_PASSWORD <= len(creds.password) <= MAX_PASSWORD:
        raise HTTPException(
            400,
            f"Parola trebuie să aibă între {MIN_PASSWORD} și {MAX_PASSWORD} caractere.",
        )

    def _create_user():
        salt = os.urandom(16)
        pw_hash = hash_password(creds.password, salt)
        now = time.time()
        default_color = "#5e6ad2"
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
        token = new_token(name)
        profile = get_user_profile(name)
        return token, profile

    try:
        token, profile = await asyncio.to_thread(_create_user)
    except DB_INTEGRITY_ERRORS:
        await asyncio.to_thread(record_fail, "", client_ip)
        raise HTTPException(409, "Numele este deja folosit.")

    return {"name": name, "token": token, "profile": profile}


@app.post("/login")
async def login(creds: Credentials, request: Request):
    key = (creds.name or "").strip().casefold()
    client_ip = request.client.host if request.client else ""
    await asyncio.to_thread(check_throttle, key, client_ip)

    def _verify():
        with closing(db()) as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE name_lower = ?",
                (key,),
            ).fetchone()
        salt = row["salt"] if row else b"\x00" * 16
        candidate = hash_password((creds.password or "")[:MAX_PASSWORD], salt)
        if row is None or not hmac.compare_digest(candidate, row["pw_hash"]):
            record_fail(key, client_ip)
            return None
        clear_fail(key)
        token = new_token(row["name"])
        return {"name": row["name"], "token": token, "profile": _row_to_profile(row)}

    result = await asyncio.to_thread(_verify)
    if result is None:
        raise HTTPException(401, "Nume sau parolă greșită.")
    return result


@app.post("/logout")
async def logout(payload: TokenPayload):
    """Invalidează sesiunea/token-ul curent."""
    await asyncio.to_thread(revoke_token, payload.token)
    return {"status": "ok"}


@app.get("/profiles")
async def read_profiles(
    authorization: Optional[str] = Header(default=None),
    token: Optional[str] = Query(default=None),
):
    """Returnează profilurile prietenilor și ale utilizatorilor relevanți (autentificat)."""
    current_user = await asyncio.to_thread(require_auth_user, authorization, token)
    online_users = await _online_usernames_snapshot()

    def _fetch():
        social = get_user_social_state(current_user)
        targets = (
            [current_user]
            + social["friends"]
            + social["incoming_requests"]
            + social["outgoing_requests"]
            + online_users
        )
        return get_profiles_for_usernames(targets)

    profiles = await asyncio.to_thread(_fetch)
    return {
        "profiles": profiles,
        "by_username": {p["username"].casefold(): p for p in profiles},
    }


@app.get("/profile/{username}")
async def read_profile(
    username: str,
    authorization: Optional[str] = Header(default=None),
    token: Optional[str] = Query(default=None),
):
    """Returnează profilul complet al unui utilizator (necesită autentificare)."""
    await asyncio.to_thread(require_auth_user, authorization, token)
    profile = await asyncio.to_thread(get_user_profile, username)
    if not profile:
        raise HTTPException(404, "Utilizatorul nu a fost găsit.")
    return {"profile": profile}


@app.post("/profile/update")
async def update_profile(payload: ProfileUpdatePayload):
    """Actualizează profilul (nume afișat, status, bio, avatar, banner culoare/imagine/GIF, gradient)."""
    username = await asyncio.to_thread(resolve_token, payload.token)
    if not username:
        raise HTTPException(401, "Token invalid sau expirat. Reconectează-te.")

    def _apply_update():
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
                else:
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
        return get_user_profile(username)

    updated_profile = await asyncio.to_thread(_apply_update)
    await broadcast_all(_build_profile_event(username, updated_profile))
    return {"status": "ok", "profile": updated_profile}


@app.get("/messages/{room_code}")
async def get_room_messages(
    room_code: str,
    limit: int = Query(default=100, ge=1, le=MAX_HISTORY_PER_ROOM),
    include_deleted: bool = Query(default=True),
    authorization: Optional[str] = Header(default=None),
    token: Optional[str] = Query(default=None),
):
    """Returnează istoricul mesajelor dintr-o cameră (necesită autentificare)."""
    await asyncio.to_thread(require_auth_user, authorization, token)
    code = (room_code or "").strip().upper()
    if not ROOM_CODE_RE.match(code):
        raise HTTPException(400, "Cod de cameră invalid.")

    def _fetch():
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
        return [_message_row_to_dict(r) for r in reversed(rows)]

    items = await asyncio.to_thread(_fetch)
    return {"room_code": code, "messages": items}


@app.get("/rooms/{room_code}/members")
async def get_room_members(
    room_code: str,
    authorization: Optional[str] = Header(default=None),
    token: Optional[str] = Query(default=None),
):
    """Lista membrilor unei camere (aceeași pentru toți utilizatorii)."""
    await asyncio.to_thread(require_auth_user, authorization, token)
    code = (room_code or "").strip().upper()
    if not ROOM_CODE_RE.match(code):
        raise HTTPException(400, "Cod de cameră invalid.")
    members = await asyncio.to_thread(db_get_room_members, code)
    return {"room_code": code, "members": members}


@app.get("/rooms/{room_code}/avatar")
async def get_room_avatar(
    room_code: str,
    authorization: Optional[str] = Header(default=None),
    token: Optional[str] = Query(default=None),
):
    """Poza camerei (None daca nu are)."""
    await asyncio.to_thread(require_auth_user, authorization, token)
    code = (room_code or "").strip().upper()
    if not ROOM_CODE_RE.match(code):
        raise HTTPException(400, "Cod de cameră invalid.")
    avatar = await asyncio.to_thread(db_get_room_avatar, code)
    owner = await asyncio.to_thread(db_get_room_owner, code)
    return {"room_code": code, "avatar_b64": avatar, "owner": owner}


@app.post("/messages/delete")
async def delete_message_http(payload: DeleteMessagePayload):
    """Șterge un mesaj după ID și anunță doar clienții din camera respectivă."""
    username = await asyncio.to_thread(resolve_token, payload.token)
    if not username:
        raise HTTPException(401, "Token invalid sau expirat.")
    msg_id = (payload.message_id or "").strip()
    if not msg_id:
        raise HTTPException(400, "Lipsește message_id.")

    def _delete_db():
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
            return row["room_code"], now

    room_code, now = await asyncio.to_thread(_delete_db)
    event = {
        "type": "message_deleted",
        "message_id": msg_id,
        "room_code": room_code,
        "deleted_by": username,
        "deleted_at": now,
    }
    await broadcast_to_room(room_code, event)
    return {"status": "ok", **event}


@app.post("/ping")
async def send_ping_http(payload: PingPayload):
    """Trimite un ping într-o cameră sau către un anumit utilizator."""
    username = await asyncio.to_thread(resolve_token, payload.token)
    if not username:
        raise HTTPException(401, "Token invalid sau expirat.")
    room_code = (payload.room_code or "GLOBAL-0001").strip().upper()
    if not ROOM_CODE_RE.match(room_code):
        room_code = "GLOBAL-0001"
    note = (payload.note or "").strip()[:200]
    target = (payload.target_username or "").strip() or None
    now = time.time()
    time_str = time.strftime("%H:%M", time.localtime(now))
    prof = await asyncio.to_thread(get_user_profile, username)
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
        delivered = await broadcast_to_room(room_code, ping_event)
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
    row = conn.execute("SELECT * FROM messages WHERE id = ?", (clean_id,)).fetchone()
    if row:
        return row, False

    room_code = (fallback_room or "GLOBAL-0001").strip().upper()
    clean_hint = (text_hint or "").strip()
    clean_time = (time_hint or "").strip()

    if clean_hint:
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
    resolved_id = clean_id or uuid.uuid4().hex[:14]

    def _db_del():
        with closing(db()) as conn, conn:
            row, matched_fb = _resolve_message_for_delete(
                conn=conn,
                clean_id=clean_id,
                sender_name=sender_name,
                fallback_room=room_code,
                text_hint=text_hint,
                time_hint=time_hint,
            )
            if not row:
                return False, False, matched_fb, resolved_id, room_code
            r_id = row["id"]
            r_code = row["room_code"]
            if row["sender_lower"] != sender_name.casefold():
                return True, False, matched_fb, r_id, r_code
            conn.execute(
                """UPDATE messages
                   SET deleted = 1, deleted_by = ?, text = '', attachment_json = NULL, edited_at = ?
                   WHERE id = ?""",
                (sender_name, now, r_id),
            )
            return True, True, matched_fb, r_id, r_code

    found, authorized, matched_by_fallback, resolved_id, room_code = await asyncio.to_thread(_db_del)

    if not found:
        if not clean_id and not (text_hint or "").strip():
            return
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
        await broadcast_to_room(room_code, event_payload)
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

    await broadcast_to_room(room_code, event_payload)


async def _handle_ping_event(
    websocket: WebSocket,
    sender_name: str,
    data: Dict[str, Any],
) -> None:
    if not await allow_ws_action(sender_name.casefold(), "ping", max_calls=8, window_sec=10.0):
        await _send_safe(websocket, {
            "type": "error",
            "code": "RATE_LIMITED",
            "message": "Trimiți ping-uri prea des. Încearcă din nou în câteva secunde.",
        })
        return

    raw_room = str(data.get("room_code") or "GLOBAL-0001").strip().upper()
    room_code = raw_room if ROOM_CODE_RE.match(raw_room) else "GLOBAL-0001"
    target = str(data.get("target_username") or "").strip() or None
    note = str(data.get("note") or data.get("text") or "").strip()[:200]
    now = time.time()
    time_str = str(data.get("time") or time.strftime("%H:%M", time.localtime(now)))[:8]

    prof = await asyncio.to_thread(get_user_profile, sender_name)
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
        await _send_safe(websocket, ping_payload)
    else:
        await broadcast_to_room(room_code, ping_payload)


async def _handle_profile_sync_ws(
    websocket: WebSocket,
    sender_name: str,
    data: Dict[str, Any],
) -> None:
    """Permite actualizarea profilului direct prin WebSocket și anunță clienții."""
    if not await allow_ws_action(sender_name.casefold(), "profile", max_calls=6, window_sec=15.0):
        await _send_safe(websocket, {
            "type": "error",
            "code": "RATE_LIMITED",
            "message": "Prea multe actualizări de profil într-un interval scurt.",
        })
        return

    def _update_db():
        current = get_user_profile(sender_name)
        if not current:
            return None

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
        elif "avatar_b64" in data and data.get("avatar_b64") is not None:
            san_av = sanitize_media_b64(data.get("avatar_b64"), MAX_AVATAR_B64)
            avatar_b64 = san_av if san_av else current["avatar_b64"]
        else:
            avatar_b64 = current["avatar_b64"]

        banner_color = sanitize_hex_color(data.get("banner_color"), current["banner_color"])
        if data.get("clear_banner"):
            banner_b64 = None
            banner_kind = "color"
        elif "banner_b64" in data and data.get("banner_b64") is not None:
            san_ban = sanitize_media_b64(data.get("banner_b64"), MAX_BANNER_B64)
            banner_b64 = san_ban if san_ban else current["banner_b64"]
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
        return get_user_profile(sender_name)

    updated = await asyncio.to_thread(_update_db)
    if not updated:
        return
    await broadcast_all(_build_profile_event(sender_name, updated))
    await _send_safe(websocket, {"type": "profile_saved", "profile": updated})


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, token: str = ""):
    # Acceptăm atât handshake prin primul mesaj {"type": "auth", "token": ...}, cât și fallback ?token=
    await websocket.accept()
    resolved_user: Optional[str] = None
    initial_rooms: Set[str] = {"GLOBAL-0001"}

    if token and token.strip():
        resolved_user = await asyncio.to_thread(resolve_token, token.strip())
    else:
        try:
            first_raw = await asyncio.wait_for(websocket.receive_text(), timeout=10.0)
            first_data = json.loads(first_raw)
            if isinstance(first_data, dict) and first_data.get("type") == "auth":
                auth_tok = str(first_data.get("token") or "").strip()
                resolved_user = await asyncio.to_thread(resolve_token, auth_tok)
                raw_rooms = first_data.get("rooms")
                if isinstance(raw_rooms, list):
                    for rc in raw_rooms[:50]:
                        if isinstance(rc, str) and ROOM_CODE_RE.match(rc.strip().upper()):
                            initial_rooms.add(rc.strip().upper())
        except Exception:
            resolved_user = None

    if resolved_user is None:
        await websocket.close(code=1008)
        return

    name = resolved_user
    session_id = uuid.uuid4().hex[:12]
    user_lower = name.casefold()
    async with state_lock:
        clients[websocket] = {
            "name": name,
            "session_id": session_id,
            "rooms": initial_rooms,
            "connected_at": time.time(),
        }

    print(f"{name} s-a conectat ({session_id}). Sockets active: {len(clients)}")
    _new_rooms = await asyncio.to_thread(db_add_room_members, name, sorted(initial_rooms))
    await _announce_new_member(name, _new_rooms)

    def _load_welcome_data():
        prof = get_user_profile(name)
        social = get_user_social_state(name)
        relevant_users = [name] + social["friends"] + social["incoming_requests"] + social["outgoing_requests"]
        profiles = get_profiles_for_usernames(relevant_users)
        return prof, social, profiles

    prof, social, relevant_profiles = await asyncio.to_thread(_load_welcome_data)
    await _send_safe(websocket, {
        "type": "welcome",
        "username": name,
        "session_id": session_id,
        "profile": prof,
        "profiles": relevant_profiles,
        "social": social,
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

            # Gestionare abonare la camere (izolare trafic per cameră)
            if msg_type == "sync_rooms":
                raw_rooms = data.get("rooms")
                if isinstance(raw_rooms, list):
                    valid_rooms = {"GLOBAL-0001"}
                    for rc in raw_rooms[:50]:
                        if isinstance(rc, str) and ROOM_CODE_RE.match(rc.strip().upper()):
                            valid_rooms.add(rc.strip().upper())
                    gone_rooms = await asyncio.to_thread(db_deleted_rooms, sorted(valid_rooms))
                    for gr in gone_rooms:
                        valid_rooms.discard(gr)
                        await _send_safe(websocket, {"type": "room_deleted", "room_code": gr, "by": ""})
                    async with state_lock:
                        if websocket in clients:
                            clients[websocket]["rooms"] = valid_rooms
                    _nr = await asyncio.to_thread(db_add_room_members, name, sorted(valid_rooms))
                    await _announce_new_member(name, _nr)
                continue

            if msg_type == "join_room":
                rc = str(data.get("room_code") or "").strip().upper()
                if ROOM_CODE_RE.match(rc):
                    if await asyncio.to_thread(db_deleted_rooms, [rc]):
                        await _send_safe(websocket, {"type": "room_deleted", "room_code": rc, "by": ""})
                        continue
                    async with state_lock:
                        if websocket in clients:
                            clients[websocket]["rooms"].add(rc)
                    _nr = await asyncio.to_thread(db_add_room_members, name, [rc])
                    await _announce_new_member(name, _nr)
                continue

            if msg_type == "leave_room":
                rc = str(data.get("room_code") or "").strip().upper()
                if rc and rc != "GLOBAL-0001":
                    async with state_lock:
                        if websocket in clients:
                            clients[websocket]["rooms"].discard(rc)
                    leave_res = await asyncio.to_thread(db_leave_room, name, rc)
                    if leave_res.get("deleted"):
                        await _broadcast_room_deleted(rc, name)
                    elif leave_res.get("new_owner"):
                        await broadcast_to_room(
                            rc, {"type": "room_owner_changed", "room_code": rc, "owner": leave_res["new_owner"]}
                        )
                continue

            if msg_type == "delete_room":
                rc = str(data.get("room_code") or "").strip().upper()
                if not ROOM_CODE_RE.match(rc) or rc == "GLOBAL-0001":
                    continue
                if not await allow_ws_action(name.casefold(), "room_admin", max_calls=5, window_sec=15.0):
                    continue
                if not await asyncio.to_thread(db_is_room_owner, rc, name):
                    await _send_safe(websocket, {
                        "type": "room_action_denied",
                        "room_code": rc,
                        "owner": await asyncio.to_thread(db_get_room_owner, rc),
                    })
                    continue
                await asyncio.to_thread(db_delete_room, rc, name)
                await _broadcast_room_deleted(rc, name)
                continue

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

            if msg_type == "room_avatar_set":
                rc = str(data.get("room_code") or "").strip().upper()
                if not ROOM_CODE_RE.match(rc):
                    continue
                async with state_lock:
                    in_room = websocket in clients and rc in clients[websocket].get("rooms", set())
                if not in_room:
                    continue
                if not await allow_ws_action(name.casefold(), "profile", max_calls=6, window_sec=15.0):
                    continue
                room_owner = await asyncio.to_thread(db_get_room_owner, rc)
                if not await asyncio.to_thread(db_is_room_owner, rc, name):
                    current_av = await asyncio.to_thread(db_get_room_avatar, rc)
                    await _send_safe(websocket, {
                        "type": "room_avatar_denied",
                        "room_code": rc,
                        "owner": room_owner,
                        "avatar_b64": current_av,
                    })
                    continue
                raw_av = data.get("avatar_b64")
                if isinstance(raw_av, str) and raw_av.strip():
                    clean_av = sanitize_media_b64(raw_av, MAX_AVATAR_B64, allowed_kinds={"image"})
                    if not clean_av:
                        continue
                else:
                    clean_av = None
                await asyncio.to_thread(db_set_room_avatar, rc, clean_av, name)
                await broadcast_to_room(
                    rc,
                    {"type": "room_avatar_updated", "room_code": rc, "avatar_b64": clean_av, "by": name, "owner": room_owner},
                )
                continue

            if msg_type == "ping":
                await _handle_ping_event(websocket, name, data)
                continue

            if msg_type in ("profile_update", "update_profile"):
                await _handle_profile_sync_ws(websocket, name, data)
                continue

            if msg_type == "get_profile":
                target_u = str(data.get("username") or "").strip()
                target_prof = await asyncio.to_thread(get_user_profile, target_u) if target_u else None
                await _send_safe(websocket, {
                    "type": "profile_response",
                    "username": target_u,
                    "profile": target_prof,
                })
                continue

            if msg_type == "friend_remove":
                target_u = str(data.get("username") or "").strip()
                if target_u:
                    await asyncio.to_thread(db_remove_friendship, name, target_u)
                    await send_to_user(target_u, {
                        "type": "friend_removed",
                        "by": name,
                    })
                continue

            if not await allow_ws_action(user_lower, "chat", max_calls=20, window_sec=10.0):
                await _send_safe(websocket, {
                    "type": "error",
                    "code": "RATE_LIMITED",
                    "message": "Trimiți mesaje prea repede. Așteaptă câteva secunde.",
                })
                continue

            raw_text = data.get("text")
            text = raw_text.strip()[:MAX_TEXT] if isinstance(raw_text, str) else ""
            attachment = sanitize_attachment(data.get("attachment"))
            if not text and not attachment:
                continue

            time_str = data.get("time")
            if not isinstance(time_str, str) or len(time_str) > 8:
                time_str = time.strftime("%H:%M")

            # Gestionare cereri de prietenie persistate în SQLite (funcționează și offline)
            friend_req_m = re.match(r"^\[FRIEND_REQ:([^\]]+)\]$", text)
            if friend_req_m:
                target_user = friend_req_m.group(1).strip()
                status_res, exact_target = await asyncio.to_thread(db_send_friend_request, name, target_user)
                if exact_target:
                    if status_res == "auto_accepted":
                        await push_profile_to_user(exact_target, name)
                        await push_profile_to_user(name, exact_target)
                        await send_to_user(exact_target, {
                            "type": "chat",
                            "id": uuid.uuid4().hex[:14],
                            "name": name,
                            "display_name": name,
                            "text": f"[FRIEND_ACC:{exact_target}]",
                            "time": time_str,
                        })
                        await _send_safe(websocket, {
                            "type": "chat",
                            "id": uuid.uuid4().hex[:14],
                            "name": exact_target,
                            "display_name": exact_target,
                            "text": f"[FRIEND_ACC:{name}]",
                            "time": time_str,
                        })
                    elif status_res in ("sent", "already_pending"):
                        await push_profile_to_user(exact_target, name)
                        await send_to_user(exact_target, {
                            "type": "chat",
                            "id": uuid.uuid4().hex[:14],
                            "name": name,
                            "display_name": name,
                            "text": f"[FRIEND_REQ:{exact_target}]",
                            "time": time_str,
                        })
                continue

            friend_acc_m = re.match(r"^\[FRIEND_ACC:([^\]]+)\]$", text)
            if friend_acc_m:
                target_user = friend_acc_m.group(1).strip()
                exact_sender = await asyncio.to_thread(db_respond_friend_request, name, target_user, True)
                if exact_sender:
                    await push_profile_to_user(exact_sender, name)
                    await send_to_user(exact_sender, {
                        "type": "chat",
                        "id": uuid.uuid4().hex[:14],
                        "name": name,
                        "display_name": name,
                        "text": f"[FRIEND_ACC:{exact_sender}]",
                        "time": time_str,
                    })
                continue

            friend_dec_m = re.match(r"^\[FRIEND_DEC:([^\]]+)\]$", text)
            if friend_dec_m:
                target_user = friend_dec_m.group(1).strip()
                await asyncio.to_thread(db_respond_friend_request, name, target_user, False)
                continue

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

            if room_code != "GLOBAL-0001" and await asyncio.to_thread(db_deleted_rooms, [room_code]):
                await _send_safe(websocket, {"type": "room_deleted", "room_code": room_code, "by": ""})
                continue

            async with state_lock:
                if websocket in clients:
                    clients[websocket]["rooms"].add(room_code)
            _nr = await asyncio.to_thread(db_add_room_members, name, [room_code])
            await _announce_new_member(name, _nr)

            requested_id = str(data.get("id") or data.get("message_id") or "").strip()
            now_ts = time.time()
            mentions = extract_mentions(clean_text)

            def _save_message_db():
                latest_prof = get_user_profile(name)
                disp = data.get("display_name")
                if isinstance(disp, str) and disp.strip():
                    disp = disp.strip()[:MAX_DISPLAY_NAME]
                elif latest_prof:
                    disp = latest_prof["display_name"]
                else:
                    disp = name

                av_b64 = sanitize_media_b64(data.get("avatar_b64"), MAX_AVATAR_B64)
                if av_b64 is None and latest_prof:
                    av_b64 = latest_prof["avatar_b64"]

                m_id = requested_id if requested_id else uuid.uuid4().hex[:14]
                with closing(db()) as conn, conn:
                    existing = conn.execute(
                        "SELECT sender_lower FROM messages WHERE id = ?",
                        (m_id,),
                    ).fetchone()
                    if existing is None:
                        conn.execute(
                            """INSERT INTO messages (
                                id, room_code, sender_name, sender_lower, display_name,
                                text, time_str, created_at, edited_at, attachment_json,
                                mentions_json, deleted, deleted_by
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, 0, NULL)""",
                            (
                                m_id,
                                room_code,
                                name,
                                user_lower,
                                disp,
                                clean_text,
                                time_str,
                                now_ts,
                                json.dumps(attachment, ensure_ascii=False) if attachment else None,
                                json.dumps(mentions, ensure_ascii=False),
                            ),
                        )
                        _prune_room_history(conn, room_code)
                        return True, m_id, disp, av_b64, latest_prof
                    elif str(existing["sender_lower"]) != user_lower:
                        m_id = uuid.uuid4().hex[:14]
                        conn.execute(
                            """INSERT INTO messages (
                                id, room_code, sender_name, sender_lower, display_name,
                                text, time_str, created_at, edited_at, attachment_json,
                                mentions_json, deleted, deleted_by
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, 0, NULL)""",
                            (
                                m_id,
                                room_code,
                                name,
                                user_lower,
                                disp,
                                clean_text,
                                time_str,
                                now_ts,
                                json.dumps(attachment, ensure_ascii=False) if attachment else None,
                                json.dumps(mentions, ensure_ascii=False),
                            ),
                        )
                        _prune_room_history(conn, room_code)
                        return True, m_id, disp, av_b64, latest_prof
                    return False, m_id, disp, av_b64, latest_prof

            inserted_new, msg_id, display_name, avatar_b64, latest_prof = await asyncio.to_thread(_save_message_db)

            if not inserted_new:
                await _send_safe(websocket, {
                    "type": "message_ack",
                    "client_temp_id": data.get("client_temp_id") or requested_id,
                    "message_id": msg_id,
                    "room_code": room_code,
                    "created_at": now_ts,
                    "duplicate": True,
                })
                continue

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

            # Trimitem mesajul DOAR membrilor din camera respectivă
            await broadcast_to_room(room_code, payload_out, exclude=websocket)
            await _send_safe(websocket, {
                "type": "message_ack",
                "client_temp_id": data.get("client_temp_id") or requested_id,
                "message_id": msg_id,
                "room_code": room_code,
                "created_at": now_ts,
            })

            if mentions:
                async with state_lock:
                    room_subscribers = {
                        str(meta.get("name", "")).casefold()
                        for meta in clients.values()
                        if room_code in meta.get("rooms", set())
                    }
                for mentioned_user in mentions:
                    if mentioned_user.casefold() != user_lower and mentioned_user.casefold() in room_subscribers:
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
            ws_rate_state.pop(user_lower, None)
        print(f"{name} s-a deconectat ({session_id}). Sockets active: {len(clients)}")
        await _broadcast_presence()
