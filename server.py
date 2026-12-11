import base64
import html as _html
import json
import math
import os
import re
import secrets
import string
import sys
import time as _time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from PyQt6.QtCore import (
    QBuffer, QByteArray, QEasingCurve, QIODevice, QPoint, QPropertyAnimation, QRectF, QSize, Qt,
    QThread, QTimer, pyqtSignal,
)
from PyQt6.QtGui import (
    QAction, QBitmap, QColor, QIcon, QImage, QLinearGradient, QMovie, QPainter, QPainterPath,
    QPalette, QPen, QPixmap, QRadialGradient, QRegion,
)
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QDialog, QFileDialog, QFrame, QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QInputDialog,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

# Server configuration (Render)
API_URL = os.environ.get("MULTICHAT_API_URL", "https://multichat-kd3d.onrender.com").rstrip("/")
WS_URL = os.environ.get("MULTICHAT_WS_URL", "wss://multichat-kd3d.onrender.com/ws").rstrip("/")
# Limita implicita a bibliotecii websockets este 1 MiB; profilele cu banner/avatar mari o depasesc
# si conexiunea se inchide (1009) => "Disconnected". Ridicam limita.
WS_MAX_MESSAGE = 32 * 1024 * 1024

# Versiunile noi de "websockets" avertizeaza ca connect() ar trebui folosit cu "with"; folosirea noastra e intentionata.
import warnings
warnings.filterwarnings("ignore", message=r"connect\(\) must be used as a context manager", category=DeprecationWarning)


def open_ws_verified(url, open_timeout=20, wait=20):
    """Deschide WS si asteapta primul mesaj ("welcome"). Serverul accepta conexiunea si abia apoi
    o inchide (1008) daca tokenul e invalid, deci fara asta un token expirat pare "Connected"."""
    ws = open_ws(url, open_timeout)
    try:
        first = ws.recv(timeout=wait)
    except Exception:
        try:
            ws.close()
        except Exception:
            pass
        raise
    ws._prefetched = [first]
    return ws


def ws_close_code(exc):
    rcvd = getattr(exc, "rcvd", None)
    return getattr(rcvd, "code", None)


def open_ws(url, open_timeout=30):
    """Deschide WebSocket cu limita mare de mesaj si keepalive tolerant (fallback pentru versiuni vechi)."""
    try:
        return connect(url, open_timeout=open_timeout, max_size=WS_MAX_MESSAGE,
                       ping_interval=20, ping_timeout=120)
    except TypeError:
        return connect(url, open_timeout=open_timeout, max_size=WS_MAX_MESSAGE)

# Local storage in ~/ChatApp
DATA_DIR = Path.home() / "ChatApp"
SETTINGS_FILE = DATA_DIR / "settings.json"
SESSION_FILE = DATA_DIR / "session.json"
MAX_HISTORY = 500

# Validation rules
NAME_RE = re.compile(r"^[\w.\-]{3,20}$")
NAME_RULES = "3–20 characters: letters, numbers, underscore, dot, or hyphen (no spaces)."
MIN_PASSWORD = 6

# Refined Slate & Indigo Professional Palette (Polished UI)
BG_BASE = "#090b0f"
BG_SURFACE = "#10131b"
BG_CARD = "#151923"
BG_ELEVATED = "#1d222f"
BG_HOVER = "#252b3b"
BORDER_SUBTLE = "#202636"
BORDER_STRONG = "#313a50"

ACCENT = "#5e6ad2"
ACCENT_HOVER = "#727ef5"
ACCENT_SUBTLE = "rgba(94, 106, 210, 0.16)"

SUCCESS = "#2ea043"
DANGER = "#e5484d"
WARNING = "#f5a623"

TEXT_PRIMARY = "#f3f4f6"
TEXT_SECONDARY = "#9ca3af"
TEXT_MUTED = "#6b7280"

AVATAR_COLORS = ["#6366f1", "#0ea5e9", "#10b981", "#f59e0b", "#a855f7", "#ec4899"]
QUICK_STATUSES = ["Available", "In a meeting", "Focusing", "Away"]

MAX_MEDIA_BYTES = 1_800_000
MAX_GIF_BYTES = 10 * 1024 * 1024  # GIF maxim 10 MB


# ---------- Custom Crisp Vector Icons (Zero Emojis) ----------

def make_vector_icon(kind, color="#9ca3af", size=18):
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    pen = QPen(QColor(color))
    pen.setWidthF(1.7)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)

    m = 3.0
    w = size - 2 * m

    if kind == "logo":
        painter.setBrush(QColor(ACCENT))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(1, 1, size - 2, size - 2), 6, 6)
        p_white = QPen(QColor("#ffffff"))
        p_white.setWidthF(1.8)
        p_white.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(p_white)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        path.addRoundedRect(QRectF(5, 5.5, size - 10, size - 12), 3, 3)
        painter.drawPath(path)
        painter.drawLine(int(size * 0.35), int(size - 6.5), int(size * 0.28), int(size - 4))

    elif kind == "home":
        path = QPainterPath()
        path.moveTo(size / 2, m)
        path.lineTo(size - m, size * 0.45)
        path.lineTo(size - m - 2, size * 0.45)
        path.lineTo(size - m - 2, size - m)
        path.lineTo(m + 2, size - m)
        path.lineTo(m + 2, size * 0.45)
        path.lineTo(m, size * 0.45)
        path.closeSubpath()
        painter.drawPath(path)

    elif kind == "users":
        painter.drawEllipse(QRectF(m + 1.5, m + 0.5, 5.5, 5.5))
        arc1 = QPainterPath()
        arc1.moveTo(m, size - m)
        arc1.quadTo(m + 4.2, size * 0.56, m + 8.5, size - m)
        painter.drawPath(arc1)
        painter.drawEllipse(QRectF(size - m - 6, m + 1.5, 4.5, 4.5))
        arc2 = QPainterPath()
        arc2.moveTo(size - m - 6.5, size - m)
        arc2.quadTo(size - m - 3, size * 0.62, size - m, size - m)
        painter.drawPath(arc2)

    elif kind == "sliders":
        y1, y2, y3 = size * 0.28, size * 0.52, size * 0.76
        painter.drawLine(int(m), int(y1), int(size - m), int(y1))
        painter.drawLine(int(m), int(y2), int(size - m), int(y2))
        painter.drawLine(int(m), int(y3), int(size - m), int(y3))
        painter.setBrush(QColor(BG_SURFACE))
        painter.drawEllipse(QRectF(size * 0.62 - 2.4, y1 - 2.4, 4.8, 4.8))
        painter.drawEllipse(QRectF(size * 0.36 - 2.4, y2 - 2.4, 4.8, 4.8))
        painter.drawEllipse(QRectF(size * 0.68 - 2.4, y3 - 2.4, 4.8, 4.8))

    elif kind == "photo":
        painter.drawRoundedRect(QRectF(m, m + 1, w, w - 1), 2.5, 2.5)
        painter.drawEllipse(QRectF(m + 3, m + 4, 3.2, 3.2))
        hills = QPainterPath()
        hills.moveTo(m + 1.5, size - m - 0.5)
        hills.lineTo(m + w * 0.42, size * 0.58)
        hills.lineTo(m + w * 0.65, size * 0.72)
        hills.lineTo(m + w * 0.85, size * 0.52)
        hills.lineTo(size - m - 1.5, size - m - 0.5)
        painter.drawPath(hills)

    elif kind == "plus":
        c = size / 2
        painter.drawLine(int(c), int(m + 1), int(c), int(size - m - 1))
        painter.drawLine(int(m + 1), int(c), int(size - m - 1), int(c))

    elif kind == "key":
        painter.drawEllipse(QRectF(m, m + 2, 6.5, 6.5))
        painter.drawLine(int(m + 6.5), int(m + 5.2), int(size - m), int(m + 5.2))
        painter.drawLine(int(size - m - 2), int(m + 5.2), int(size - m - 2), int(m + 8.5))
        painter.drawLine(int(size - m), int(m + 5.2), int(size - m), int(m + 8.5))

    elif kind == "copy":
        painter.drawRoundedRect(QRectF(m + 3, m, w - 3, w - 3), 2, 2)
        painter.drawLine(int(m), int(m + 3), int(m), int(size - m))
        painter.drawLine(int(m), int(size - m), int(size - m - 3), int(size - m))

    elif kind == "hash":
        painter.drawLine(int(m + 3), int(m), int(m + 1.5), int(size - m))
        painter.drawLine(int(size - m - 1.5), int(m), int(size - m - 3), int(size - m))
        painter.drawLine(int(m), int(m + 4), int(size - m), int(m + 4))
        painter.drawLine(int(m), int(size - m - 4), int(size - m), int(size - m - 4))

    elif kind == "send":
        path = QPainterPath()
        path.moveTo(m, m + 1)
        path.lineTo(size - m, size / 2)
        path.lineTo(m, size - m - 1)
        path.lineTo(m + 2.5, size / 2)
        path.closeSubpath()
        painter.drawPath(path)

    elif kind == "logout":
        painter.drawLine(int(m + 5), int(m), int(m), int(m))
        painter.drawLine(int(m), int(m), int(m), int(size - m))
        painter.drawLine(int(m), int(size - m), int(m + 5), int(size - m))
        c = size / 2
        painter.drawLine(int(m + 4), int(c), int(size - m), int(c))
        painter.drawLine(int(size - m - 3), int(c - 3), int(size - m), int(c))
        painter.drawLine(int(size - m - 3), int(c + 3), int(size - m), int(c))

    elif kind == "search":
        painter.drawEllipse(QRectF(m, m, 8.5, 8.5))
        painter.drawLine(int(m + 7.5), int(m + 7.5), int(size - m), int(size - m))

    elif kind == "smile":
        painter.drawEllipse(QRectF(m, m, w, w))
        painter.setBrush(QColor(color))
        painter.drawEllipse(QRectF(size * 0.36, size * 0.38, 2.0, 2.0))
        painter.drawEllipse(QRectF(size * 0.58, size * 0.38, 2.0, 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        smile_path = QPainterPath()
        smile_path.moveTo(size * 0.33, size * 0.58)
        smile_path.quadTo(size * 0.50, size * 0.74, size * 0.67, size * 0.58)
        painter.drawPath(smile_path)

    elif kind == "gif":
        painter.drawRoundedRect(QRectF(m - 0.5, m + 2, w + 1, w - 4), 3, 3)
        painter.drawLine(int(size * 0.38), int(m + 5.5), int(size * 0.38), int(size - m - 5.5))
        painter.drawLine(int(size * 0.62), int(m + 5.5), int(size * 0.62), int(size - m - 5.5))

    painter.end()
    return QIcon(pixmap)


# ---------- Local Storage & Image Helpers ----------

def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def size_setting(settings, key, default):
    value = settings.get(key, default)
    return value if isinstance(value, int) and 400 <= value <= 4000 else default


def generate_chat_code():
    alphabet = string.ascii_uppercase + string.digits
    part1 = "".join(secrets.choice(alphabet) for _ in range(4))
    part2 = "".join(secrets.choice(alphabet) for _ in range(4))
    return f"{part1}-{part2}"


def image_file_to_b64(file_path, max_px=256):
    img = QImage(file_path)
    if img.isNull():
        return None
    scaled = img.scaled(
        max_px,
        max_px,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    if scaled.width() > max_px or scaled.height() > max_px:
        x = max(0, (scaled.width() - max_px) // 2)
        y = max(0, (scaled.height() - max_px) // 2)
        scaled = scaled.copy(x, y, min(max_px, scaled.width()), min(max_px, scaled.height()))

    byte_array = QByteArray()
    buf = QBuffer(byte_array)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    scaled.save(buf, "PNG")
    buf.close()
    return base64.b64encode(bytes(byte_array)).decode("ascii")


def b64_to_circular_pixmap(b64_str, size):
    if not b64_str or not isinstance(b64_str, str):
        return None
    try:
        raw = base64.b64decode(b64_str, validate=True)
    except Exception:
        return None
    img = QImage()
    if not img.loadFromData(raw):
        return None

    scaled = img.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    if scaled.width() > size or scaled.height() > size:
        x = max(0, (scaled.width() - size) // 2)
        y = max(0, (scaled.height() - size) // 2)
        scaled = scaled.copy(x, y, size, size)

    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addEllipse(QRectF(0, 0, size, size))
    painter.setClipPath(path)
    painter.drawImage(0, 0, scaled)
    painter.end()
    return out


def prepare_media_attachment(file_path, max_dim=480):
    path_obj = Path(file_path)
    if not path_obj.exists() or not path_obj.is_file():
        return None, "File not found."
    ext = path_obj.suffix.lower()
    try:
        raw = path_obj.read_bytes()
    except OSError:
        return None, "Unable to read the selected file."

    if ext == ".gif":
        if len(raw) > MAX_GIF_BYTES:
            return None, "GIF file is too large (max 10 MB)."
        test_img = QImage()
        if not test_img.loadFromData(raw):
            return None, "Invalid GIF file."
        return {
            "kind": "gif",
            "name": path_obj.name,
            "data_b64": base64.b64encode(raw).decode("ascii"),
        }, None

    img = QImage(file_path)
    if img.isNull():
        return None, "Unsupported or corrupted image file."
    if img.width() > max_dim or img.height() > max_dim:
        img = img.scaled(
            max_dim,
            max_dim,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    byte_array = QByteArray()
    buf = QBuffer(byte_array)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    png_bytes = bytes(byte_array)
    if len(png_bytes) > MAX_MEDIA_BYTES:
        scaled_sm = img.scaled(
            320,
            320,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        ba2 = QByteArray()
        buf2 = QBuffer(ba2)
        buf2.open(QIODevice.OpenModeFlag.WriteOnly)
        scaled_sm.save(buf2, "PNG")
        buf2.close()
        png_bytes = bytes(ba2)
    return {
        "kind": "image",
        "name": path_obj.name,
        "data_b64": base64.b64encode(png_bytes).decode("ascii"),
    }, None


def _strip_b64_prefix(b64_str):
    s = b64_str.strip()
    if s.startswith("data:") and ";base64," in s:
        s = s.split(";base64,", 1)[1].strip()
    return s


def b64_to_scaled_pixmap(b64_str, max_w=320, max_h=240):
    if not b64_str or not isinstance(b64_str, str):
        return None
    clean_b64 = _strip_b64_prefix(b64_str)
    try:
        raw = base64.b64decode(clean_b64, validate=False)
    except Exception:
        return None
    img = QImage()
    if not img.loadFromData(raw):
        return None
    pm = QPixmap.fromImage(img)
    if pm.isNull():
        return None
    if pm.width() > max_w or pm.height() > max_h:
        pm = pm.scaled(
            max_w,
            max_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return pm


# ---------- Network & Workers ----------

class ApiError(Exception):
    pass


API_TOKEN = ""  # setat dupa autentificare; trimis ca Bearer (istoricul si membrii camerelor cer autentificare)


def api_call(method, path, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if API_TOKEN:
        headers["Authorization"] = "Bearer " + API_TOKEN
    request = urllib.request.Request(
        API_URL + path,
        data=data,
        method=method,
        headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = None
        try:
            detail = json.loads(error.read().decode("utf-8")).get("detail")
        except Exception:
            pass
        if not isinstance(detail, str):
            detail = f"Server error ({error.code})."
        raise ApiError(detail)
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ApiError(
            "Unable to connect to the server. If the server was sleeping, wait one minute and retry."
        )


class CheckWorker(QThread):
    result = pyqtSignal(str, object)

    def __init__(self, user_name):
        super().__init__()
        self.user_name = user_name

    def run(self):
        try:
            data = api_call("GET", "/check?name=" + quote(self.user_name))
            self.result.emit(self.user_name, bool(data.get("taken")))
        except Exception:
            self.result.emit(self.user_name, None)


class AuthWorker(QThread):
    success = pyqtSignal(str, object, str)
    failed = pyqtSignal(str)

    def __init__(self, mode, user_name, password):
        super().__init__()
        self.mode = mode
        self.user_name = user_name
        self.password = password

    def run(self):
        try:
            data = api_call(
                "POST", "/" + self.mode, {"name": self.user_name, "password": self.password}
            )
            token = str(data.get("token") or "")
            ws = open_ws(WS_URL + "?token=" + quote(token), open_timeout=30)
            self.success.emit(data["name"], ws, token)
        except ApiError as error:
            self.failed.emit(str(error))
        except Exception as error:
            self.failed.emit(f"Connection failed: {error}")


class AutoLoginWorker(QThread):
    success = pyqtSignal(str, object, str)
    failed = pyqtSignal(str)

    MIN_DISPLAY_SECONDS = 3.2

    def __init__(self, user_name, token="", password=""):
        super().__init__()
        self.user_name = user_name
        self.token = token
        self.password = password

    def _wait_remaining(self, start_ts):
        elapsed = _time.monotonic() - start_ts
        remaining = self.MIN_DISPLAY_SECONDS - elapsed
        if remaining > 0:
            self.msleep(int(remaining * 1000))

    def run(self):
        start_ts = _time.monotonic()
        try:
            active_token = self.token
            resolved_name = self.user_name
            if active_token:
                try:
                    ws = open_ws_verified(WS_URL + "?token=" + quote(active_token), open_timeout=20)
                    self._wait_remaining(start_ts)
                    self.success.emit(resolved_name, ws, active_token)
                    return
                except Exception:
                    pass  # token expirat/invalid -> incercam cu parola salvata
            if self.password:
                data = api_call(
                    "POST", "/login", {"name": self.user_name, "password": self.password}
                )
                resolved_name = data.get("name") or self.user_name
                active_token = str(data.get("token") or "")
                ws = open_ws_verified(WS_URL + "?token=" + quote(active_token), open_timeout=30)
                self._wait_remaining(start_ts)
                self.success.emit(resolved_name, ws, active_token)
                return
            self._wait_remaining(start_ts)
            self.failed.emit("Session expired.")
        except Exception as error:
            self._wait_remaining(start_ts)
            self.failed.emit(str(error))


class ReceiverThread(QThread):
    message_received = pyqtSignal(str)
    connection_lost = pyqtSignal(object)

    def __init__(self, ws):
        super().__init__()
        self.ws = ws

    def run(self):
        try:
            pre = list(getattr(self.ws, "_prefetched", []) or [])
            self.ws._prefetched = []
            for message in pre:
                self.message_received.emit(message)
            for message in self.ws:
                self.message_received.emit(message)
        except (ConnectionClosed, OSError) as exc:
            print(f"[ws] conexiune inchisa: {type(exc).__name__}: {exc}", file=sys.stderr)
        self.connection_lost.emit(self.ws)


class ReconnectWorker(QThread):
    success = pyqtSignal(object, str)
    failed = pyqtSignal(str)

    def __init__(self, token, user_name="", password=""):
        super().__init__()
        self.token = token
        self.user_name = user_name
        self.password = password

    def run(self):
        token = self.token
        try:
            ws = open_ws_verified(WS_URL + "?token=" + quote(token), open_timeout=20)
            self.success.emit(ws, token)
            return
        except Exception as exc:
            code = ws_close_code(exc) if isinstance(exc, ConnectionClosed) else None
            token_bad = code == 1008
        if token_bad:
            # Token expirat/invalid: ne reautentificam cu parola salvata, daca exista.
            if self.password and self.user_name:
                try:
                    data = api_call("POST", "/login", {"name": self.user_name, "password": self.password})
                    token = str(data.get("token") or "")
                    ws = open_ws_verified(WS_URL + "?token=" + quote(token), open_timeout=20)
                    self.success.emit(ws, token)
                    return
                except Exception:
                    pass
            self.failed.emit("auth")
            return
        self.failed.emit("network")


class RoomMembersWorker(QThread):
    loaded = pyqtSignal(str, list)
    failed = pyqtSignal(str, str)

    def __init__(self, room_code):
        super().__init__()
        self.room_code = room_code

    def run(self):
        try:
            data = api_call("GET", f"/rooms/{quote(self.room_code)}/members")
            members = data.get("members") if isinstance(data, dict) else None
            if isinstance(members, list):
                self.loaded.emit(self.room_code, [str(m) for m in members if isinstance(m, str)])
            else:
                self.failed.emit(self.room_code, "raspuns invalid")
        except Exception as exc:
            self.failed.emit(self.room_code, str(exc))


class RoomHistoryWorker(QThread):
    loaded = pyqtSignal(str, list)

    def __init__(self, room_code, limit=300):
        super().__init__()
        self.room_code = room_code
        self.limit = limit

    def run(self):
        try:
            data = api_call(
                "GET",
                f"/messages/{quote(self.room_code)}?limit={self.limit}&include_deleted=true",
            )
            msgs = data.get("messages") if isinstance(data, dict) else []
            if isinstance(msgs, list):
                self.loaded.emit(self.room_code, msgs)
        except Exception:
            pass


class RoomAvatarWorker(QThread):
    loaded = pyqtSignal(str, object, object)

    def __init__(self, room_code):
        super().__init__()
        self.room_code = room_code

    def run(self):
        try:
            data = api_call("GET", f"/rooms/{quote(self.room_code)}/avatar")
            av = data.get("avatar_b64") if isinstance(data, dict) else None
            owner = data.get("owner") if isinstance(data, dict) else None
            self.loaded.emit(
                self.room_code,
                av if isinstance(av, str) and av.strip() else None,
                owner if isinstance(owner, str) and owner.strip() else None,
            )
        except Exception:
            pass


# ---------- UI Helpers & Styling ----------

def _parse_msg_timestamp(entry, fallback_idx=0):
    if isinstance(entry, dict):
        ca = entry.get("created_at")
        if isinstance(ca, (int, float)) and ca > 0:
            return float(ca)
        t_str = str(entry.get("time") or "").strip()
        if ":" in t_str:
            parts = t_str.split(":")
            try:
                hh = int(parts[0])
                mm = int(parts[1][:2])
                if 0 <= hh <= 23 and 0 <= mm <= 59:
                    now_dt = datetime.now()
                    dt = now_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
                    return dt.timestamp()
            except ValueError:
                pass
    return float(fallback_idx)


def default_color_for(name):
    return AVATAR_COLORS[sum(ord(c) for c in name) % len(AVATAR_COLORS)]


def make_dark_palette():
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BG_BASE))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT_PRIMARY))
    palette.setColor(QPalette.ColorRole.Base, QColor(BG_CARD))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT_PRIMARY))
    palette.setColor(QPalette.ColorRole.Button, QColor(BG_ELEVATED))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT_PRIMARY))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(TEXT_MUTED))
    return palette


def make_label(text, color=TEXT_PRIMARY, weight=400, size=13, spacing=0):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    ls = f"letter-spacing: {spacing}px;" if spacing else ""
    label.setStyleSheet(
        f"color: {color}; background: transparent; border: none;"
        f" padding: 0px; margin: 0px; font-weight: {weight}; font-size: {size}px; {ls}"
    )
    return label


def make_avatar(name, size=36, custom_color=None, avatar_b64=None):
    avatar = QLabel()
    avatar.setFixedSize(size, size)
    avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
    radius = size // 2

    circ_pm = b64_to_circular_pixmap(avatar_b64, size)
    if circ_pm is not None:
        avatar.setPixmap(circ_pm)
        avatar.setStyleSheet(
            f"background-color: transparent; border: 1px solid {BORDER_STRONG}; border-radius: {radius}px;"
        )
        return avatar

    color = custom_color if custom_color else default_color_for(name)
    font_size = max(11, int(size * 0.42))
    avatar.setText(name[:1].upper() if name else "?")
    avatar.setStyleSheet(
        f"background-color: {color}; color: #ffffff;"
        f" border: none; border-radius: {radius}px; font-weight: 700; font-size: {font_size}px;"
    )
    return avatar


def make_badge(text, bg_color=BG_ELEVATED, text_color=TEXT_SECONDARY, border_color=BORDER_STRONG):
    badge = QLabel(text)
    badge.setTextFormat(Qt.TextFormat.PlainText)
    badge.setStyleSheet(
        f"background-color: {bg_color}; color: {text_color};"
        f" border: 1px solid {border_color}; border-radius: 5px;"
        f" padding: 2px 8px; font-size: 11px; font-weight: 600;"
    )
    return badge


def make_card():
    card = QFrame()
    card.setObjectName("surfaceCard")
    shadow = QGraphicsDropShadowEffect(card)
    shadow.setBlurRadius(24)
    shadow.setXOffset(0)
    shadow.setYOffset(6)
    shadow.setColor(QColor(0, 0, 0, 85))
    card.setGraphicsEffect(shadow)
    return card


def fade_in_widget(widget, duration=320):
    """Aparitie lina (fade-in). Efectul se scoate la final ca sa nu incetineasca interfata."""
    try:
        effect = QGraphicsOpacityEffect(widget)
        effect.setOpacity(0.0)
        widget.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", widget)
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _done():
            try:
                widget.setGraphicsEffect(None)
            except RuntimeError:
                pass

        anim.finished.connect(_done)
        widget._fade_anim = anim
        anim.start()
    except RuntimeError:
        pass


class GlowBackground(QWidget):
    """Fundal cu gradient si lumini difuze care se misca lent (pagina de start, splash)."""

    def __init__(self):
        super().__init__()
        self._glow_phase = 0.0
        self._glow_timer = QTimer(self)
        self._glow_timer.setInterval(50)
        self._glow_timer.timeout.connect(self._tick_glow)

    def showEvent(self, event):
        self._glow_timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self._glow_timer.stop()
        super().hideEvent(event)

    def _tick_glow(self):
        self._glow_phase = (self._glow_phase + 0.012) % (2 * math.pi)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        base = QLinearGradient(0, 0, 0, h)
        base.setColorAt(0.0, QColor("#0c0f17"))
        base.setColorAt(1.0, QColor(BG_BASE))
        painter.fillRect(self.rect(), base)
        ph = self._glow_phase
        glows = (
            ("#5e6ad2", 0.26, 0.22 + 0.06 * math.sin(ph), 0.16 + 0.05 * math.cos(ph), 0.60),
            ("#0ea5e9", 0.15, 0.84 + 0.05 * math.cos(ph * 1.3), 0.28 + 0.06 * math.sin(ph * 0.8), 0.48),
            ("#a855f7", 0.16, 0.55 + 0.08 * math.sin(ph * 0.7 + 1.0), 0.98 + 0.04 * math.cos(ph), 0.55),
        )
        for color, alpha, fx, fy, rad in glows:
            grad = QRadialGradient(w * fx, h * fy, max(w, h) * rad)
            c0 = QColor(color)
            c0.setAlphaF(alpha)
            c1 = QColor(color)
            c1.setAlpha(0)
            grad.setColorAt(0.0, c0)
            grad.setColorAt(1.0, c1)
            painter.fillRect(self.rect(), grad)
        painter.end()


class Spinner(QWidget):
    """Indicator de incarcare circular."""

    def __init__(self, size=46, color=ACCENT_HOVER):
        super().__init__()
        self.setFixedSize(size, size)
        self._color = QColor(color)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def showEvent(self, event):
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def _tick(self):
        self._angle = (self._angle + 7) % 360
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(3, 3, self.width() - 6, self.height() - 6)
        track = QPen(QColor(BORDER_STRONG), 3)
        painter.setPen(track)
        painter.drawEllipse(rect)
        arc = QPen(self._color, 3)
        arc.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arc)
        painter.drawArc(rect, int(-self._angle * 16), 110 * 16)
        painter.end()


GLOBAL_STYLESHEET = f"""
QWidget {{
    font-family: 'Segoe UI', 'Inter', -apple-system, sans-serif;
    color: {TEXT_PRIMARY};
}}
QFrame#surfaceCard {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 14px;
}}
QFrame#surfaceCard:hover {{
    border: 1px solid {BORDER_STRONG};
}}
QToolTip {{
    background-color: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    border-radius: 6px;
    padding: 5px 9px;
    font-size: 12px;
}}
QDialog, QMessageBox, QInputDialog {{
    background-color: {BG_SURFACE};
}}
QCheckBox {{
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {BORDER_STRONG};
    background-color: {BG_BASE};
}}
QCheckBox::indicator:hover {{
    border: 1px solid {ACCENT};
}}
QCheckBox::indicator:checked {{
    background-color: {ACCENT};
    border: 1px solid {ACCENT_HOVER};
}}
QFrame#subCard {{
    background-color: {BG_BASE};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 10px;
}}
QFrame#mediaBubble {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER_STRONG};
    border-radius: 12px;
}}
QFrame#pickerPanel {{
    background-color: {BG_SURFACE};
    border: 1px solid {BORDER_STRONG};
    border-radius: 12px;
}}
QMenu {{
    background-color: {BG_SURFACE};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    border-radius: 8px;
    padding: 4px;
}}
QMenu::item {{
    padding: 7px 14px;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 500;
}}
QMenu::item:selected {{
    background-color: {ACCENT_SUBTLE};
    color: {TEXT_PRIMARY};
}}
QMenu::separator {{
    height: 1px;
    background: {BORDER_SUBTLE};
    margin: 4px 8px;
}}
QLabel {{
    background: transparent;
    border: none;
    padding: 0px;
    margin: 0px;
}}
QLineEdit {{
    background-color: {BG_BASE};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    border-radius: 10px;
    padding: 10px 14px;
    font-size: 13px;
    selection-background-color: {ACCENT};
}}
QLineEdit:hover {{
    border: 1px solid #44506b;
}}
QLineEdit:focus {{
    border: 1px solid {ACCENT};
    background-color: #0e1117;
}}
QLineEdit:disabled {{
    background-color: {BG_SURFACE};
    color: {TEXT_MUTED};
}}
QPushButton#primaryBtn {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #6d79e8, stop:1 #5560cc);
    color: #ffffff;
    border: 1px solid #7480ea;
    border-radius: 10px;
    padding: 10px 18px;
    font-weight: 600;
    font-size: 13px;
}}
QPushButton#primaryBtn:hover {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #7e89f2, stop:1 #6571dc);
}}
QPushButton#primaryBtn:pressed {{
    background-color: #4a55bd;
}}
QPushButton#primaryBtn:disabled {{
    background-color: {BG_ELEVATED};
    border: 1px solid {BORDER_SUBTLE};
    color: {TEXT_MUTED};
}}
QPushButton#secondaryBtn {{
    background-color: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    border-radius: 10px;
    padding: 10px 16px;
    font-weight: 600;
    font-size: 13px;
}}
QPushButton#secondaryBtn:hover {{
    background-color: {BG_HOVER};
    border: 1px solid #44506b;
}}
QPushButton#secondaryBtn:pressed {{
    background-color: {BG_ELEVATED};
}}
QPushButton#ghostBtn {{
    background-color: transparent;
    color: {TEXT_SECONDARY};
    border: 1px solid {BORDER_STRONG};
    border-radius: 10px;
    padding: 9px 16px;
    font-weight: 600;
    font-size: 13px;
}}
QPushButton#ghostBtn:hover {{
    background-color: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
}}
QPushButton#iconActionBtn {{
    background-color: {BG_ELEVATED};
    color: {TEXT_SECONDARY};
    border: 1px solid {BORDER_STRONG};
    border-radius: 8px;
}}
QPushButton#iconActionBtn:hover {{
    background-color: {BG_HOVER};
    color: {TEXT_PRIMARY};
    border: 1px solid {ACCENT};
}}
QPushButton#iconActionBtn:checked {{
    background-color: {ACCENT_SUBTLE};
    color: {ACCENT_HOVER};
    border: 1px solid {ACCENT};
}}
QPushButton#dangerBtn {{
    background-color: transparent;
    color: {DANGER};
    border: 1px solid rgba(229, 72, 77, 0.45);
    border-radius: 7px;
    padding: 6px 12px;
    font-weight: 600;
    font-size: 12px;
}}
QPushButton#dangerBtn:hover {{
    background-color: {DANGER};
    border: 1px solid {DANGER};
    color: #ffffff;
}}
QPushButton#successBtn {{
    background-color: {SUCCESS};
    color: #ffffff;
    border: none;
    border-radius: 7px;
    padding: 6px 12px;
    font-weight: 600;
    font-size: 12px;
}}
QPushButton#successBtn:hover {{
    background-color: #34b34b;
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 7px;
    margin: 4px 2px 4px 0px;
}}
QScrollBar::handle:vertical {{
    background: {BORDER_STRONG};
    border-radius: 3px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: {TEXT_MUTED};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 7px;
    margin: 0px 4px 2px 4px;
}}
QScrollBar::handle:horizontal {{
    background: {BORDER_STRONG};
    border-radius: 3px;
    min-width: 28px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {TEXT_MUTED};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
QFrame#composer {{
    background-color: {BG_CARD};
    border: 1px solid {BORDER_STRONG};
    border-radius: 30px;
}}
QLineEdit#composerInput {{
    background: transparent;
    border: none;
    padding: 6px 8px;
    font-size: 15px;
}}
QLineEdit#composerInput:hover, QLineEdit#composerInput:focus {{
    background: transparent;
    border: none;
}}
QPushButton#composerIcon {{
    background-color: {BG_ELEVATED};
    color: {ACCENT_HOVER};
    border: 1px solid {BORDER_STRONG};
    border-radius: 14px;
}}
QPushButton#composerIcon:hover {{
    background-color: {BG_HOVER};
    color: #ffffff;
    border: 1px solid {ACCENT};
}}
QPushButton#sendBtn {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #7e89f2, stop:1 #5560cc);
    border: none;
    border-radius: 22px;
}}
QPushButton#sendBtn:hover {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #909afa, stop:1 #6571dc);
}}
QPushButton#sendBtn:disabled {{
    background-color: {BG_ELEVATED};
}}
"""


# ---------- Authentication Modal Dialog ----------

class AuthDialog(QDialog):
    authenticated = pyqtSignal(str, object, str, str)

    def __init__(self, initial_mode="login", saved_name="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("MultiChat — Account Access")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setModal(True)
        self.setFixedWidth(420)
        self.setStyleSheet(
            f"QDialog {{ background-color: {BG_SURFACE}; border: 1px solid {BORDER_STRONG}; }}"
        )

        self.mode = initial_mode
        self.busy = False
        self.name_free = None
        self._last_checked = ""
        self._threads = set()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.setSpacing(14)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        logo_lbl = QLabel()
        logo_lbl.setPixmap(make_vector_icon("logo", size=26).pixmap(26, 26))
        brand_row.addWidget(logo_lbl)
        brand_row.addWidget(make_label("MultiChat", TEXT_PRIMARY, weight=700, size=15))
        brand_row.addStretch()
        layout.addLayout(brand_row)

        self.title_lbl = make_label("Welcome back", TEXT_PRIMARY, weight=700, size=21)
        self.subtitle_lbl = make_label(
            "Enter your credentials to access your rooms and contacts.",
            TEXT_SECONDARY,
            size=13,
        )
        self.subtitle_lbl.setWordWrap(True)
        layout.addWidget(self.title_lbl)
        self.subtitle_lbl.hide()

        seg_frame = QFrame()
        seg_frame.setStyleSheet(
            f"QFrame {{ background-color: {BG_BASE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 9px; padding: 3px; }}"
        )
        tab_row = QHBoxLayout(seg_frame)
        tab_row.setContentsMargins(3, 3, 3, 3)
        tab_row.setSpacing(4)

        self.login_tab = QPushButton("Log In")
        self.register_tab = QPushButton("Create Account")
        for btn in (self.login_tab, self.register_tab):
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ background: transparent; color: {TEXT_SECONDARY}; border: none;"
                f" border-radius: 6px; padding: 7px 12px; font-weight: 600; font-size: 13px; }}"
                f"QPushButton:hover {{ color: {TEXT_PRIMARY}; }}"
                f"QPushButton:checked {{ background: {BG_ELEVATED}; color: {TEXT_PRIMARY}; }}"
            )
            tab_row.addWidget(btn)

        self.login_tab.clicked.connect(lambda: self.set_mode("login"))
        self.register_tab.clicked.connect(lambda: self.set_mode("register"))
        layout.addWidget(seg_frame)

        layout.addWidget(make_label("USERNAME", TEXT_SECONDARY, weight=600, size=11, spacing=0.6))
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("e.g. alex_dev")
        self.name_input.setText(saved_name)
        self.name_input.textChanged.connect(self.on_name_edited)
        self.name_input.editingFinished.connect(self.check_name)
        self.name_input.returnPressed.connect(self.submit)
        layout.addWidget(self.name_input)

        self.name_hint = make_label("", TEXT_MUTED, size=12)
        self.name_hint.setWordWrap(True)
        layout.addWidget(self.name_hint)

        layout.addWidget(make_label("PASSWORD", TEXT_SECONDARY, weight=600, size=11, spacing=0.6))
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Enter password")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.returnPressed.connect(self.submit)
        layout.addWidget(self.password_input)

        self.confirm_label = make_label("CONFIRM PASSWORD", TEXT_SECONDARY, weight=600, size=11, spacing=0.6)
        self.confirm_input = QLineEdit()
        self.confirm_input.setPlaceholderText("Re-enter password")
        self.confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_input.returnPressed.connect(self.submit)
        layout.addWidget(self.confirm_label)
        layout.addWidget(self.confirm_input)

        self.show_pw = QCheckBox("Show password")
        self.show_pw.setStyleSheet(f"QCheckBox {{ color: {TEXT_SECONDARY}; font-size: 12px; }}")
        self.show_pw.toggled.connect(self.toggle_password)
        layout.addWidget(self.show_pw)

        self.status_msg = make_label("", DANGER, size=12)
        self.status_msg.setWordWrap(True)
        layout.addWidget(self.status_msg)

        self.submit_btn = QPushButton("Log In")
        self.submit_btn.setObjectName("primaryBtn")
        self.submit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.submit_btn.clicked.connect(self.submit)
        layout.addWidget(self.submit_btn)

        self.set_mode(initial_mode)
        (self.password_input if saved_name else self.name_input).setFocus()
        QTimer.singleShot(0, lambda: fade_in_widget(self, 260))

    def set_mode(self, mode):
        self.mode = mode
        is_reg = mode == "register"
        self.login_tab.setChecked(not is_reg)
        self.register_tab.setChecked(is_reg)
        self.confirm_label.setVisible(is_reg)
        self.confirm_input.setVisible(is_reg)
        self.confirm_input.clear()
        self.title_lbl.setText("Create account" if is_reg else "Welcome back")
        self.subtitle_lbl.setText(
            "Choose a username and password to get started."
            if is_reg else "Enter your credentials to access your rooms and contacts."
        )
        self.password_input.setPlaceholderText(
            f"Minimum {MIN_PASSWORD} characters" if is_reg else "Enter password"
        )
        self.submit_btn.setText("Create Account" if is_reg else "Log In")
        self.status_msg.setText("")
        self.name_hint.setText("")
        self._last_checked = ""
        self.name_free = None
        if is_reg:
            self.check_name()

    def toggle_password(self, visible):
        mode = QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        self.password_input.setEchoMode(mode)
        self.confirm_input.setEchoMode(mode)

    def set_busy(self, busy, text=""):
        self.busy = busy
        for w in (self.name_input, self.password_input, self.confirm_input,
                  self.submit_btn, self.login_tab, self.register_tab):
            w.setEnabled(not busy)
        if busy:
            self.status_msg.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
            self.status_msg.setText(text)

    def show_error(self, text):
        self.status_msg.setStyleSheet(f"color: {DANGER}; font-size: 12px;")
        self.status_msg.setText(text)

    def start_thread(self, worker):
        self._threads.add(worker)
        worker.finished.connect(lambda w=worker: self._threads.discard(w))
        worker.start()

    def on_name_edited(self):
        self.name_free = None
        self._last_checked = ""
        self.name_hint.setText("")

    def check_name(self):
        if self.mode != "register" or self.busy:
            return
        name = self.name_input.text().strip()
        if not name or name == self._last_checked:
            return
        if not NAME_RE.match(name):
            self.name_free = False
            self.name_hint.setStyleSheet(f"color: {DANGER}; font-size: 12px;")
            self.name_hint.setText(NAME_RULES)
            return
        self._last_checked = name
        self.name_hint.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self.name_hint.setText("Checking username availability...")
        worker = CheckWorker(name)
        worker.result.connect(self.on_name_checked)
        self.start_thread(worker)

    def on_name_checked(self, name, taken):
        if name != self.name_input.text().strip():
            return
        if taken is None:
            self.name_free = None
            self.name_hint.setText("")
        elif taken:
            self.name_free = False
            self.name_hint.setStyleSheet(f"color: {DANGER}; font-size: 12px;")
            self.name_hint.setText("This username is already taken.")
        else:
            self.name_free = True
            self.name_hint.setStyleSheet(f"color: {SUCCESS}; font-size: 12px;")
            self.name_hint.setText("Username is available.")

    def submit(self):
        if self.busy:
            return
        name = self.name_input.text().strip()
        password = self.password_input.text()
        if not name:
            self.show_error("Please enter your username.")
            return
        if self.mode == "register":
            if not NAME_RE.match(name):
                self.show_error(NAME_RULES)
                return
            if self.name_free is False:
                self.show_error("This username is already taken.")
                return
            if len(password) < MIN_PASSWORD:
                self.show_error(f"Password must contain at least {MIN_PASSWORD} characters.")
                return
            if password != self.confirm_input.text():
                self.show_error("The passwords entered do not match.")
                return
        elif not password:
            self.show_error("Please enter your password.")
            return

        self.set_busy(True, "Connecting... the first start can take a minute.")
        worker = AuthWorker(self.mode, name, password)
        worker.success.connect(self.on_success)
        worker.failed.connect(self.on_failed)
        self.start_thread(worker)

    def on_success(self, name, ws, token):
        pw = self.password_input.text()
        self.set_busy(False)
        self.authenticated.emit(name, ws, token, pw)
        self.accept()

    def on_failed(self, text):
        self.set_busy(False)
        self.show_error(text)


# ---------- Landing Page (Main Menu Before Login) ----------

class LandingPage(GlowBackground):
    open_auth = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        navbar = QFrame()
        navbar.setObjectName("landingNav")
        navbar.setFixedHeight(72)
        navbar.setStyleSheet("QFrame#landingNav { background: transparent; border: none; }")
        nav_layout = QHBoxLayout(navbar)
        nav_layout.setContentsMargins(40, 0, 40, 0)

        logo_icon = QLabel()
        logo_icon.setPixmap(make_vector_icon("logo", size=28).pixmap(28, 28))
        brand = make_label("MultiChat", TEXT_PRIMARY, weight=800, size=18)

        nav_layout.addWidget(logo_icon)
        nav_layout.addSpacing(10)
        nav_layout.addWidget(brand)
        nav_layout.addStretch()

        login_btn = QPushButton("Log In")
        login_btn.setObjectName("ghostBtn")
        login_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        login_btn.clicked.connect(lambda: self.open_auth.emit("login"))

        register_btn = QPushButton("Create Account")
        register_btn.setObjectName("primaryBtn")
        register_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        register_btn.clicked.connect(lambda: self.open_auth.emit("register"))

        nav_layout.addWidget(login_btn)
        nav_layout.addSpacing(10)
        nav_layout.addWidget(register_btn)
        layout.addWidget(navbar)

        hero = QWidget()
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(56, 20, 56, 56)
        hero_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hero_layout.setSpacing(18)

        headline = QLabel()
        headline.setTextFormat(Qt.TextFormat.RichText)
        headline.setText(
            f'<span style="color:{TEXT_PRIMARY};">Structured conversations.</span><br>'
            f'<span style="color:#8b95ff;">Permanent room codes.</span>'
        )
        headline.setStyleSheet(
            "background: transparent; border: none; font-size: 44px; font-weight: 800;"
        )
        headline.setAlignment(Qt.AlignmentFlag.AlignCenter)

        cta_row = QHBoxLayout()
        cta_row.setSpacing(12)
        cta_row.setAlignment(Qt.AlignmentFlag.AlignCenter)

        start_btn = QPushButton("Get Started")
        start_btn.setObjectName("primaryBtn")
        start_btn.setMinimumHeight(46)
        start_btn.setMinimumWidth(160)
        start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        start_btn.clicked.connect(lambda: self.open_auth.emit("register"))

        signin_btn = QPushButton("Sign In")
        signin_btn.setObjectName("secondaryBtn")
        signin_btn.setMinimumHeight(46)
        signin_btn.setMinimumWidth(120)
        signin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        signin_btn.clicked.connect(lambda: self.open_auth.emit("login"))

        cta_row.addWidget(start_btn)
        cta_row.addWidget(signin_btn)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(18)
        cards_row.setAlignment(Qt.AlignmentFlag.AlignCenter)

        features = [
            ("key", "Room codes", "Share one code, join anytime."),
            ("users", "Friends", "Add people by username."),
            ("hash", "Local history", "Saved on your device."),
        ]
        for icon_name, title, desc in features:
            card = make_card()
            card.setFixedWidth(236)

            c_layout = QVBoxLayout(card)
            c_layout.setContentsMargins(22, 22, 22, 22)
            c_layout.setSpacing(8)

            icon_box = QLabel()
            icon_box.setFixedSize(40, 40)
            icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_box.setPixmap(make_vector_icon(icon_name, ACCENT_HOVER, 19).pixmap(19, 19))
            icon_box.setStyleSheet(
                f"background-color: {ACCENT_SUBTLE}; border: 1px solid rgba(94, 106, 210, 0.28); border-radius: 11px;"
            )

            t_lbl = make_label(title, TEXT_PRIMARY, weight=700, size=15)
            d_lbl = make_label(desc, TEXT_SECONDARY, size=13)
            d_lbl.setWordWrap(True)

            c_layout.addWidget(icon_box)
            c_layout.addSpacing(4)
            c_layout.addWidget(t_lbl)
            c_layout.addWidget(d_lbl)
            cards_row.addWidget(card)

        hero_layout.addStretch()
        hero_layout.addWidget(headline)
        hero_layout.addSpacing(10)
        hero_layout.addLayout(cta_row)
        hero_layout.addSpacing(44)
        hero_layout.addLayout(cards_row)
        hero_layout.addStretch()

        layout.addWidget(hero)


# ---------- Banner, Gradient & Inline Profile Popover ----------

GRADIENT_MODES = ["none", "static", "animated"]
GRADIENT_EFFECTS = ["smooth", "pulse", "wave", "aurora"]
DEFAULT_GRADIENT_COLORS = ["#5e6ad2", "#0ea5e9", "#a855f7"]
DEFAULT_BANNER_COLOR = "#1f2430"
MAX_BANNER_B64 = 14_000_000  # ~10 MB GIF in base64


def normalize_gradient_cfg(raw_grad):
    if not isinstance(raw_grad, dict):
        return {
            "mode": "none",
            "effect": "smooth",
            "colors": list(DEFAULT_GRADIENT_COLORS),
        }
    mode = raw_grad.get("mode") if raw_grad.get("mode") in GRADIENT_MODES else "none"
    effect = raw_grad.get("effect") if raw_grad.get("effect") in GRADIENT_EFFECTS else "smooth"
    raw_colors = raw_grad.get("colors")
    colors = []
    if isinstance(raw_colors, list):
        for c in raw_colors[:6]:
            if isinstance(c, str) and re.match(r"^#[0-9a-fA-F]{6}$", c.strip()):
                colors.append(c.strip().lower())
    if len(colors) < 2:
        colors = list(DEFAULT_GRADIENT_COLORS)
    return {"mode": mode, "effect": effect, "colors": colors}


def prepare_banner_media(file_path, target_w=680, target_h=204):
    path_obj = Path(file_path)
    if not path_obj.exists() or not path_obj.is_file():
        return None, None, "File not found."
    ext = path_obj.suffix.lower()
    try:
        raw = path_obj.read_bytes()
    except OSError:
        return None, None, "Unable to read banner file."

    if ext == ".gif":
        b64_str = base64.b64encode(raw).decode("ascii")
        if len(b64_str) > MAX_BANNER_B64:
            return None, None, "GIF banner is too large (max 10 MB)."
        probe = QImage()
        if not probe.loadFromData(raw):
            return None, None, "Invalid GIF banner."
        return "gif", b64_str, None

    img = QImage(file_path)
    if img.isNull():
        return None, None, "Unsupported or corrupted banner image."
    scaled = img.scaled(
        target_w,
        target_h,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x = max(0, (scaled.width() - target_w) // 2)
    y = max(0, (scaled.height() - target_h) // 2)
    img = scaled.copy(x, y, min(target_w, scaled.width()), min(target_h, scaled.height()))

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    b64_str = base64.b64encode(bytes(ba)).decode("ascii")
    if len(b64_str) > MAX_BANNER_B64:
        return None, None, "Processed banner image is too large."
    return "image", b64_str, None


def _shift_hex_color(hex_str, shift_amount):
    c = QColor(hex_str if re.match(r"^#[0-9a-fA-F]{6}$", hex_str or "") else "#5e6ad2")
    r = max(0, min(255, c.red() + shift_amount))
    g = max(0, min(255, c.green() + shift_amount))
    b = max(0, min(255, c.blue() + shift_amount))
    return QColor(r, g, b)


def _make_rounded_rect_mask(w, h, r):
    if w <= 0 or h <= 0:
        return QRegion()
    r = max(0.0, min(float(r), w / 2.0, h / 2.0))
    img = QImage(w, h, QImage.Format.Format_Mono)
    img.fill(Qt.GlobalColor.color0)
    p = QPainter(img)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(Qt.GlobalColor.color1)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0.0, 0.0, float(w), float(h)), r, r)
    p.drawPath(path)
    p.end()
    return QRegion(QBitmap.fromImage(img))


def _cover_pixmap_from_b64(b64_str, target_w, target_h):
    if not b64_str or target_w <= 0 or target_h <= 0:
        return None
    clean_b64 = _strip_b64_prefix(b64_str)
    try:
        raw = base64.b64decode(clean_b64, validate=False)
    except Exception:
        return None
    img = QImage()
    if not img.loadFromData(raw):
        return None
    raw_pm = QPixmap.fromImage(img)
    if raw_pm.isNull():
        return None
    scaled = raw_pm.scaled(
        target_w,
        target_h,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    if scaled.width() > target_w or scaled.height() > target_h:
        x = max(0, (scaled.width() - target_w) // 2)
        y = max(0, (scaled.height() - target_h) // 2)
        scaled = scaled.copy(x, y, min(target_w, scaled.width()), min(target_h, scaled.height()))
    return scaled


class UnifiedProfileCardFrame(QFrame):
    """Un singur card continuu (banner sus + corp profil jos) cu margine/glow gradient unitara pe tot conturul cardului."""

    def __init__(
        self,
        banner_height=104,
        banner_color=DEFAULT_BANNER_COLOR,
        banner_kind="color",
        banner_b64=None,
        accent_color=ACCENT,
        gradient_cfg=None,
        radius=16,
        parent=None,
    ):
        super().__init__(parent)
        self.banner_height = banner_height
        self.banner_color = banner_color or DEFAULT_BANNER_COLOR
        self.banner_kind = banner_kind if banner_kind in ("color", "image", "gif") else "color"
        self.banner_b64 = banner_b64
        self.accent_color = accent_color or ACCENT
        self.gradient_cfg = normalize_gradient_cfg(gradient_cfg)
        self.radius = radius

        self._movie = None
        self._temp_gif = None
        self._cached_pm = None
        self._phase = 0.0

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(45)
        self._anim_timer.timeout.connect(self._tick_animation)

        self._rebuild_media()
        self._sync_timer()

    def set_appearance(
        self,
        banner_color=None,
        banner_kind=None,
        banner_b64=None,
        accent_color=None,
        gradient_cfg=None,
    ):
        media_changed = False
        if banner_color is not None and banner_color != self.banner_color:
            self.banner_color = banner_color
        if banner_kind is not None and banner_kind in ("color", "image", "gif"):
            if banner_kind != self.banner_kind:
                media_changed = True
            self.banner_kind = banner_kind
        if banner_b64 is not None or banner_kind == "color":
            if banner_b64 != self.banner_b64:
                media_changed = True
            self.banner_b64 = banner_b64
        if accent_color is not None:
            self.accent_color = accent_color
        if gradient_cfg is not None:
            self.gradient_cfg = normalize_gradient_cfg(gradient_cfg)
        if media_changed:
            self._rebuild_media()
        self._sync_timer()
        self.update()

    def _sync_timer(self):
        if self.gradient_cfg.get("mode") == "animated":
            if not self._anim_timer.isActive():
                self._anim_timer.start()
        else:
            if self._anim_timer.isActive():
                self._anim_timer.stop()

    def _is_alive(self):
        try:
            _ = self.width()
            return True
        except RuntimeError:
            return False

    def _on_movie_frame_changed(self, _frame_num):
        if not self._is_alive():
            if self._movie is not None:
                try:
                    self._movie.stop()
                except Exception:
                    pass
            return
        try:
            self.update()
        except RuntimeError:
            pass

    def _tick_animation(self):
        if not self._is_alive():
            try:
                self._anim_timer.stop()
            except Exception:
                pass
            return
        self._phase = (self._phase + 0.045) % (2.0 * math.pi)
        try:
            self.update()
        except RuntimeError:
            pass

    def _cleanup_media(self):
        if self._movie is not None:
            try:
                self._movie.frameChanged.disconnect(self._on_movie_frame_changed)
            except Exception:
                pass
            try:
                self._movie.stop()
                self._movie.deleteLater()
            except Exception:
                pass
            self._movie = None
        if self._temp_gif is not None:
            try:
                if self._temp_gif.exists():
                    self._temp_gif.unlink()
            except OSError:
                pass
            self._temp_gif = None
        self._cached_pm = None

    def _rebuild_media(self):
        self._cleanup_media()
        if self.banner_kind == "gif" and self.banner_b64:
            try:
                raw = base64.b64decode(_strip_b64_prefix(self.banner_b64), validate=False)
                tmp_dir = DATA_DIR / "tmp_banners"
                tmp_dir.mkdir(parents=True, exist_ok=True)
                tmp_file = tmp_dir / f"banner_{secrets.token_hex(6)}.gif"
                tmp_file.write_bytes(raw)
                self._temp_gif = tmp_file
                movie = QMovie(str(tmp_file))
                if movie.isValid():
                    self._movie = movie
                    movie.frameChanged.connect(self._on_movie_frame_changed)
                    movie.start()
            except Exception:
                pass
        elif self.banner_kind == "image" and self.banner_b64:
            w = max(self.width(), 324)
            h = max(self.banner_height, 96)
            self._cached_pm = _cover_pixmap_from_b64(self.banner_b64, w, h)
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.banner_kind == "image" and self.banner_b64 and self.width() > 0:
            dpr = max(1.0, float(self.devicePixelRatioF()))
            self._cached_pm = _cover_pixmap_from_b64(
                self.banner_b64,
                int(round(self.width() * dpr)),
                int(round(self.banner_height * dpr)),
            )
        self.update()

    def _draw_cover_pixmap(self, painter, pm, rect):
        if pm is None or pm.isNull() or rect.width() <= 0 or rect.height() <= 0:
            return
        pw = float(pm.width())
        ph = float(pm.height())
        if pw <= 0 or ph <= 0:
            return
        scale = max(rect.width() / pw, rect.height() / ph)
        draw_w = pw * scale
        draw_h = ph * scale
        dx = rect.x() + (rect.width() - draw_w) / 2.0
        dy = rect.y() + (rect.height() - draw_h) / 2.0
        painter.save()
        painter.setClipRect(rect)
        painter.drawPixmap(QRectF(dx, dy, draw_w, draw_h), pm, QRectF(0.0, 0.0, pw, ph))
        painter.restore()

    def _build_gradient(self, w, h):
        mode = self.gradient_cfg.get("mode", "none")
        effect = self.gradient_cfg.get("effect", "smooth")
        colors = self.gradient_cfg.get("colors") or DEFAULT_GRADIENT_COLORS

        if mode == "none":
            ac = QColor(self.accent_color or ACCENT)
            grad = QLinearGradient(0, 0, w, h)
            grad.setColorAt(0.0, ac)
            grad.setColorAt(1.0, _shift_hex_color(ac.name(), -35))
            return grad

        c1 = QColor(colors[0])
        c2 = QColor(colors[1])
        c3 = QColor(colors[2]) if len(colors) > 2 else c2

        if mode == "animated":
            shift = int(math.sin(self._phase) * 28)
            c1 = _shift_hex_color(colors[0], shift)
            c2 = _shift_hex_color(colors[1], -shift)
            if len(colors) > 2:
                c3 = _shift_hex_color(colors[2], shift // 2)

        if effect == "wave":
            grad = QLinearGradient(0, 0, w, h)
            offset = 0.5 + 0.35 * math.sin(self._phase) if mode == "animated" else 0.5
            grad.setColorAt(0.0, c1)
            grad.setColorAt(max(0.1, min(0.9, offset)), c2)
            grad.setColorAt(1.0, c3)
        elif effect == "pulse":
            pulse_alpha = int(175 + 75 * math.sin(self._phase * 1.6)) if mode == "animated" else 230
            c2 = QColor(c2)
            c2.setAlpha(max(95, min(255, pulse_alpha)))
            grad = QLinearGradient(0, 0, w, 0)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(0.5, c2)
            grad.setColorAt(1.0, c3)
        elif effect == "aurora":
            grad = QLinearGradient(w * 0.15, 0, w * 0.85, h)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(0.45, c3)
            grad.setColorAt(1.0, c2)
        else:
            grad = QLinearGradient(0, 0, w, h)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(0.5, c3)
            grad.setColorAt(1.0, c2)
        return grad

    def paintEvent(self, event):
        # Continutul (banner + fundal) se deseneaza intr-o imagine separata, apoi se decupeaza
        # cu colturi rotunjite antialiasate; chenarul se deseneaza peste, ca sa nu se vada colturi.
        dpr = max(1.0, float(self.devicePixelRatioF()))
        img = QImage(
            max(1, int(round(self.width() * dpr))),
            max(1, int(round(self.height() * dpr))),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        w = float(self.width())
        h = float(self.height())
        r = max(0.0, min(float(self.radius), w / 2.0, h / 2.0))
        full_rect = QRectF(0.0, 0.0, w, h)

        outer_clip = QPainterPath()
        outer_clip.addRoundedRect(full_rect, r, r)

        painter.fillRect(full_rect, QColor(BG_SURFACE))

        mode = self.gradient_cfg.get("mode", "none")
        grad = self._build_gradient(w, h)

        body_rect = QRectF(0.0, float(self.banner_height), w, max(0.0, h - float(self.banner_height)))
        if mode != "none":
            body_alpha = 0.24 if mode == "static" else (0.20 + 0.08 * math.sin(self._phase))
            painter.save()
            painter.setOpacity(max(0.12, min(0.40, body_alpha)))
            painter.fillRect(body_rect, grad)
            painter.restore()
            painter.fillRect(body_rect, QColor(11, 13, 17, 130))

        banner_rect = QRectF(0.0, 0.0, w, min(h, float(self.banner_height)))
        painter.fillRect(banner_rect, QColor(self.banner_color or DEFAULT_BANNER_COLOR))
        if self.banner_kind == "gif" and self._movie is not None:
            frame_pm = self._movie.currentPixmap()
            if not frame_pm.isNull():
                self._draw_cover_pixmap(painter, frame_pm, banner_rect)
        elif self.banner_kind == "image":
            if (self._cached_pm is None or self._cached_pm.isNull()) and self.banner_b64 and w > 0:
                self._cached_pm = _cover_pixmap_from_b64(self.banner_b64, int(w), int(self.banner_height))
            if self._cached_pm is not None and not self._cached_pm.isNull():
                self._draw_cover_pixmap(painter, self._cached_pm, banner_rect)

        sep_pen = QPen(QColor(255, 255, 255, 26))
        sep_pen.setWidthF(1.0)
        painter.setPen(sep_pen)
        painter.drawLine(QPoint(0, int(self.banner_height)), QPoint(int(w), int(self.banner_height)))

        outside = QPainterPath()
        outside.addRect(full_rect.adjusted(-2.0, -2.0, 2.0, 2.0))
        outside = outside.subtracted(outer_clip)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.fillPath(outside, QColor(0, 0, 0, 255))
        painter.end()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.drawImage(0, 0, img)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        if mode != "none":
            glow_pen = QPen(grad, 5.5)
            painter.save()
            painter.setOpacity(0.24 if mode == "static" else (0.22 + 0.10 * math.sin(self._phase)))
            painter.drawRoundedRect(
                QRectF(2.5, 2.5, max(1.0, w - 5.0), max(1.0, h - 5.0)),
                max(2.0, r - 2.0),
                max(2.0, r - 2.0),
            )
            painter.restore()

            border_pen = QPen(grad, 2.2)
            painter.setPen(border_pen)
            painter.drawRoundedRect(
                QRectF(1.1, 1.1, max(1.0, w - 2.2), max(1.0, h - 2.2)),
                max(2.0, r - 1.0),
                max(2.0, r - 1.0),
            )
        else:
            border_pen = QPen(QColor(BORDER_STRONG), 1.4)
            painter.setPen(border_pen)
            painter.drawRoundedRect(
                QRectF(0.7, 0.7, max(1.0, w - 1.4), max(1.0, h - 1.4)),
                max(2.0, r - 0.7),
                max(2.0, r - 0.7),
            )

        painter.end()

    def closeEvent(self, event):
        self._cleanup_media()
        self._anim_timer.stop()
        super().closeEvent(event)

    def deleteLater(self):
        self._cleanup_media()
        self._anim_timer.stop()
        super().deleteLater()


class InlineProfilePopover(QWidget):
    """Popover plutitor de profil: 1) sus doar bannerul, 2) jos cardul de profil cu culori/efecte si margini."""

    ping_requested = pyqtSignal(str)
    mention_requested = pyqtSignal(str)

    def __init__(self, profile_data, is_online=False, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(340)

        prof = profile_data if isinstance(profile_data, dict) else {}
        username = str(prof.get("username") or "user")
        self.username = username
        self._last_global_pos = None

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(10, 10, 10, 10)
        root_lay.setSpacing(0)

        banner_h = 104
        self._av_size = 64
        ring_size = 70
        av_top_y = banner_h - (ring_size // 2)
        self.card = UnifiedProfileCardFrame(
            banner_height=banner_h,
            banner_color=prof.get("banner_color") or DEFAULT_BANNER_COLOR,
            banner_kind=prof.get("banner_kind") or "color",
            banner_b64=prof.get("banner_b64"),
            accent_color=prof.get("avatar_color") or default_color_for(username),
            gradient_cfg=normalize_gradient_cfg(prof.get("gradient")),
            radius=16,
            parent=self,
        )
        card_shadow = QGraphicsDropShadowEffect(self.card)
        card_shadow.setBlurRadius(28)
        card_shadow.setXOffset(0)
        card_shadow.setYOffset(8)
        card_shadow.setColor(QColor(0, 0, 0, 165))
        self.card.setGraphicsEffect(card_shadow)

        b_lay = QVBoxLayout(self.card)
        b_lay.setContentsMargins(16, av_top_y + ring_size + 10, 16, 16)
        b_lay.setSpacing(10)

        top_badge_row = QHBoxLayout()
        top_badge_row.setContentsMargins(0, 0, 0, 0)
        top_badge_row.addStretch()
        self.status_badge = make_badge("MEMBER", BG_ELEVATED, TEXT_SECONDARY, BORDER_STRONG)
        top_badge_row.addWidget(self.status_badge)
        b_lay.addLayout(top_badge_row)

        self.av_ring = QFrame(self.card)
        self.av_ring.setFixedSize(ring_size, ring_size)
        self.av_ring.move(18, av_top_y)
        self.av_ring.setStyleSheet(
            f"background-color: {BG_SURFACE}; border: none; border-radius: {ring_size // 2}px;"
        )
        self.av_lay = QHBoxLayout(self.av_ring)
        self.av_lay.setContentsMargins(3, 3, 3, 3)
        self.av_lay.setSpacing(0)
        self.avatar_lbl = make_avatar(username, self._av_size)
        self.av_lay.addWidget(self.avatar_lbl, 0, Qt.AlignmentFlag.AlignCenter)
        self.av_ring.raise_()

        inner_card = QFrame()
        inner_card.setStyleSheet(
            f"QFrame {{ background-color: rgba(11, 13, 17, 0.84); border: 1px solid {BORDER_STRONG}; border-radius: 12px; }}"
        )
        ic_lay = QVBoxLayout(inner_card)
        ic_lay.setContentsMargins(14, 12, 14, 12)
        ic_lay.setSpacing(8)

        name_col = QVBoxLayout()
        name_col.setSpacing(2)
        self.disp_lbl = make_label(username, TEXT_PRIMARY, weight=700, size=17)
        self.handle_lbl = make_label(f"@{username}", TEXT_MUTED, weight=500, size=12)
        name_col.addWidget(self.disp_lbl)
        name_col.addWidget(self.handle_lbl)
        ic_lay.addLayout(name_col)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background-color: {BORDER_SUBTLE}; border: none;")
        ic_lay.addWidget(sep)

        ic_lay.addWidget(make_label("STATUS", TEXT_MUTED, weight=700, size=9, spacing=0.9))
        self.st_lbl = make_label("Available", TEXT_PRIMARY, size=12)
        self.st_lbl.setWordWrap(True)
        ic_lay.addWidget(self.st_lbl)

        ic_lay.addSpacing(2)
        ic_lay.addWidget(make_label("ABOUT ME", TEXT_MUTED, weight=700, size=9, spacing=0.9))
        self.bio_lbl = make_label("No bio", TEXT_MUTED, size=12)
        self.bio_lbl.setWordWrap(True)
        ic_lay.addWidget(self.bio_lbl)

        b_lay.addWidget(inner_card)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        ping_btn = QPushButton("Ping")
        ping_btn.setObjectName("primaryBtn")
        ping_btn.setMinimumHeight(34)
        ping_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ping_btn.clicked.connect(self._on_ping)

        mention_btn = QPushButton("Mention")
        mention_btn.setObjectName("secondaryBtn")
        mention_btn.setMinimumHeight(34)
        mention_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        mention_btn.clicked.connect(self._on_mention)

        act_row.addWidget(ping_btn, 1)
        act_row.addWidget(mention_btn, 1)
        b_lay.addLayout(act_row)

        root_lay.addWidget(self.card)
        self.update_profile_data(prof, is_online=is_online)

    def update_profile_data(self, profile_data, is_online=False):
        prof = profile_data if isinstance(profile_data, dict) else {}
        username = str(prof.get("username") or self.username or "user")
        disp_name = str(prof.get("display_name") or username)
        status_note = str(prof.get("status_note") or "Available")
        bio = str(prof.get("bio") or "")
        av_color = prof.get("avatar_color") or default_color_for(username)
        av_b64 = prof.get("avatar_b64")
        ban_color = prof.get("banner_color") or DEFAULT_BANNER_COLOR
        ban_kind = prof.get("banner_kind") or "color"
        ban_b64 = prof.get("banner_b64")
        grad_cfg = normalize_gradient_cfg(prof.get("gradient"))

        self.card.set_appearance(
            banner_color=ban_color,
            banner_kind=ban_kind,
            banner_b64=ban_b64,
            accent_color=av_color,
            gradient_cfg=grad_cfg,
        )

        badge_text = "ONLINE" if is_online else "MEMBER"
        badge_bg = "rgba(46, 160, 67, 0.18)" if is_online else BG_ELEVATED
        badge_fg = SUCCESS if is_online else TEXT_SECONDARY
        badge_border = "rgba(46, 160, 67, 0.45)" if is_online else BORDER_STRONG
        self.status_badge.setText(badge_text)
        self.status_badge.setVisible(bool(is_online))
        self.status_badge.setStyleSheet(
            f"background-color: {badge_bg}; color: {badge_fg};"
            f" border: 1px solid {badge_border}; border-radius: 5px;"
            f" padding: 2px 8px; font-size: 11px; font-weight: 600;"
        )

        new_av = make_avatar(disp_name, self._av_size, custom_color=av_color, avatar_b64=av_b64)
        self.av_lay.removeWidget(self.avatar_lbl)
        self.avatar_lbl.deleteLater()
        self.avatar_lbl = new_av
        self.av_lay.addWidget(self.avatar_lbl, 0, Qt.AlignmentFlag.AlignCenter)

        self.disp_lbl.setText(disp_name)
        self.disp_lbl.setStyleSheet(
            f"color: {av_color or TEXT_PRIMARY}; background: transparent; border: none;"
            f" padding: 0px; margin: 0px; font-weight: 700; font-size: 17px;"
        )
        self.handle_lbl.setText(f"@{username}")
        self.st_lbl.setText(status_note)
        self.bio_lbl.setText(bio if bio else "No bio")
        self.bio_lbl.setStyleSheet(
            f"color: {TEXT_SECONDARY if bio else TEXT_MUTED}; background: transparent; border: none;"
            f" padding: 0px; margin: 0px; font-size: 12px;"
        )
        if self.layout() is not None:
            self.layout().activate()
        self.adjustSize()

    def _on_ping(self):
        self.ping_requested.emit(self.username)
        self.close()

    def _on_mention(self):
        self.mention_requested.emit(self.username)
        self.close()

    def popup_near(self, anchor_widget):
        if self.layout() is not None:
            self.layout().activate()
        self.adjustSize()
        global_pos = None
        if anchor_widget is not None:
            try:
                if anchor_widget.isVisible():
                    global_pos = anchor_widget.mapToGlobal(QPoint(anchor_widget.width() + 12, -90))
            except RuntimeError:
                global_pos = None
        if global_pos is None:
            if self._last_global_pos is not None:
                global_pos = self._last_global_pos
            else:
                global_pos = QPoint(140, 120)
        screen = QApplication.screenAt(global_pos) or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = max(avail.left() + 12, min(global_pos.x(), avail.right() - self.width() - 12))
            y = max(avail.top() + 16, min(global_pos.y(), avail.bottom() - self.height() - 24))
            global_pos = QPoint(x, y)
        self._last_global_pos = global_pos
        self.move(global_pos)
        self.show()

    def cleanup_resources(self):
        self.card._anim_timer.stop()
        self.card._cleanup_media()


# ---------- Mentions / Pings & Room Members Popover ----------

MENTION_TOKEN_RE = re.compile(r"(?<![\w@])@(everyone|here|[\w.\-]{2,24})", re.IGNORECASE)


def parse_message_mentions(text, current_username="", current_display_name=""):
    """Return dict with ping metadata: has_everyone, has_here, targets(list[str]), is_ping_for_me(bool)."""
    if not text or not isinstance(text, str):
        return {"has_everyone": False, "has_here": False, "targets": [], "is_ping_for_me": False}
    matches = MENTION_TOKEN_RE.findall(text)
    has_everyone = False
    has_here = False
    targets = []
    seen = set()
    me_u = (current_username or "").strip().casefold()
    me_d = (current_display_name or "").strip().casefold()
    is_for_me = False

    for raw_tok in matches:
        tok_cf = raw_tok.casefold()
        if tok_cf == "everyone":
            has_everyone = True
            is_for_me = True
        elif tok_cf == "here":
            has_here = True
            is_for_me = True
        else:
            if tok_cf not in seen:
                seen.add(tok_cf)
                targets.append(raw_tok)
            if (me_u and tok_cf == me_u) or (me_d and tok_cf == me_d):
                is_for_me = True

    return {
        "has_everyone": has_everyone,
        "has_here": has_here,
        "targets": targets,
        "is_ping_for_me": is_for_me,
    }


def format_rich_message_html(text, current_username="", current_display_name=""):
    """Escape plain text safely and style @everyone, @here and @username tokens as highlighted pills."""
    if not text:
        return ""
    me_u = (current_username or "").strip().casefold()
    me_d = (current_display_name or "").strip().casefold()
    parts = []
    last_idx = 0
    for m in MENTION_TOKEN_RE.finditer(text):
        start, end = m.span()
        if start > last_idx:
            parts.append(_html.escape(text[last_idx:start]).replace("\n", "<br>"))
        token_full = text[start:end]
        ident = m.group(1)
        ident_cf = ident.casefold()
        escaped_tok = _html.escape(token_full)
        if ident_cf in ("everyone", "here"):
            parts.append(
                f'<span style="background-color: rgba(245, 166, 35, 0.24); color: #ffd166;'
                f' border-radius: 4px; padding: 1px 5px; font-weight: 700;">{escaped_tok}</span>'
            )
        elif (me_u and ident_cf == me_u) or (me_d and ident_cf == me_d):
            parts.append(
                f'<span style="background-color: rgba(245, 166, 35, 0.22); color: #ffcf5c;'
                f' border-radius: 4px; padding: 1px 5px; font-weight: 700;">{escaped_tok}</span>'
            )
        else:
            parts.append(
                f'<span style="background-color: rgba(94, 106, 210, 0.25); color: #a5b4fc;'
                f' border-radius: 4px; padding: 1px 5px; font-weight: 600;">{escaped_tok}</span>'
            )
        last_idx = end
    if last_idx < len(text):
        parts.append(_html.escape(text[last_idx:]).replace("\n", "<br>"))
    return "".join(parts)


class RoomMembersPopover(QWidget):
    """Popover showing room members (Online & Offline) with quick Mention / Ping / Profile actions."""

    mention_selected = pyqtSignal(str)
    ping_selected = pyqtSignal(str)
    profile_selected = pyqtSignal(str, object)

    def __init__(self, room_name, room_code, members_info, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(324)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(0)

        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background-color: {BG_SURFACE}; border: 1px solid {BORDER_STRONG}; border-radius: 14px; }}"
        )
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(26)
        shadow.setXOffset(0)
        shadow.setYOffset(8)
        shadow.setColor(QColor(0, 0, 0, 165))
        card.setGraphicsEffect(shadow)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_col.addWidget(make_label(f"#{room_name}", TEXT_PRIMARY, weight=700, size=14))
        online_cnt = sum(1 for m in members_info if m.get("online"))
        title_col.addWidget(
            make_label(
                f"{online_cnt} online · {len(members_info)} members",
                TEXT_SECONDARY,
                size=11,
            )
        )
        hdr.addLayout(title_col, 1)
        hdr.addWidget(make_badge(room_code, BG_ELEVATED, ACCENT_HOVER, BORDER_STRONG))
        lay.addLayout(hdr)

        ping_all_btn = QPushButton("  Mention @everyone")
        ping_all_btn.setObjectName("secondaryBtn")
        ping_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ping_all_btn.clicked.connect(lambda: (self.mention_selected.emit("everyone"), self.close()))
        lay.addWidget(ping_all_btn)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background-color: {BORDER_SUBTLE}; border: none;")
        lay.addWidget(sep)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMaximumHeight(320)
        list_host = QWidget()
        list_host.setStyleSheet("background: transparent;")
        list_lay = QVBoxLayout(list_host)
        list_lay.setContentsMargins(0, 0, 2, 0)
        list_lay.setSpacing(6)

        if not members_info:
            list_lay.addWidget(make_label("No members yet", TEXT_MUTED, size=12))
        else:
            for m in members_info:
                uname = m.get("username") or "?"
                disp = m.get("display_name") or uname
                is_on = bool(m.get("online"))
                is_me = bool(m.get("is_me"))
                av_color = m.get("avatar_color") or default_color_for(uname)
                av_b64 = m.get("avatar_b64")

                row = QFrame()
                row.setStyleSheet(
                    f"QFrame {{ background-color: {BG_CARD}; border: 1px solid {BORDER_SUBTLE}; border-radius: 9px; }}"
                    f"QFrame:hover {{ background-color: {BG_ELEVATED}; border: 1px solid {BORDER_STRONG}; }}"
                )
                r_lay = QHBoxLayout(row)
                r_lay.setContentsMargins(9, 7, 9, 7)
                r_lay.setSpacing(9)

                av_lbl = make_avatar(disp, 30, custom_color=av_color, avatar_b64=av_b64)
                av_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
                av_lbl.mousePressEvent = lambda ev, u=uname, w=av_lbl: (
                    self.close(),
                    self.profile_selected.emit(u, w),
                )
                r_lay.addWidget(av_lbl)

                info_c = QVBoxLayout()
                info_c.setSpacing(1)
                n_row = QHBoxLayout()
                n_row.setSpacing(5)
                n_row.addWidget(make_label(disp, av_color if is_on else TEXT_SECONDARY, weight=600, size=12))
                if is_me:
                    n_row.addWidget(make_badge("YOU", ACCENT_SUBTLE, ACCENT_HOVER, "rgba(110, 123, 242, 0.35)"))
                n_row.addStretch()
                info_c.addLayout(n_row)

                st_row = QHBoxLayout()
                st_row.setSpacing(5)
                dot = QLabel()
                dot.setFixedSize(7, 7)
                dot.setStyleSheet(
                    f"background-color: {SUCCESS if is_on else TEXT_MUTED}; border-radius: 3px; border: none;"
                )
                st_txt = f"@{uname} · {'Online' if is_on else 'Offline'}"
                st_row.addWidget(dot)
                st_row.addWidget(make_label(st_txt, TEXT_MUTED, size=10))
                st_row.addStretch()
                info_c.addLayout(st_row)

                r_lay.addLayout(info_c, 1)

                if not is_me:
                    m_btn = QPushButton("@")
                    m_btn.setFixedSize(26, 26)
                    m_btn.setToolTip(f"Ping / Mention @{uname}")
                    m_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    m_btn.setStyleSheet(
                        f"QPushButton {{ background-color: {BG_BASE}; color: {TEXT_SECONDARY};"
                        f" border: 1px solid {BORDER_STRONG}; border-radius: 6px; font-weight: 700; font-size: 12px; }}"
                        f"QPushButton:hover {{ background-color: {ACCENT}; color: #ffffff; border: 1px solid {ACCENT}; }}"
                    )
                    m_btn.clicked.connect(lambda _=False, u=uname: (self.mention_selected.emit(u), self.close()))
                    r_lay.addWidget(m_btn)

                list_lay.addWidget(row)

        list_lay.addStretch()
        scroll.setWidget(list_host)
        lay.addWidget(scroll)

        outer.addWidget(card)

    def popup_below(self, anchor_widget):
        self.adjustSize()
        if anchor_widget is not None and anchor_widget.isVisible():
            pos = anchor_widget.mapToGlobal(QPoint(anchor_widget.width() - self.width(), anchor_widget.height() + 6))
        else:
            pos = QPoint(300, 90)
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = max(avail.left() + 12, min(pos.x(), avail.right() - self.width() - 12))
            y = max(avail.top() + 12, min(pos.y(), avail.bottom() - self.height() - 12))
            pos = QPoint(x, y)
        self.move(pos)
        self.show()


# ---------- Message Row (Right-Click Context Menu + Click Profile) ----------

class MessageRow(QFrame):
    profile_clicked = pyqtSignal(str, object)
    delete_clicked = pyqtSignal(str)
    copy_text_clicked = pyqtSignal(str)
    mention_user_clicked = pyqtSignal(str)
    ping_user_clicked = pyqtSignal(str)

    def __init__(
        self,
        display_name,
        username,
        text,
        time_str,
        is_mine,
        custom_color=None,
        avatar_b64=None,
        attachment=None,
        message_id="",
        deleted=False,
        current_username="",
        current_display_name="",
    ):
        super().__init__()
        self.username = username
        self.display_name = display_name or username
        self.is_mine = is_mine
        self.text = text
        self.time_str = time_str
        self.message_id = message_id or ""
        self.deleted = bool(deleted)
        self.current_username = current_username or ""
        self.current_display_name = current_display_name or ""
        self.attachment = None if self.deleted else (attachment if isinstance(attachment, dict) else None)
        self._movie = None
        self._temp_gif_path = None

        self.mention_info = (
            {"has_everyone": False, "has_here": False, "targets": [], "is_ping_for_me": False}
            if self.deleted
            else parse_message_mentions(text, self.current_username, self.current_display_name)
        )
        self.is_ping_highlighted = bool(self.mention_info.get("is_ping_for_me"))
        self.has_any_mention = bool(
            self.is_ping_highlighted or self.mention_info.get("targets")
        )

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        self.setObjectName("msgRow")
        if self.is_ping_highlighted:
            self.setStyleSheet(
                "QFrame#msgRow { background-color: rgba(245, 166, 35, 0.10); border: none;"
                " border-left: 3px solid #f5a623; border-radius: 10px; }"
                "QFrame#msgRow:hover { background-color: rgba(245, 166, 35, 0.16); }"
            )
        elif self.has_any_mention:
            self.setStyleSheet(
                "QFrame#msgRow { background-color: rgba(94, 106, 210, 0.08); border: none;"
                " border-left: 3px solid #6e7bf2; border-radius: 10px; }"
                "QFrame#msgRow:hover { background-color: rgba(94, 106, 210, 0.14); }"
            )
        elif is_mine:
            self.setStyleSheet(
                "QFrame#msgRow { background-color: rgba(94, 106, 210, 0.07); border: none; border-radius: 12px; }"
                "QFrame#msgRow:hover { background-color: rgba(94, 106, 210, 0.12); }"
            )
        else:
            self.setStyleSheet(
                "QFrame#msgRow { background-color: transparent; border: none; border-radius: 12px; }"
                "QFrame#msgRow:hover { background-color: rgba(255, 255, 255, 0.035); }"
            )

        self.outer = QHBoxLayout(self)
        self.outer.setContentsMargins(14, 9, 14, 9)
        self.outer.setSpacing(14)
        self.outer.setAlignment(Qt.AlignmentFlag.AlignTop)

        avatar_seed = display_name or username
        self.avatar = make_avatar(avatar_seed, 38, custom_color=custom_color, avatar_b64=avatar_b64)
        self.avatar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.avatar.setToolTip(f"View {display_name or username}'s profile")
        self.avatar.mousePressEvent = self._on_avatar_click
        self.outer.addWidget(self.avatar, 0, Qt.AlignmentFlag.AlignTop)

        content_col = QVBoxLayout()
        content_col.setContentsMargins(0, 0, 0, 0)
        content_col.setSpacing(5)
        content_col.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.header_row = QHBoxLayout()
        self.header_row.setContentsMargins(0, 0, 0, 0)
        self.header_row.setSpacing(8)

        author_color = (
            custom_color
            if custom_color
            else (ACCENT_HOVER if is_mine else default_color_for(username))
        )
        self.author_lbl = make_label(
            display_name or username,
            color=author_color,
            weight=600,
            size=14,
        )
        self.author_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        self.author_lbl.mousePressEvent = self._on_avatar_click
        self.header_row.addWidget(self.author_lbl)

        self.handle_lbl = None
        if username and display_name and display_name.casefold() != username.casefold():
            self.handle_lbl = make_label(f"@{username}", color=TEXT_MUTED, weight=500, size=11)
            self.header_row.addWidget(self.handle_lbl)

        if time_str:
            self.header_row.addWidget(make_label(time_str, color=TEXT_MUTED, weight=500, size=11))

        self.header_row.addStretch()
        content_col.addLayout(self.header_row)

        if self.deleted:
            del_lbl = make_label("Message deleted", color=TEXT_MUTED, weight=400, size=13)
            content_col.addWidget(del_lbl)
        elif text:
            body = QLabel()
            if self.has_any_mention:
                body.setTextFormat(Qt.TextFormat.RichText)
                body.setText(
                    format_rich_message_html(
                        text,
                        current_username=self.current_username,
                        current_display_name=self.current_display_name,
                    )
                )
            else:
                body.setTextFormat(Qt.TextFormat.PlainText)
                body.setText(text)
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            body.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            body.customContextMenuRequested.connect(self._show_context_menu)
            body.setStyleSheet(
                f"color: {TEXT_PRIMARY}; background: transparent; border: none;"
                f" padding: 0px; margin: 0px; font-size: 14px; font-weight: 400;"
            )
            content_col.addWidget(body)

        if self.attachment:
            att_widget = self._build_attachment_widget(self.attachment)
            if att_widget is not None:
                content_col.addWidget(att_widget, 0, Qt.AlignmentFlag.AlignLeft)

        self.outer.addLayout(content_col, 1)

    def _on_avatar_click(self, ev):
        if hasattr(ev, "button") and ev.button() != Qt.MouseButton.LeftButton:
            return
        self.profile_clicked.emit(self.username, self.avatar)

    def _show_context_menu(self, pos):
        menu = QMenu(self)

        if self.text and not self.deleted:
            act_copy = QAction("Copy Message Text", menu)
            act_copy.triggered.connect(lambda: self.copy_text_clicked.emit(self.text))
            menu.addAction(act_copy)

        if self.username:
            act_profile = QAction(f"View Profile (@{self.username})", menu)
            act_profile.triggered.connect(lambda: self.profile_clicked.emit(self.username, self.avatar))
            menu.addAction(act_profile)

            act_mention = QAction(f"Mention @{self.username}", menu)
            act_mention.triggered.connect(lambda: self.mention_user_clicked.emit(self.username))
            menu.addAction(act_mention)

            act_ping = QAction(f"Ping @{self.username}", menu)
            act_ping.triggered.connect(lambda: self.ping_user_clicked.emit(self.username))
            menu.addAction(act_ping)

        if self.is_mine and not self.deleted and self.message_id:
            menu.addSeparator()
            act_del = QAction("Delete Message", menu)
            act_del.triggered.connect(lambda: self.delete_clicked.emit(self.message_id))
            menu.addAction(act_del)

        global_pos = self.mapToGlobal(pos) if isinstance(pos, QPoint) else QPoint(0, 0)
        menu.exec(global_pos)

    def _build_attachment_widget(self, att):
        kind = att.get("kind")
        b64_data = att.get("data_b64", "")
        label_name = str(att.get("name") or "")

        bubble = QFrame()
        bubble.setObjectName("mediaBubble")
        b_lay = QVBoxLayout(bubble)
        b_lay.setContentsMargins(10, 10, 10, 10)
        b_lay.setSpacing(6)

        if kind == "gif" and isinstance(b64_data, str) and b64_data.strip():
            try:
                raw = base64.b64decode(b64_data, validate=True)
                tmp_dir = DATA_DIR / "tmp_media"
                tmp_dir.mkdir(parents=True, exist_ok=True)
                tmp_file = tmp_dir / f"gif_{secrets.token_hex(6)}.gif"
                tmp_file.write_bytes(raw)
                self._temp_gif_path = tmp_file

                movie_lbl = QLabel()
                movie_lbl.setStyleSheet("background: transparent; border: none;")
                movie = QMovie(str(tmp_file))
                if movie.isValid():
                    probe = QImage()
                    probe.loadFromData(raw)
                    max_w, max_h = 300, 220
                    if not probe.isNull() and (probe.width() > max_w or probe.height() > max_h):
                        scale_ratio = min(max_w / probe.width(), max_h / probe.height())
                        movie.setScaledSize(
                            QSize(
                                max(64, int(probe.width() * scale_ratio)),
                                max(64, int(probe.height() * scale_ratio)),
                            )
                        )
                    movie_lbl.setMovie(movie)
                    self._movie = movie
                    b_lay.addWidget(movie_lbl)
                    movie.start()
                else:
                    pm = b64_to_scaled_pixmap(b64_data, 300, 220)
                    if pm:
                        movie_lbl.setPixmap(pm)
                        b_lay.addWidget(movie_lbl)
            except Exception:
                b_lay.addWidget(make_label("Unable to render GIF attachment.", TEXT_MUTED, size=12))
        else:
            pm = b64_to_scaled_pixmap(b64_data, 320, 240)
            img_lbl = QLabel()
            img_lbl.setStyleSheet("background: transparent; border: none;")
            if pm:
                img_lbl.setPixmap(pm)
                b_lay.addWidget(img_lbl)
            else:
                b_lay.addWidget(make_label("Image attachment preview unavailable.", TEXT_MUTED, size=12))

        if label_name and kind == "image":
            cap = make_label(label_name, TEXT_MUTED, size=11)
            b_lay.addWidget(cap)

        return bubble

    def deleteLater(self):
        if self._movie is not None:
            try:
                self._movie.stop()
            except Exception:
                pass
            self._movie = None
        if self._temp_gif_path is not None:
            try:
                if self._temp_gif_path.exists():
                    self._temp_gif_path.unlink()
            except OSError:
                pass
            self._temp_gif_path = None
        super().deleteLater()

    def update_profile(self, display_name, custom_color=None, avatar_b64=None):
        self.display_name = display_name or self.username
        avatar_seed = self.display_name
        new_av = make_avatar(avatar_seed, 38, custom_color=custom_color, avatar_b64=avatar_b64)
        new_av.setCursor(Qt.CursorShape.PointingHandCursor)
        new_av.setToolTip(f"View {self.display_name}'s profile")
        new_av.mousePressEvent = self._on_avatar_click

        idx = self.outer.indexOf(self.avatar)
        self.outer.removeWidget(self.avatar)
        self.avatar.deleteLater()
        self.avatar = new_av
        if idx >= 0:
            self.outer.insertWidget(idx, self.avatar, 0, Qt.AlignmentFlag.AlignTop)
        else:
            self.outer.addWidget(self.avatar, 0, Qt.AlignmentFlag.AlignTop)

        author_color = (
            custom_color
            if custom_color
            else (ACCENT_HOVER if self.is_mine else default_color_for(self.username))
        )
        self.author_lbl.setText(self.display_name)
        self.author_lbl.setStyleSheet(
            f"color: {author_color}; background: transparent; border: none;"
            f" padding: 0px; margin: 0px; font-weight: 600; font-size: 14px;"
        )

        show_handle = bool(self.username and display_name and display_name.casefold() != self.username.casefold())
        if show_handle:
            if self.handle_lbl is None:
                self.handle_lbl = make_label(f"@{self.username}", color=TEXT_MUTED, weight=500, size=11)
                self.header_row.insertWidget(1, self.handle_lbl)
            else:
                self.handle_lbl.setText(f"@{self.username}")
                self.handle_lbl.setVisible(True)
        elif self.handle_lbl is not None:
            self.handle_lbl.setVisible(False)

    def mark_deleted(self):
        self.deleted = True
        self.attachment = None
        for i in reversed(range(self.outer.count())):
            item = self.outer.itemAt(i)
            lay = item.layout() if item else None
            if lay and lay is not self.header_row:
                while lay.count() > 1:
                    sub = lay.takeAt(1)
                    if sub.widget():
                        sub.widget().deleteLater()
                lay.addWidget(make_label("Message deleted", color=TEXT_MUTED, weight=400, size=13))


# ---------- Authenticated Dashboard ----------

class DashboardPage(QWidget):
    logged_out = pyqtSignal()

    def __init__(self, username, ws):
        super().__init__()
        self.username = username
        self.ws = ws
        self.online = True
        self.ws_token = ""
        self.ws_password = ""
        self.room_members_cache = {}
        self.room_members_loaded = set()
        self._members_retry = {}
        self._closing = False
        self._reconnecting = False
        self._reconnect_attempts = 0
        self._reconnect_worker = None
        self.active_room_code = None
        self._workers = set()
        self._active_popover = None

        self.profile_file = DATA_DIR / f"profile_{username.casefold()}.json"
        self.profile = load_json(self.profile_file, {})
        if not isinstance(self.profile, dict):
            self.profile = {}

        self.display_name = (
            self.profile.get("display_name")
            if isinstance(self.profile.get("display_name"), str) and self.profile.get("display_name").strip()
            else username
        )
        self.status_note = (
            self.profile.get("status_note")
            if isinstance(self.profile.get("status_note"), str)
            else "Available"
        )
        self.avatar_color = (
            self.profile.get("avatar_color")
            if isinstance(self.profile.get("avatar_color"), str) and self.profile.get("avatar_color") in AVATAR_COLORS
            else default_color_for(username)
        )
        self.avatar_b64 = (
            self.profile.get("avatar_b64")
            if isinstance(self.profile.get("avatar_b64"), str) and self.profile.get("avatar_b64").strip()
            else None
        )
        self.bio_text = (
            self.profile.get("bio")
            if isinstance(self.profile.get("bio"), str)
            else ""
        )
        self.banner_color = (
            self.profile.get("banner_color")
            if isinstance(self.profile.get("banner_color"), str) and re.match(r"^#[0-9a-fA-F]{6}$", self.profile.get("banner_color").strip())
            else DEFAULT_BANNER_COLOR
        )
        self.banner_kind = (
            self.profile.get("banner_kind")
            if self.profile.get("banner_kind") in ("color", "image", "gif")
            else "color"
        )
        self.banner_b64 = (
            self.profile.get("banner_b64")
            if isinstance(self.profile.get("banner_b64"), str) and self.profile.get("banner_b64").strip()
            else None
        )
        self.gradient_cfg = normalize_gradient_cfg(self.profile.get("gradient"))
        self.peer_profiles = self.profile.get("peer_profiles") if isinstance(self.profile.get("peer_profiles"), dict) else {}
        self.online_users = []
        self.room_avatars = self.profile.get("room_avatars") if isinstance(self.profile.get("room_avatars"), dict) else {}
        self.room_owners = {}  # cod camera -> username creator (venit de la server)

        self.rooms = self.profile.get("rooms")
        if not isinstance(self.rooms, list) or not self.rooms:
            self.rooms = [{"code": "GLOBAL-0001", "name": "General Lobby"}]
        self.friends = self.profile.get("friends") if isinstance(self.profile.get("friends"), list) else []
        self.outgoing_requests = (
            self.profile.get("outgoing_requests")
            if isinstance(self.profile.get("outgoing_requests"), list)
            else []
        )
        self.incoming_requests = (
            self.profile.get("incoming_requests")
            if isinstance(self.profile.get("incoming_requests"), list)
            else []
        )
        self.peer_avatars_file = DATA_DIR / f"peers_{username.casefold()}.json"
        self.peer_avatars = load_json(self.peer_avatars_file, {})
        if not isinstance(self.peer_avatars, dict):
            self.peer_avatars = {}
        self.save_profile()

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- LEFT SIDEBAR ---
        sidebar = QFrame()
        self.sidebar = sidebar
        self.sidebar.setMinimumWidth(68)
        self.sidebar.setMaximumWidth(260)
        self.sidebar.setFixedWidth(260)
        sidebar.setStyleSheet(
            f"QFrame {{ background-color: {BG_SURFACE}; border-right: 1px solid {BORDER_SUBTLE}; }}"
        )
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(14, 16, 14, 16)
        sb_layout.setSpacing(8)

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(4, 0, 4, 6)
        brand_row.setSpacing(9)
        b_logo = QLabel()
        b_logo.setPixmap(make_vector_icon("logo", size=22).pixmap(22, 22))
        b_logo.setStyleSheet("background: transparent; border: none;")
        brand_row.addWidget(b_logo)
        brand_row.addWidget(make_label("MultiChat", TEXT_PRIMARY, weight=800, size=15))
        brand_row.addStretch()
        sb_layout.addLayout(brand_row)

        profile_card = QFrame()
        profile_card.setObjectName("subCard")
        p_lay = QHBoxLayout(profile_card)
        p_lay.setContentsMargins(10, 9, 10, 9)
        p_lay.setSpacing(10)

        self.sidebar_avatar = make_avatar(
            self.display_name, 38, custom_color=self.avatar_color, avatar_b64=self.avatar_b64
        )
        p_lay.addWidget(self.sidebar_avatar)

        u_col = QVBoxLayout()
        u_col.setContentsMargins(0, 0, 0, 0)
        u_col.setSpacing(2)

        self.sidebar_display_lbl = make_label(self.display_name, TEXT_PRIMARY, weight=700, size=13)
        self.sidebar_handle_lbl = make_label(f"@{self.username}", TEXT_MUTED, weight=500, size=11)

        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 2, 0, 0)
        status_row.setSpacing(6)
        self.status_dot = QLabel()
        self.status_dot.setFixedSize(7, 7)
        self.status_dot.setStyleSheet(f"background-color: {SUCCESS}; border: none; border-radius: 3px;")
        self.conn_status = make_label("Connected", TEXT_SECONDARY, weight=500, size=11)
        status_row.addWidget(self.status_dot)
        status_row.addWidget(self.conn_status)
        status_row.addStretch()

        u_col.addWidget(self.sidebar_display_lbl)
        u_col.addWidget(self.sidebar_handle_lbl)
        u_col.addLayout(status_row)

        p_lay.addLayout(u_col, 1)

        self.customize_icon_btn = QPushButton()
        self.customize_icon_btn.setObjectName("iconActionBtn")
        self.customize_icon_btn.setCheckable(True)
        self.customize_icon_btn.setFixedSize(32, 32)
        self.customize_icon_btn.setIcon(make_vector_icon("sliders", TEXT_PRIMARY, 15))
        self.customize_icon_btn.setIconSize(QSize(15, 15))
        self.customize_icon_btn.setToolTip("Customize Profile")
        self.customize_icon_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.customize_icon_btn.clicked.connect(self.show_profile_view)

        p_lay.addWidget(self.customize_icon_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        sb_layout.addWidget(profile_card)
        sb_layout.addSpacing(6)

        self.nav_home_btn = QPushButton("  Home")
        self.nav_home_btn.setIcon(make_vector_icon("home", TEXT_PRIMARY, 16))
        self.nav_home_btn.setIconSize(QSize(16, 16))

        self.nav_friends_btn = QPushButton("  Friends")
        self.nav_friends_btn.setIcon(make_vector_icon("users", TEXT_PRIMARY, 16))
        self.nav_friends_btn.setIconSize(QSize(16, 16))

        for btn in (self.nav_home_btn, self.nav_friends_btn):
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ text-align: left; background: transparent; color: {TEXT_SECONDARY};"
                f" border: 1px solid transparent; border-radius: 8px; padding: 9px 12px; font-weight: 600; font-size: 13px; }}"
                f"QPushButton:hover {{ background: {BG_ELEVATED}; color: {TEXT_PRIMARY}; }}"
                f"QPushButton:checked {{ background: {BG_ELEVATED}; color: {TEXT_PRIMARY}; border: 1px solid {BORDER_STRONG}; }}"
            )
            sb_layout.addWidget(btn)

        self.nav_home_btn.clicked.connect(self.show_home_view)
        self.nav_friends_btn.clicked.connect(self.show_friends_view)

        sb_layout.addSpacing(10)
        rooms_hdr_row = QHBoxLayout()
        rooms_hdr_row.setContentsMargins(6, 0, 6, 0)
        rooms_hdr_row.addWidget(make_label("ROOMS", TEXT_MUTED, weight=700, size=10, spacing=0.8))
        rooms_hdr_row.addStretch()
        add_room_btn = QPushButton()
        add_room_btn.setFixedSize(24, 24)
        add_room_btn.setIcon(make_vector_icon("plus", TEXT_SECONDARY, 13))
        add_room_btn.setIconSize(QSize(13, 13))
        add_room_btn.setToolTip("Create or join a room")
        add_room_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_room_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; border: 1px solid {BORDER_STRONG}; border-radius: 6px; }}"
            f"QPushButton:hover {{ background: {BG_ELEVATED}; border: 1px solid {ACCENT}; }}"
        )
        add_room_btn.clicked.connect(self.show_home_view)
        rooms_hdr_row.addWidget(add_room_btn)
        sb_layout.addLayout(rooms_hdr_row)

        self.rooms_list = QListWidget()
        self.rooms_list.setIconSize(QSize(26, 26))
        self.rooms_list.setStyleSheet(
            f"QListWidget {{ background: transparent; border: none; outline: none; }}"
            f"QListWidget::item {{ background: transparent; border: 1px solid transparent;"
            f" border-radius: 9px; padding: 9px 10px; margin-bottom: 2px; color: {TEXT_SECONDARY}; font-size: 13px; }}"
            f"QListWidget::item:hover {{ background: {BG_CARD}; color: {TEXT_PRIMARY}; }}"
            f"QListWidget::item:selected {{ background: {ACCENT_SUBTLE}; border: 1px solid rgba(94, 106, 210, 0.35); color: {TEXT_PRIMARY}; }}"
        )
        self.rooms_list.itemClicked.connect(self.on_room_item_clicked)
        self.rooms_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.rooms_list.customContextMenuRequested.connect(self.on_rooms_list_context_menu)
        sb_layout.addWidget(self.rooms_list)

        logout_btn = QPushButton("  Sign Out")
        logout_btn.setIcon(make_vector_icon("logout", TEXT_SECONDARY, 15))
        logout_btn.setObjectName("ghostBtn")
        logout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        logout_btn.clicked.connect(self.handle_logout)
        sb_layout.addWidget(logout_btn)

        root.addWidget(sidebar)

        # --- RIGHT CONTENT STACK ---
        self.stack = QStackedWidget()
        self.stack.setStyleSheet(f"QStackedWidget {{ background-color: {BG_BASE}; }}")

        self.home_view = self._build_home_view()
        self.chat_view = self._build_chat_view()
        self.friends_view = self._build_friends_view()
        self.profile_view = self._build_profile_view()

        self.stack.addWidget(self.home_view)
        self.stack.addWidget(self.chat_view)
        self.stack.addWidget(self.friends_view)
        self.stack.addWidget(self.profile_view)
        root.addWidget(self.stack)

        self.refresh_rooms_sidebar()
        self.refresh_friends_ui()
        self.show_home_view()

        self.receiver = ReceiverThread(self.ws)
        self.receiver.message_received.connect(self.on_ws_message)
        self.receiver.connection_lost.connect(self.on_ws_lost)
        self.receiver.start()
        self._sync_rooms_with_server()
        self._members_timer = QTimer(self)
        self._members_timer.timeout.connect(self._periodic_members_refresh)
        self._members_timer.start(20000)

    # --- Persistence ---

    def save_profile(self):
        self.profile["display_name"] = self.display_name
        self.profile["status_note"] = self.status_note
        self.profile["avatar_color"] = self.avatar_color
        self.profile["avatar_b64"] = self.avatar_b64
        self.profile["bio"] = self.bio_text
        self.profile["banner_color"] = self.banner_color
        self.profile["banner_kind"] = self.banner_kind
        self.profile["banner_b64"] = self.banner_b64
        self.profile["gradient"] = self.gradient_cfg
        self.profile["peer_profiles"] = self.peer_profiles
        self.profile["rooms"] = self.rooms
        self.profile["room_avatars"] = self.room_avatars
        self.profile["friends"] = self.friends
        self.profile["outgoing_requests"] = self.outgoing_requests
        self.profile["incoming_requests"] = self.incoming_requests
        try:
            save_json(self.profile_file, self.profile)
            if hasattr(self, "peer_avatars_file") and isinstance(getattr(self, "peer_avatars", None), dict):
                save_json(self.peer_avatars_file, self.peer_avatars)
        except OSError:
            pass

    def _get_peer_appearance(self, username, fallback_disp=None, fallback_color=None, fallback_b64=None):
        u_cf = (username or "").strip().casefold()
        if u_cf == self.username.casefold():
            return self.display_name, self.avatar_color, self.avatar_b64
        prof = self.peer_profiles.get(u_cf) if isinstance(self.peer_profiles, dict) else None
        if not isinstance(prof, dict):
            prof = {}
        disp = (
            prof.get("display_name")
            if isinstance(prof.get("display_name"), str) and prof.get("display_name").strip()
            else (fallback_disp or username)
        )
        color = (
            prof.get("avatar_color")
            if isinstance(prof.get("avatar_color"), str) and prof.get("avatar_color").strip()
            else fallback_color
        )
        b64 = (
            prof.get("avatar_b64")
            if isinstance(prof.get("avatar_b64"), str) and prof.get("avatar_b64").strip()
            else (self.peer_avatars.get(u_cf) or fallback_b64)
        )
        return disp, color, b64

    def _ensure_peer_profile(self, username):
        """Cere profilul de la server daca nu avem (inca) avatarul acestui user."""
        u_cf = (username or "").strip().casefold()
        if not u_cf or u_cf == self.username.casefold():
            return
        prof = self.peer_profiles.get(u_cf) if isinstance(self.peer_profiles, dict) else None
        if isinstance(prof, dict) and prof.get("avatar_b64"):
            return
        try:
            self.ws.send(json.dumps({"type": "get_profile", "username": username}))
        except Exception:
            pass

    def room_history_file(self, code):
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", code)
        return DATA_DIR / f"room_{self.username.casefold()}_{safe}.json"

    # --- View 0: Workspace and Rooms ---

    def _build_home_view(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(44, 38, 44, 38)
        layout.setSpacing(22)

        banner = QFrame()
        banner.setObjectName("welcomeBanner")
        banner.setStyleSheet(
            "QFrame#welcomeBanner { background: qlineargradient(x1:0, y1:0, x2:1, y2:1,"
            " stop:0 rgba(94,106,210,0.34), stop:1 rgba(14,165,233,0.08));"
            " border: 1px solid rgba(94,106,210,0.40); border-radius: 18px; }"
        )
        b_lay = QHBoxLayout(banner)
        b_lay.setContentsMargins(26, 22, 26, 22)
        b_lay.setSpacing(18)
        self.home_avatar_holder = QHBoxLayout()
        self.home_avatar_holder.setContentsMargins(0, 0, 0, 0)
        self.home_avatar = make_avatar(
            self.display_name, 58, custom_color=self.avatar_color, avatar_b64=self.avatar_b64
        )
        self.home_avatar_holder.addWidget(self.home_avatar)
        b_lay.addLayout(self.home_avatar_holder)
        self.home_greeting_lbl = make_label("Welcome back", TEXT_PRIMARY, weight=800, size=26)
        b_lay.addWidget(self.home_greeting_lbl, 1)
        layout.addWidget(banner)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(14)
        self.home_stat_labels = {}
        for key, title in (("rooms", "Rooms"), ("friends", "Friends"), ("requests", "Requests"), ("online", "Online")):
            tile = QFrame()
            tile.setObjectName("subCard")
            t_lay = QVBoxLayout(tile)
            t_lay.setContentsMargins(18, 14, 18, 14)
            t_lay.setSpacing(2)
            val = make_label("0", TEXT_PRIMARY, weight=800, size=24)
            t_lay.addWidget(val)
            t_lay.addWidget(make_label(title.upper(), TEXT_MUTED, weight=700, size=10, spacing=0.9))
            self.home_stat_labels[key] = val
            stats_row.addWidget(tile, 1)
        layout.addLayout(stats_row)

        self.home_jump_wrap = QWidget()
        jw = QVBoxLayout(self.home_jump_wrap)
        jw.setContentsMargins(0, 0, 0, 0)
        jw.setSpacing(8)
        self.home_jump_row = QHBoxLayout()
        self.home_jump_row.setSpacing(10)
        jw.addLayout(self.home_jump_row)
        layout.addWidget(self.home_jump_wrap)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(22)

        create_card = make_card()
        c_lay = QVBoxLayout(create_card)
        c_lay.setContentsMargins(24, 22, 24, 24)
        c_lay.setSpacing(12)

        c_head = QHBoxLayout()
        c_head.setSpacing(12)
        c_icon = QLabel()
        c_icon.setFixedSize(38, 38)
        c_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        c_icon.setPixmap(make_vector_icon("plus", ACCENT_HOVER, 18).pixmap(18, 18))
        c_icon.setStyleSheet(
            f"background-color: {ACCENT_SUBTLE}; border: 1px solid rgba(94, 106, 210, 0.30); border-radius: 10px;"
        )
        c_head.addWidget(c_icon)
        c_head.addWidget(make_label("Create room", TEXT_PRIMARY, weight=700, size=17), 1)
        c_lay.addLayout(c_head)
        c_lay.addSpacing(4)

        self.new_room_name_input = QLineEdit()
        self.new_room_name_input.setPlaceholderText("Room name")
        self.new_room_name_input.returnPressed.connect(self.create_new_room)
        c_lay.addWidget(self.new_room_name_input)

        c_lay.addStretch()
        create_btn = QPushButton("Create room")
        create_btn.setObjectName("primaryBtn")
        create_btn.setMinimumHeight(40)
        create_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        create_btn.clicked.connect(self.create_new_room)
        c_lay.addWidget(create_btn)

        join_card = make_card()
        j_lay = QVBoxLayout(join_card)
        j_lay.setContentsMargins(24, 22, 24, 24)
        j_lay.setSpacing(12)

        j_head = QHBoxLayout()
        j_head.setSpacing(12)
        j_icon = QLabel()
        j_icon.setFixedSize(38, 38)
        j_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        j_icon.setPixmap(make_vector_icon("key", TEXT_PRIMARY, 18).pixmap(18, 18))
        j_icon.setStyleSheet(
            f"background-color: {BG_ELEVATED}; border: 1px solid {BORDER_STRONG}; border-radius: 10px;"
        )
        j_head.addWidget(j_icon)
        j_head.addWidget(make_label("Join room", TEXT_PRIMARY, weight=700, size=17), 1)
        j_lay.addLayout(j_head)
        j_lay.addSpacing(4)

        self.join_code_input = QLineEdit()
        self.join_code_input.setPlaceholderText("Room code (A7K9-M2XQ)")
        self.join_code_input.returnPressed.connect(self.join_room_by_code)
        j_lay.addWidget(self.join_code_input)

        self.join_alias_input = QLineEdit()
        self.join_alias_input.setPlaceholderText("Custom name (optional)")
        self.join_alias_input.returnPressed.connect(self.join_room_by_code)
        j_lay.addWidget(self.join_alias_input)

        j_lay.addStretch()
        join_btn = QPushButton("Join room")
        join_btn.setObjectName("secondaryBtn")
        join_btn.setMinimumHeight(40)
        join_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        join_btn.clicked.connect(self.join_room_by_code)
        j_lay.addWidget(join_btn)

        cards_row.addWidget(create_card, 1)
        cards_row.addWidget(join_card, 1)
        layout.addLayout(cards_row)
        layout.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        return scroll

    def _refresh_home_overview(self):
        """Salut, statistici si camerele recente pe ecranul principal."""
        hour = datetime.now().hour
        greet = "Good morning" if hour < 12 else ("Good afternoon" if hour < 18 else "Good evening")
        self.home_greeting_lbl.setText(f"{greet}, {self.display_name}")
        self.home_stat_labels["rooms"].setText(str(len(self.rooms)))
        self.home_stat_labels["friends"].setText(str(len(self.friends)))
        self.home_stat_labels["requests"].setText(str(len(self.incoming_requests)))
        self.home_stat_labels["online"].setText(str(len(self.online_users)))
        while self.home_jump_row.count():
            item = self.home_jump_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for room in self.rooms[:4]:
            btn = QPushButton(f"  {room['name']}")
            btn.setObjectName("secondaryBtn")
            btn.setIcon(self._room_icon(room["code"], 18, TEXT_SECONDARY))
            btn.setIconSize(QSize(18, 18))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(room["code"])
            btn.clicked.connect(lambda _=False, c=room["code"]: self.open_room(c))
            self.home_jump_row.addWidget(btn)
        self.home_jump_row.addStretch()
        self.home_jump_wrap.setVisible(bool(self.rooms))

    def _switch_stack(self, index):
        changed = self.stack.currentIndex() != index
        self.stack.setCurrentIndex(index)
        if changed:
            fade_in_widget(self.stack.currentWidget(), 220)

    def _update_empty_state(self):
        try:
            if not hasattr(self, "stack") or not hasattr(self, "empty_state"):
                return
            vp = self.scroll.viewport()
            self.empty_state.setGeometry(0, 0, vp.width(), vp.height())
            self.empty_state.setVisible(self.stack.currentIndex() == 1 and self.messages_layout.count() <= 1)
        except RuntimeError:
            pass

    # --- View 1: Active Chat Room ---

    def _build_chat_view(self):
        self.pending_attachment = None

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        top_bar = QFrame()
        top_bar.setObjectName("chatTop")
        top_bar.setFixedHeight(62)
        top_bar.setStyleSheet(
            f"QFrame#chatTop {{ background-color: {BG_SURFACE}; border: none;"
            f" border-bottom: 1px solid {BORDER_SUBTLE}; }}"
        )
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(24, 0, 20, 0)
        top_layout.setSpacing(12)

        self.chat_room_icon = QLabel()
        self.chat_room_icon.setFixedSize(34, 34)
        self.chat_room_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.chat_room_icon.setPixmap(make_vector_icon("hash", ACCENT_HOVER, 17).pixmap(17, 17))
        self.chat_room_icon.setStyleSheet(
            f"background-color: {ACCENT_SUBTLE}; border: 1px solid rgba(94, 106, 210, 0.30); border-radius: 10px;"
        )
        self.chat_title_lbl = make_label("Chat Room", TEXT_PRIMARY, weight=700, size=16)
        self.chat_code_pill = QLabel("—")
        self.chat_code_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chat_code_pill.setToolTip("Copy code")
        self.chat_code_pill.setStyleSheet(
            f"background-color: {BG_ELEVATED}; color: {TEXT_SECONDARY};"
            f" border: 1px solid {BORDER_STRONG}; border-radius: 11px;"
            f" padding: 3px 11px; font-size: 11px; font-weight: 700; letter-spacing: 0.8px;"
            f" font-family: 'Consolas', 'Cascadia Mono', monospace;"
        )
        self.chat_code_pill.mousePressEvent = self._on_code_pill_clicked

        self.chat_room_icon.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chat_room_icon.setToolTip("Change room picture")
        self.chat_room_icon.mousePressEvent = self._on_room_icon_clicked
        top_layout.addWidget(self.chat_room_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        top_layout.addWidget(self.chat_title_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        top_layout.addWidget(self.chat_code_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        top_layout.addStretch()

        self.members_btn = QPushButton("  1 online")
        self.members_btn.setIcon(make_vector_icon("users", TEXT_PRIMARY, 15))
        self.members_btn.setIconSize(QSize(15, 15))
        self.members_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.members_btn.setToolTip("Members")
        self.members_btn.setStyleSheet(
            f"QPushButton {{ background-color: {BG_ELEVATED}; color: {TEXT_PRIMARY};"
            f" border: 1px solid {BORDER_STRONG}; border-radius: 12px;"
            f" padding: 7px 14px; font-weight: 600; font-size: 12px; }}"
            f"QPushButton:hover {{ background-color: {BG_HOVER}; border: 1px solid {ACCENT}; }}"
        )
        self.members_btn.clicked.connect(self.toggle_room_members_popover)
        top_layout.addWidget(self.members_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.ping_banner = QFrame()
        self.ping_banner.setObjectName("pingBanner")
        self.ping_banner.setVisible(False)
        self.ping_banner.setStyleSheet(
            "QFrame#pingBanner { background-color: rgba(245, 166, 35, 0.16);"
            " border: none; border-bottom: 1px solid rgba(245, 166, 35, 0.48); }"
        )
        pb_l = QHBoxLayout(self.ping_banner)
        pb_l.setContentsMargins(24, 7, 24, 7)
        self.ping_banner_lbl = make_label("", "#ffd166", weight=700, size=12)
        pb_l.addWidget(self.ping_banner_lbl, 1)
        dismiss_ping_btn = QPushButton("Dismiss")
        dismiss_ping_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        dismiss_ping_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #ffd166; border: 1px solid rgba(245,166,35,0.4);"
            " border-radius: 5px; padding: 2px 8px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(245,166,35,0.2); }"
        )
        dismiss_ping_btn.clicked.connect(lambda: self.ping_banner.setVisible(False))
        pb_l.addWidget(dismiss_ping_btn)

        layout.addWidget(top_bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.msg_container = QWidget()
        self.msg_container.setStyleSheet(f"background-color: {BG_BASE};")
        self.messages_layout = QVBoxLayout(self.msg_container)
        self.messages_layout.setContentsMargins(14, 16, 14, 12)
        self.messages_layout.setSpacing(2)
        self.messages_layout.addStretch()
        self.scroll.setWidget(self.msg_container)

        self.empty_state = QFrame(self.scroll.viewport())
        self.empty_state.setStyleSheet("QFrame { background: transparent; border: none; }")
        es_lay = QVBoxLayout(self.empty_state)
        es_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        es_lay.setSpacing(10)
        es_icon = QLabel()
        es_icon.setFixedSize(60, 60)
        es_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        es_icon.setPixmap(make_vector_icon("hash", ACCENT_HOVER, 26).pixmap(26, 26))
        es_icon.setStyleSheet(
            f"background-color: {ACCENT_SUBTLE}; border: 1px solid rgba(94, 106, 210, 0.30); border-radius: 30px;"
        )
        es_row = QHBoxLayout()
        es_row.addStretch()
        es_row.addWidget(es_icon)
        es_row.addStretch()
        es_lay.addLayout(es_row)
        es_title = make_label("No messages yet", TEXT_SECONDARY, weight=600, size=14)
        es_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        es_lay.addWidget(es_title)
        self.empty_state.hide()
        self._empty_timer = QTimer(self)
        self._empty_timer.setInterval(300)
        self._empty_timer.timeout.connect(self._update_empty_state)
        self._empty_timer.start()

        layout.addWidget(self.ping_banner)
        bar = self.scroll.verticalScrollBar()
        bar.rangeChanged.connect(lambda _min, maximum: bar.setValue(maximum))
        layout.addWidget(self.scroll)

        self.attachment_bar = QFrame()
        self.attachment_bar.setObjectName("subCard")
        self.attachment_bar.setVisible(False)
        ab_lay = QHBoxLayout(self.attachment_bar)
        ab_lay.setContentsMargins(12, 8, 12, 8)
        ab_lay.setSpacing(10)
        self.attachment_badge = make_badge("PHOTO")
        self.attachment_name_lbl = make_label("", TEXT_PRIMARY, weight=600, size=12)
        clear_att_btn = QPushButton("Remove")
        clear_att_btn.setObjectName("dangerBtn")
        clear_att_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_att_btn.clicked.connect(self._clear_pending_attachment)
        ab_lay.addWidget(self.attachment_badge)
        ab_lay.addWidget(self.attachment_name_lbl, 1)
        ab_lay.addWidget(clear_att_btn)

        att_wrap = QHBoxLayout()
        att_wrap.setContentsMargins(24, 0, 24, 6)
        att_wrap.addWidget(self.attachment_bar)
        layout.addLayout(att_wrap)

        self.mention_suggest_bar = QFrame()
        self.mention_suggest_bar.setObjectName("mentionBar")
        self.mention_suggest_bar.setVisible(False)
        self.mention_suggest_bar.setStyleSheet(
            f"QFrame#mentionBar {{ background-color: {BG_BASE}; border: none; }}"
        )
        self.mention_suggest_lay = QHBoxLayout(self.mention_suggest_bar)
        self.mention_suggest_lay.setContentsMargins(24, 4, 24, 2)
        self.mention_suggest_lay.setSpacing(6)
        layout.addWidget(self.mention_suggest_bar)

        composer_wrap = QFrame()
        composer_wrap.setObjectName("composerWrap")
        composer_wrap.setStyleSheet("QFrame#composerWrap { background: transparent; border: none; }")
        cw_lay = QVBoxLayout(composer_wrap)
        cw_lay.setContentsMargins(24, 6, 24, 20)

        composer = QFrame()
        composer.setObjectName("composer")
        in_layout = QHBoxLayout(composer)
        in_layout.setContentsMargins(10, 8, 10, 8)
        in_layout.setSpacing(8)

        self.photo_btn = QPushButton()
        self.photo_btn.setObjectName("composerIcon")
        self.photo_btn.setFixedSize(44, 44)
        self.photo_btn.setIcon(make_vector_icon("photo", TEXT_PRIMARY, 24))
        self.photo_btn.setIconSize(QSize(24, 24))
        self.photo_btn.setToolTip("Photo")
        self.photo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.photo_btn.clicked.connect(self.choose_chat_photo)

        self.mention_quick_btn = QPushButton("@")
        self.mention_quick_btn.setObjectName("composerIcon")
        self.mention_quick_btn.setFixedSize(44, 44)
        self.mention_quick_btn.setToolTip("Mention")
        self.mention_quick_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mention_quick_btn.setStyleSheet("font-weight: 800; font-size: 22px;")
        self.mention_quick_btn.clicked.connect(self._open_quick_mention_menu)

        self.msg_input = QLineEdit()
        self.msg_input.setObjectName("composerInput")
        self.msg_input.setPlaceholderText("Message")
        self.msg_input.setMinimumHeight(44)
        self.msg_input.textChanged.connect(self._on_msg_input_changed)
        self.msg_input.returnPressed.connect(self.send_message)

        self.send_btn = QPushButton()
        self.send_btn.setObjectName("sendBtn")
        self.send_btn.setFixedSize(44, 44)
        self.send_btn.setIcon(make_vector_icon("send", "#ffffff", 22))
        self.send_btn.setIconSize(QSize(22, 22))
        self.send_btn.setToolTip("Send")
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.clicked.connect(self.send_message)

        in_layout.addWidget(self.photo_btn)
        in_layout.addWidget(self.mention_quick_btn)
        in_layout.addWidget(self.msg_input, 1)
        in_layout.addWidget(self.send_btn)
        cw_lay.addWidget(composer)
        layout.addWidget(composer_wrap)
        return page

    # --- View 2: Friends and Requests ---

    def _build_friends_view(self):
        page = QWidget()
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        content = QWidget()
        content.setStyleSheet(f"background-color: {BG_BASE};")
        scroll.setWidget(content)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(44, 36, 44, 36)
        layout.setSpacing(22)

        layout.addWidget(make_label("Friends", TEXT_PRIMARY, weight=800, size=26))

        search_card = make_card()
        s_layout = QVBoxLayout(search_card)
        s_layout.setContentsMargins(22, 18, 22, 18)
        s_layout.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.friend_search_input = QLineEdit()
        self.friend_search_input.setPlaceholderText("Add a friend by username")
        self.friend_search_input.returnPressed.connect(self.search_and_request_friend)

        add_friend_btn = QPushButton("  Add")
        add_friend_btn.setIcon(make_vector_icon("plus", "#ffffff", 15))
        add_friend_btn.setObjectName("primaryBtn")
        add_friend_btn.setMinimumWidth(96)
        add_friend_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_friend_btn.clicked.connect(self.search_and_request_friend)

        row.addWidget(self.friend_search_input)
        row.addWidget(add_friend_btn)
        s_layout.addLayout(row)

        self.friend_search_status = make_label("", TEXT_SECONDARY, size=12)
        s_layout.addWidget(self.friend_search_status)
        layout.addWidget(search_card)

        lower_row = QHBoxLayout()
        lower_row.setSpacing(20)

        left_col = QVBoxLayout()
        left_col.setSpacing(18)

        inc_card = make_card()
        inc_lay = QVBoxLayout(inc_card)
        inc_lay.setContentsMargins(22, 20, 22, 20)
        inc_lay.setSpacing(12)
        inc_hdr = QHBoxLayout()
        inc_hdr.addWidget(make_label("Requests", TEXT_PRIMARY, weight=700, size=15))
        inc_hdr.addStretch()
        self.incoming_badge = make_badge("0")
        inc_hdr.addWidget(self.incoming_badge)
        inc_lay.addLayout(inc_hdr)
        self.incoming_list_layout = QVBoxLayout()
        self.incoming_list_layout.setSpacing(8)
        inc_lay.addLayout(self.incoming_list_layout)
        inc_lay.addStretch()

        sent_card = make_card()
        sent_lay = QVBoxLayout(sent_card)
        sent_lay.setContentsMargins(22, 20, 22, 20)
        sent_lay.setSpacing(12)
        sent_hdr = QHBoxLayout()
        sent_hdr.addWidget(make_label("Sent", TEXT_PRIMARY, weight=700, size=15))
        sent_hdr.addStretch()
        self.outgoing_badge = make_badge("0")
        sent_hdr.addWidget(self.outgoing_badge)
        sent_lay.addLayout(sent_hdr)
        self.outgoing_list_layout = QVBoxLayout()
        self.outgoing_list_layout.setSpacing(8)
        sent_lay.addLayout(self.outgoing_list_layout)
        sent_lay.addStretch()

        left_col.addWidget(inc_card)
        left_col.addWidget(sent_card)

        fr_card = make_card()
        fr_lay = QVBoxLayout(fr_card)
        fr_lay.setContentsMargins(22, 20, 22, 20)
        fr_lay.setSpacing(12)
        fr_hdr = QHBoxLayout()
        fr_hdr.addWidget(make_label("Contacts", TEXT_PRIMARY, weight=700, size=15))
        fr_hdr.addStretch()
        self.friends_count_badge = make_badge("0")
        fr_hdr.addWidget(self.friends_count_badge)
        fr_lay.addLayout(fr_hdr)

        self.friends_filter_input = QLineEdit()
        self.friends_filter_input.setPlaceholderText("Search")
        self.friends_filter_input.textChanged.connect(self.refresh_friends_ui)
        fr_lay.addWidget(self.friends_filter_input)

        self.friends_list_layout = QVBoxLayout()
        self.friends_list_layout.setSpacing(8)
        fr_lay.addLayout(self.friends_list_layout)
        fr_lay.addStretch()

        lower_row.addLayout(left_col, 42)
        lower_row.addWidget(fr_card, 58)
        layout.addLayout(lower_row)
        layout.addStretch()
        return page

    # --- View 3: Polished Profile Customization ---

    def _build_profile_view(self):
        page = QWidget()
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        content = QWidget()
        content.setStyleSheet(f"background-color: {BG_BASE};")
        scroll.setWidget(content)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(36, 30, 36, 34)
        layout.setSpacing(20)

        hdr_col = QVBoxLayout()
        hdr_col.setSpacing(4)
        hdr_col.addWidget(make_label("Profile", TEXT_PRIMARY, weight=800, size=26))
        layout.addLayout(hdr_col)

        main_row = QHBoxLayout()
        main_row.setSpacing(24)
        main_row.setAlignment(Qt.AlignmentFlag.AlignTop)

        edit_card = make_card()
        e_lay = QVBoxLayout(edit_card)
        e_lay.setContentsMargins(24, 24, 24, 24)
        e_lay.setSpacing(16)

        e_lay.addWidget(make_label("IDENTITY", ACCENT_HOVER, weight=700, size=10, spacing=0.9))

        pic_box = QFrame()
        pic_box.setObjectName("subCard")
        pic_lay = QHBoxLayout(pic_box)
        pic_lay.setContentsMargins(14, 12, 14, 12)
        pic_lay.setSpacing(14)

        self.edit_avatar_preview = make_avatar(
            self.display_name, 56, custom_color=self.avatar_color, avatar_b64=self.avatar_b64
        )
        pic_lay.addWidget(self.edit_avatar_preview)

        pic_info = QVBoxLayout()
        pic_info.setSpacing(4)
        pic_info.addWidget(make_label("Profile Picture", TEXT_PRIMARY, weight=600, size=14))

        pic_btns = QHBoxLayout()
        pic_btns.setSpacing(8)
        pic_btns.setContentsMargins(0, 4, 0, 0)

        upload_btn = QPushButton("  Upload Photo")
        upload_btn.setIcon(make_vector_icon("photo", TEXT_PRIMARY, 14))
        upload_btn.setObjectName("secondaryBtn")
        upload_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        upload_btn.clicked.connect(self.choose_profile_photo)

        self.remove_photo_btn = QPushButton("Remove")
        self.remove_photo_btn.setObjectName("dangerBtn")
        self.remove_photo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_photo_btn.setVisible(bool(self.avatar_b64))
        self.remove_photo_btn.clicked.connect(self.remove_profile_photo)

        pic_btns.addWidget(upload_btn)
        pic_btns.addWidget(self.remove_photo_btn)
        pic_btns.addStretch()
        pic_info.addLayout(pic_btns)
        pic_lay.addLayout(pic_info, 1)
        e_lay.addWidget(pic_box)

        name_grid = QHBoxLayout()
        name_grid.setSpacing(14)

        dn_col = QVBoxLayout()
        dn_col.setSpacing(6)
        dn_col.addWidget(make_label("DISPLAY NAME", TEXT_MUTED, weight=700, size=10, spacing=0.8))
        self.display_name_input = QLineEdit()
        self.display_name_input.setPlaceholderText("e.g. Denis")
        self.display_name_input.setText(self.display_name)
        self.display_name_input.setMaxLength(32)
        self.display_name_input.textChanged.connect(self._sync_profile_preview)
        dn_col.addWidget(self.display_name_input)

        col_col = QVBoxLayout()
        col_col.setSpacing(6)
        col_col.addWidget(make_label("COLOR", TEXT_MUTED, weight=700, size=10, spacing=0.8))
        swatches_row = QHBoxLayout()
        swatches_row.setSpacing(8)
        swatches_row.setContentsMargins(0, 4, 0, 4)
        self._color_buttons = []
        for hex_color in AVATAR_COLORS:
            btn = QPushButton()
            btn.setFixedSize(28, 28)
            btn.setCheckable(True)
            btn.setChecked(hex_color == self.avatar_color)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("hex_color", hex_color)
            btn.clicked.connect(lambda _=False, c=hex_color: self._select_avatar_color(c))
            self._color_buttons.append(btn)
            swatches_row.addWidget(btn)
        swatches_row.addStretch()
        col_col.addLayout(swatches_row)

        name_grid.addLayout(dn_col, 1)
        name_grid.addLayout(col_col, 1)
        e_lay.addLayout(name_grid)
        self._refresh_color_swatches()

        sep1 = QFrame()
        sep1.setFixedHeight(1)
        sep1.setStyleSheet(f"background-color: {BORDER_SUBTLE}; border: none;")
        e_lay.addWidget(sep1)

        e_lay.addWidget(make_label("STATUS", ACCENT_HOVER, weight=700, size=10, spacing=0.9))

        self.status_note_input = QLineEdit()
        self.status_note_input.setPlaceholderText("Status")
        self.status_note_input.setText(self.status_note)
        self.status_note_input.setMaxLength(80)
        self.status_note_input.textChanged.connect(self._sync_profile_preview)
        e_lay.addWidget(self.status_note_input)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(6)
        for preset in QUICK_STATUSES:
            chip = QPushButton(preset)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setStyleSheet(
                f"QPushButton {{ background-color: {BG_BASE}; color: {TEXT_SECONDARY};"
                f" border: 1px solid {BORDER_SUBTLE}; border-radius: 6px;"
                f" padding: 4px 10px; font-size: 11px; font-weight: 600; }}"
                f"QPushButton:hover {{ background-color: {BG_ELEVATED}; color: {TEXT_PRIMARY}; border: 1px solid {BORDER_STRONG}; }}"
            )
            chip.clicked.connect(lambda _=False, s=preset: self._apply_quick_status(s))
            chips_row.addWidget(chip)
        chips_row.addStretch()
        e_lay.addLayout(chips_row)

        e_lay.addWidget(make_label("BIO", TEXT_MUTED, weight=700, size=10, spacing=0.8))
        self.bio_input = QLineEdit()
        self.bio_input.setPlaceholderText("Short bio")
        self.bio_input.setText(self.bio_text)
        self.bio_input.setMaxLength(160)
        self.bio_input.textChanged.connect(self._sync_profile_preview)
        e_lay.addWidget(self.bio_input)

        sep2 = QFrame()
        sep2.setFixedHeight(1)
        sep2.setStyleSheet(f"background-color: {BORDER_SUBTLE}; border: none;")
        e_lay.addWidget(sep2)

        e_lay.addWidget(make_label("BANNER & THEME", ACCENT_HOVER, weight=700, size=10, spacing=0.9))

        e_lay.addWidget(make_label("Banner", TEXT_SECONDARY, weight=600, size=12))
        ban_btns = QHBoxLayout()
        ban_btns.setSpacing(8)

        ban_img_btn = QPushButton("Upload Image")
        ban_img_btn.setObjectName("secondaryBtn")
        ban_img_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ban_img_btn.clicked.connect(lambda: self.choose_profile_banner(gif_only=False))

        ban_gif_btn = QPushButton("Upload GIF")
        ban_gif_btn.setObjectName("secondaryBtn")
        ban_gif_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ban_gif_btn.clicked.connect(lambda: self.choose_profile_banner(gif_only=True))

        ban_clr_btn = QPushButton("Reset Banner")
        ban_clr_btn.setObjectName("ghostBtn")
        ban_clr_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ban_clr_btn.clicked.connect(self.reset_profile_banner)

        ban_btns.addWidget(ban_img_btn)
        ban_btns.addWidget(ban_gif_btn)
        ban_btns.addWidget(ban_clr_btn)
        ban_btns.addStretch()
        e_lay.addLayout(ban_btns)

        self.banner_info_lbl = make_label(f"Banner mode: {self.banner_kind}", TEXT_MUTED, size=11)
        self.banner_info_lbl.hide()

        e_lay.addWidget(make_label("Gradient", TEXT_SECONDARY, weight=600, size=12))
        grad_row = QHBoxLayout()
        grad_row.setSpacing(8)
        self._grad_mode_btns = {}
        mode_labels = {"none": "Off", "static": "Static", "animated": "Animated"}
        for gm in GRADIENT_MODES:
            gb = QPushButton(mode_labels.get(gm, gm.capitalize()))
            gb.setCheckable(True)
            gb.setCursor(Qt.CursorShape.PointingHandCursor)
            gb.clicked.connect(lambda _=False, m=gm: self._set_gradient_mode(m))
            self._grad_mode_btns[gm] = gb
            grad_row.addWidget(gb)
        grad_row.addStretch()
        e_lay.addLayout(grad_row)

        e_lay.addWidget(make_label("Effect", TEXT_SECONDARY, weight=600, size=12))
        eff_row = QHBoxLayout()
        eff_row.setSpacing(8)
        self._grad_effect_btns = {}
        for ge in GRADIENT_EFFECTS:
            eb = QPushButton(ge.capitalize())
            eb.setCheckable(True)
            eb.setCursor(Qt.CursorShape.PointingHandCursor)
            eb.clicked.connect(lambda _=False, ef=ge: self._set_gradient_effect(ef))
            self._grad_effect_btns[ge] = eb
            eff_row.addWidget(eb)
        eff_row.addStretch()
        e_lay.addLayout(eff_row)

        e_lay.addWidget(make_label("Colors", TEXT_SECONDARY, weight=600, size=12))
        palettes = [
            ("Indigo Sky", ["#5e6ad2", "#0ea5e9", "#a855f7"]),
            ("Sunset Ember", ["#f97316", "#ec4899", "#eab308"]),
            ("Emerald Cyan", ["#10b981", "#06b6d4", "#3b82f6"]),
            ("Rose Violet", ["#e11d48", "#9333ea", "#f43f5e"]),
        ]
        pal_row = QHBoxLayout()
        pal_row.setSpacing(6)
        for p_name, p_cols in palettes:
            pb = QPushButton(p_name)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setStyleSheet(
                f"QPushButton {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {p_cols[0]}, stop:0.5 {p_cols[2]}, stop:1 {p_cols[1]});"
                f" color: #ffffff; border: 1px solid {BORDER_STRONG}; border-radius: 6px;"
                f" padding: 5px 9px; font-size: 11px; font-weight: 700; }}"
                f"QPushButton:hover {{ border: 1px solid #ffffff; }}"
            )
            pb.clicked.connect(lambda _=False, cols=list(p_cols): self._apply_gradient_palette(cols))
            pal_row.addWidget(pb)
        pal_row.addStretch()
        e_lay.addLayout(pal_row)

        gcol_row = QHBoxLayout()
        gcol_row.setSpacing(8)
        self._grad_color_btns = []
        for idx in range(3):
            col_hex = self.gradient_cfg["colors"][idx] if idx < len(self.gradient_cfg["colors"]) else "#5e6ad2"
            cb = QPushButton(f"Stop {idx + 1}")
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            cb.setStyleSheet(
                f"background-color: {col_hex}; color: #ffffff; border: 1px solid {BORDER_STRONG};"
                f" border-radius: 6px; padding: 5px 12px; font-size: 11px; font-weight: 600;"
            )
            cb.clicked.connect(lambda _=False, i=idx: self._pick_gradient_color(i))
            self._grad_color_btns.append(cb)
            gcol_row.addWidget(cb)
        gcol_row.addStretch()
        e_lay.addLayout(gcol_row)
        self._refresh_gradient_controls_ui()

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        save_btn = QPushButton("Save")
        save_btn.setObjectName("primaryBtn")
        save_btn.setMinimumHeight(40)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self.save_profile_customizations)

        reset_btn = QPushButton("Reset")
        reset_btn.setObjectName("ghostBtn")
        reset_btn.setMinimumHeight(40)
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.clicked.connect(self.reset_profile_customizations)

        btn_row.addWidget(save_btn, 2)
        btn_row.addWidget(reset_btn, 1)
        e_lay.addLayout(btn_row)

        self.profile_save_status = make_label("", SUCCESS, size=12)
        e_lay.addWidget(self.profile_save_status)

        preview_col = QVBoxLayout()
        preview_col.setSpacing(10)
        preview_col.setAlignment(Qt.AlignmentFlag.AlignTop)

        preview_card = make_card()
        preview_card.setFixedWidth(360)
        p_lay = QVBoxLayout(preview_card)
        p_lay.setContentsMargins(20, 20, 20, 20)
        p_lay.setSpacing(12)

        hdr_prev = QHBoxLayout()
        hdr_prev.addWidget(make_label("PREVIEW", ACCENT_HOVER, weight=700, size=10, spacing=0.9))
        hdr_prev.addStretch()
        p_lay.addLayout(hdr_prev)

        prev_banner_h = 104
        prev_ring_size = 70
        prev_av_top_y = prev_banner_h - (prev_ring_size // 2)
        self.preview_unified_card = UnifiedProfileCardFrame(
            banner_height=prev_banner_h,
            banner_color=self.banner_color,
            banner_kind=self.banner_kind,
            banner_b64=self.banner_b64,
            accent_color=self.avatar_color,
            gradient_cfg=self.gradient_cfg,
            radius=16,
            parent=preview_card,
        )
        dcb_lay = QVBoxLayout(self.preview_unified_card)
        dcb_lay.setContentsMargins(16, prev_av_top_y + prev_ring_size + 10, 16, 16)
        dcb_lay.setSpacing(10)

        top_badge_row = QHBoxLayout()
        top_badge_row.setContentsMargins(0, 0, 0, 0)
        top_badge_row.addStretch()
        top_badge_row.addWidget(
            make_badge("ONLINE", "rgba(46, 160, 67, 0.18)", SUCCESS, "rgba(46, 160, 67, 0.45)")
        )
        dcb_lay.addLayout(top_badge_row)

        self.preview_avatar_wrap = QFrame(self.preview_unified_card)
        self.preview_avatar_wrap.setFixedSize(prev_ring_size, prev_ring_size)
        self.preview_avatar_wrap.move(18, prev_av_top_y)
        self.preview_avatar_wrap.setStyleSheet(
            f"background-color: {BG_SURFACE}; border: none; border-radius: {prev_ring_size // 2}px;"
        )
        paw_lay = QHBoxLayout(self.preview_avatar_wrap)
        paw_lay.setContentsMargins(3, 3, 3, 3)
        paw_lay.setSpacing(0)
        self.preview_avatar = make_avatar(
            self.display_name, 64, custom_color=self.avatar_color, avatar_b64=self.avatar_b64
        )
        paw_lay.addWidget(self.preview_avatar, 0, Qt.AlignmentFlag.AlignCenter)
        self.preview_avatar_wrap.raise_()

        inner_box = QFrame()
        inner_box.setStyleSheet(
            f"QFrame {{ background-color: rgba(11, 13, 17, 0.84); border: 1px solid {BORDER_STRONG}; border-radius: 12px; }}"
        )
        ib_lay = QVBoxLayout(inner_box)
        ib_lay.setContentsMargins(14, 12, 14, 14)
        ib_lay.setSpacing(8)

        id_col = QVBoxLayout()
        id_col.setSpacing(2)
        self.preview_display_lbl = make_label(self.display_name, self.avatar_color or TEXT_PRIMARY, weight=700, size=18)
        self.preview_handle_lbl = make_label(f"@{self.username}", TEXT_MUTED, weight=500, size=12)
        id_col.addWidget(self.preview_display_lbl)
        id_col.addWidget(self.preview_handle_lbl)
        ib_lay.addLayout(id_col)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background-color: {BORDER_SUBTLE}; border: none;")
        ib_lay.addWidget(divider)

        ib_lay.addWidget(make_label("STATUS NOTE", TEXT_MUTED, weight=700, size=9, spacing=0.9))
        self.preview_status_lbl = make_label(
            self.status_note or "No status set",
            TEXT_PRIMARY if self.status_note else TEXT_MUTED,
            size=12,
        )
        self.preview_status_lbl.setWordWrap(True)
        ib_lay.addWidget(self.preview_status_lbl)

        ib_lay.addSpacing(2)
        ib_lay.addWidget(make_label("ABOUT ME", TEXT_MUTED, weight=700, size=9, spacing=0.9))
        self.preview_bio_lbl = make_label(
            self.bio_text or "No bio",
            TEXT_SECONDARY if self.bio_text else TEXT_MUTED,
            size=12,
        )
        self.preview_bio_lbl.setWordWrap(True)
        ib_lay.addWidget(self.preview_bio_lbl)

        dcb_lay.addWidget(inner_box)
        p_lay.addWidget(self.preview_unified_card)
        preview_col.addWidget(preview_card)

        main_row.addWidget(edit_card, 1)
        main_row.addLayout(preview_col)
        layout.addLayout(main_row)
        layout.addStretch()
        return page

    def _replace_avatar_widget(self, old_widget, size):
        parent_lay = old_widget.parentWidget().layout()
        idx = parent_lay.indexOf(old_widget)
        parent_lay.removeWidget(old_widget)
        old_widget.deleteLater()
        typed_name = (
            self.display_name_input.text().strip() or self.username
            if hasattr(self, "display_name_input")
            else self.display_name
        )
        new_av = make_avatar(typed_name, size, custom_color=self.avatar_color, avatar_b64=self.avatar_b64)
        parent_lay.insertWidget(idx, new_av)
        return new_av

    def choose_profile_photo(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Profile Photo",
            str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not file_path:
            return
        encoded = image_file_to_b64(file_path, max_px=256)
        if not encoded:
            QMessageBox.warning(self, "Invalid Image", "Could not load the selected image file.")
            return
        self.avatar_b64 = encoded
        self.remove_photo_btn.setVisible(True)
        self._sync_profile_preview()

    def remove_profile_photo(self):
        self.avatar_b64 = None
        self.remove_photo_btn.setVisible(False)
        self._sync_profile_preview()

    def _apply_quick_status(self, text):
        self.status_note_input.setText(text)
        self._sync_profile_preview()

    def _refresh_color_swatches(self):
        for btn in self._color_buttons:
            c = btn.property("hex_color")
            selected = c == self.avatar_color
            border = "2px solid #ffffff" if selected else "2px solid transparent"
            btn.setChecked(selected)
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {c}; border: {border}; border-radius: 14px; }}"
            )

    def _select_avatar_color(self, hex_color):
        self.avatar_color = hex_color
        self._refresh_color_swatches()
        self._sync_profile_preview()

    def _sync_profile_preview(self):
        typed_name = self.display_name_input.text().strip() or self.username
        typed_status = self.status_note_input.text().strip()
        typed_bio = self.bio_input.text().strip() if hasattr(self, "bio_input") else self.bio_text

        self.edit_avatar_preview = self._replace_avatar_widget(self.edit_avatar_preview, 56)
        self.preview_avatar = self._replace_avatar_widget(self.preview_avatar, 64)

        self._sync_banner_and_gradient_preview()
        self.preview_display_lbl.setText(typed_name)
        self.preview_display_lbl.setStyleSheet(
            f"color: {self.avatar_color or TEXT_PRIMARY}; background: transparent; border: none;"
            f" padding: 0px; margin: 0px; font-weight: 700; font-size: 18px;"
        )
        self.preview_status_lbl.setText(typed_status if typed_status else "No status set")
        self.preview_status_lbl.setStyleSheet(
            f"color: {TEXT_PRIMARY if typed_status else TEXT_MUTED};"
            f" background: transparent; border: none; padding: 0px; margin: 0px; font-size: 12px;"
        )
        if hasattr(self, "preview_bio_lbl"):
            self.preview_bio_lbl.setText(typed_bio if typed_bio else "No bio")
            self.preview_bio_lbl.setStyleSheet(
                f"color: {TEXT_SECONDARY if typed_bio else TEXT_MUTED};"
                f" background: transparent; border: none; padding: 0px; margin: 0px; font-size: 12px;"
            )

    def _refresh_user_in_room_history(
        self, target_username, new_display_name, new_avatar_b64, only_mine=False, new_avatar_color=None
    ):
        target_cf = target_username.casefold()
        for room in self.rooms:
            if not isinstance(room, dict) or not room.get("code"):
                continue
            h_file = self.room_history_file(room["code"])
            history = load_json(h_file, [])
            if not isinstance(history, list):
                continue
            changed = False
            for entry in history:
                if not isinstance(entry, dict):
                    continue
                entry_user = str(entry.get("username") or entry.get("name") or "")
                entry_mine = bool(entry.get("is_mine", False))
                if (only_mine and entry_mine) or (entry_user and entry_user.casefold() == target_cf):
                    entry["avatar_b64"] = (
                        new_avatar_b64 if (isinstance(new_avatar_b64, str) and new_avatar_b64.strip()) else None
                    )
                    if isinstance(new_avatar_color, str) and new_avatar_color.strip():
                        entry["avatar_color"] = new_avatar_color.strip()
                    if new_display_name:
                        entry["display_name"] = new_display_name
                        if entry_mine or entry_user.casefold() == self.username.casefold():
                            entry["name"] = new_display_name
                    changed = True
            if changed:
                try:
                    save_json(h_file, history)
                except OSError:
                    pass

    def _refresh_visible_messages_for_user(self, target_username, new_display_name, custom_color=None, new_avatar_b64=None, only_mine=False):
        target_cf = target_username.casefold()
        for i in range(self.messages_layout.count()):
            item = self.messages_layout.itemAt(i)
            w = item.widget() if item else None
            if isinstance(w, MessageRow):
                if (only_mine and w.is_mine) or (w.username and w.username.casefold() == target_cf):
                    w.update_profile(
                        display_name=new_display_name or w.username,
                        custom_color=custom_color,
                        avatar_b64=new_avatar_b64,
                    )

    def save_profile_customizations(self):
        chosen_name = self.display_name_input.text().strip() or self.username
        chosen_status = self.status_note_input.text().strip()
        chosen_bio = self.bio_input.text().strip() if hasattr(self, "bio_input") else self.bio_text

        self.display_name = chosen_name
        self.status_note = chosen_status
        self.bio_text = chosen_bio
        self.profile["bio"] = self.bio_text
        self.profile["banner_color"] = self.banner_color
        self.profile["banner_kind"] = self.banner_kind
        self.profile["banner_b64"] = self.banner_b64
        self.profile["gradient"] = self.gradient_cfg
        self.profile["peer_profiles"] = self.peer_profiles
        self.save_profile()
        try:
            self.ws.send(json.dumps({
                "type": "profile_update",
                "display_name": self.display_name,
                "status_note": self.status_note,
                "bio": self.bio_text,
                "avatar_color": self.avatar_color,
                "avatar_b64": self.avatar_b64,
                "banner_color": self.banner_color,
                "banner_kind": self.banner_kind,
                "banner_b64": self.banner_b64,
                "gradient_mode": self.gradient_cfg.get("mode", "none"),
                "gradient_effect": self.gradient_cfg.get("effect", "smooth"),
                "gradient_colors": self.gradient_cfg.get("colors", DEFAULT_GRADIENT_COLORS),
            }))
        except Exception:
            pass

        self.sidebar_display_lbl.setText(self.display_name)
        self.sidebar_avatar = self._replace_avatar_widget(self.sidebar_avatar, 38)

        self._refresh_visible_messages_for_user(
            target_username=self.username,
            new_display_name=self.display_name,
            custom_color=self.avatar_color,
            new_avatar_b64=self.avatar_b64,
            only_mine=True,
        )
        self._refresh_user_in_room_history(
            target_username=self.username,
            new_display_name=self.display_name,
            new_avatar_b64=self.avatar_b64,
            only_mine=True,
        )

        self.profile_save_status.setStyleSheet(f"color: {SUCCESS}; font-size: 12px;")
        self.profile_save_status.setText("Saved")
        QTimer.singleShot(2500, lambda: self.profile_save_status.setText(""))

    def reset_profile_customizations(self):
        self.display_name = self.username
        self.status_note = "Available"
        self.bio_text = ""
        self.avatar_color = default_color_for(self.username)
        self.avatar_b64 = None
        self.banner_color = DEFAULT_BANNER_COLOR
        self.banner_kind = "color"
        self.banner_b64 = None
        self.gradient_cfg = normalize_gradient_cfg(None)

        self.display_name_input.setText(self.display_name)
        self.status_note_input.setText(self.status_note)
        if hasattr(self, "bio_input"):
            self.bio_input.setText(self.bio_text)
        self.remove_photo_btn.setVisible(False)
        self._refresh_color_swatches()
        self._refresh_gradient_controls_ui()
        self._sync_profile_preview()
        self.save_profile_customizations()

    # --- Navigation & Room Logic ---

    def _clear_nav_checks(self):
        self.nav_home_btn.setChecked(False)
        self.nav_friends_btn.setChecked(False)
        self.customize_icon_btn.setChecked(False)

    def show_home_view(self):
        self.active_room_code = None
        self.rooms_list.clearSelection()
        self._clear_nav_checks()
        self.nav_home_btn.setChecked(True)
        self._refresh_home_overview()
        self._switch_stack(0)

    def show_friends_view(self):
        self.active_room_code = None
        self.rooms_list.clearSelection()
        self._clear_nav_checks()
        self.nav_friends_btn.setChecked(True)
        self.refresh_friends_ui()
        self._switch_stack(2)

    def show_profile_view(self):
        self.active_room_code = None
        self.rooms_list.clearSelection()
        self._clear_nav_checks()
        self.customize_icon_btn.setChecked(True)
        self.display_name_input.setText(self.display_name)
        self.status_note_input.setText(self.status_note)
        if hasattr(self, "bio_input"):
            self.bio_input.setText(self.bio_text)
        self.remove_photo_btn.setVisible(bool(self.avatar_b64))
        self._refresh_color_swatches()
        self._refresh_gradient_controls_ui()
        self._sync_profile_preview()
        self._switch_stack(3)

    def refresh_rooms_sidebar(self):
        self.rooms_list.clear()
        for room in self.rooms:
            item = QListWidgetItem(self._room_icon(room["code"], 26), f"  {room['name']}")
            item.setToolTip(room["code"])
            item.setData(Qt.ItemDataRole.UserRole, room["code"])
            self.rooms_list.addItem(item)
            if self.active_room_code and room["code"] == self.active_room_code:
                self.rooms_list.setCurrentItem(item)
        if hasattr(self, "home_jump_row") and self.stack.currentIndex() == 0:
            self._refresh_home_overview()

    def on_room_item_clicked(self, item):
        code = item.data(Qt.ItemDataRole.UserRole)
        self.open_room(code)

    def create_new_room(self):
        name = self.new_room_name_input.text().strip() or "New Room"
        code = generate_chat_code()
        while any(r["code"] == code for r in self.rooms):
            code = generate_chat_code()
        self.rooms.append({"code": code, "name": name})
        self.save_profile()
        self.new_room_name_input.clear()
        self.refresh_rooms_sidebar()
        self.open_room(code)
        self.copy_current_room_code()

    def join_room_by_code(self):
        raw_code = self.join_code_input.text().strip().upper()
        if not raw_code:
            QMessageBox.warning(self, "Code Required", "Please enter a permanent room code.")
            return
        if not re.match(r"^[A-Z0-9\-]{4,20}$", raw_code):
            QMessageBox.warning(
                self, "Invalid Format", "Room codes must be 4–20 uppercase letters, numbers, or hyphens."
            )
            return
        existing = next((r for r in self.rooms if r["code"] == raw_code), None)
        if existing:
            self.join_code_input.clear()
            self.join_alias_input.clear()
            self.open_room(raw_code)
            return

        alias = self.join_alias_input.text().strip() or f"Room {raw_code}"
        self.rooms.append({"code": raw_code, "name": alias})
        self.save_profile()
        self.join_code_input.clear()
        self.join_alias_input.clear()
        self.refresh_rooms_sidebar()
        self.open_room(raw_code)

    def _sync_rooms_with_server(self):
        """Anunta serverul in ce camere sunt (primesc mesaje) si reia lista de membri."""
        try:
            self.ws.send(json.dumps({
                "type": "sync_rooms",
                "rooms": [r["code"] for r in self.rooms if isinstance(r, dict) and r.get("code")],
            }))
        except Exception:
            pass
        for _r in self.rooms:
            if isinstance(_r, dict) and _r.get("code"):
                self._fetch_room_avatar(_r["code"])
        if self.active_room_code:
            self._fetch_room_members(self.active_room_code)

    def _periodic_members_refresh(self):
        if self.active_room_code and not self._closing:
            self._fetch_room_members(self.active_room_code)

    def _fetch_room_members(self, code):
        worker = RoomMembersWorker(code)
        worker.loaded.connect(self._on_room_members_loaded)
        worker.failed.connect(self._on_room_members_failed)
        self._workers.add(worker)
        worker.finished.connect(lambda w=worker: self._workers.discard(w))
        worker.start()

    def _on_room_members_loaded(self, code, names):
        key = str(code).upper()
        self.room_members_cache[key] = list(names)
        self.room_members_loaded.add(key)
        self._members_retry.pop(key, None)
        if hasattr(self, "members_btn"):
            self.members_btn.setToolTip("")
        if self.active_room_code and self.active_room_code.upper() == key:
            self.refresh_room_members_indicator(self.active_room_code)

    def _on_room_members_failed(self, code, err):
        key = str(code).upper()
        print(f"[members] nu pot incarca membrii {key}: {err}", file=sys.stderr)
        if hasattr(self, "members_btn"):
            self.members_btn.setToolTip(f"Lista de membri de pe server nu s-a putut incarca: {err}")
        tries = self._members_retry.get(key, 0)
        if tries < 5 and not self._closing:
            self._members_retry[key] = tries + 1
            QTimer.singleShot(3000, lambda c=code: self._fetch_room_members(c))

    def open_room(self, code):
        room = next((r for r in self.rooms if r["code"] == code), None)
        if not room:
            return
        self.active_room_code = code
        self._clear_nav_checks()
        self.chat_title_lbl.setText(room["name"])
        self.chat_code_pill.setText(room["code"])
        self.msg_input.setPlaceholderText(f"Message {room['name']}")

        for i in range(self.rooms_list.count()):
            it = self.rooms_list.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == code:
                self.rooms_list.setCurrentItem(it)
                break

        self._render_room_history_from_disk(code)
        self.refresh_room_members_indicator(code)
        self._switch_stack(1)
        self.msg_input.setFocus()
        try:
            self.ws.send(json.dumps({"type": "join_room", "room_code": code}))
        except Exception:
            pass
        self._fetch_room_members(code)
        self._update_room_icon(code)
        self._fetch_room_avatar(code)

        worker = RoomHistoryWorker(code, limit=300)
        worker.loaded.connect(self._on_remote_room_history)
        self._workers.add(worker)
        worker.finished.connect(lambda w=worker: self._workers.discard(w))
        worker.start()

    def _render_room_history_from_disk(self, code):
        while self.messages_layout.count() > 1:
            child = self.messages_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
            elif child.layout():
                while child.layout().count():
                    sub = child.layout().takeAt(0)
                    if sub.widget():
                        sub.widget().deleteLater()

        history = load_json(self.room_history_file(code), [])
        history_changed = False
        if isinstance(history, list):
            indexed = [
                (idx, e) for idx, e in enumerate(history) if isinstance(e, dict)
            ]
            indexed.sort(key=lambda pair: (_parse_msg_timestamp(pair[1], pair[0]), pair[0]))
            for _idx, entry in indexed:
                raw_user = str(entry.get("username") or entry.get("name") or "?")
                disp = str(entry.get("display_name") or raw_user)
                is_mine = bool(entry.get("is_mine", False))
                is_self_msg = is_mine or (raw_user.casefold() == self.username.casefold())
                msg_id = str(entry.get("id") or "")
                if not msg_id:
                    msg_id = secrets.token_hex(7)
                    entry["id"] = msg_id
                    history_changed = True
                if is_self_msg:
                    disp = self.display_name
                    peer_b64 = self.avatar_b64
                    row_color = self.avatar_color
                else:
                    disp, row_color, peer_b64 = self._get_peer_appearance(
                        raw_user,
                        fallback_disp=disp,
                        fallback_color=entry.get("avatar_color"),
                        fallback_b64=entry.get("avatar_b64"),
                    )
                self.render_message(
                    display_name=disp,
                    username=raw_user,
                    text=str(entry.get("text", "")),
                    time_str=str(entry.get("time", "")),
                    is_mine=is_self_msg,
                    custom_color=row_color,
                    avatar_b64=peer_b64,
                    attachment=entry.get("attachment") if isinstance(entry.get("attachment"), dict) else None,
                    save=False,
                    message_id=msg_id,
                    deleted=bool(entry.get("deleted", False)),
                )
        if history_changed:
            try:
                save_json(self.room_history_file(code), history)
            except OSError:
                pass

    def _on_remote_room_history(self, room_code, remote_msgs):
        if not isinstance(remote_msgs, list):
            return
        h_file = self.room_history_file(room_code)
        local_history = load_json(h_file, [])
        if not isinstance(local_history, list):
            local_history = []

        prev_ids = {
            str(e.get("id") or "").strip()
            for e in local_history
            if isinstance(e, dict) and str(e.get("id") or "").strip()
        }

        by_id = {}
        order_counter = 0
        order_rank = {}
        for entry in local_history:
            if isinstance(entry, dict):
                mid = str(entry.get("id") or "").strip()
                if mid:
                    if not entry.get("created_at"):
                        entry["created_at"] = _parse_msg_timestamp(entry, order_counter)
                    by_id[mid] = entry
                    if mid not in order_rank:
                        order_rank[mid] = order_counter
                        order_counter += 1

        mutated_existing = False
        added_entries = []
        for m in remote_msgs:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "").strip()
            if not mid:
                continue
            sender = str(m.get("username") or m.get("name") or "?")
            is_self = sender.casefold() == self.username.casefold()
            disp, color, b64 = self._get_peer_appearance(
                sender,
                fallback_disp=str(m.get("display_name") or sender),
            )
            deleted = bool(m.get("deleted", False))
            att = None if deleted else (m.get("attachment") if isinstance(m.get("attachment"), dict) else None)
            ts_val = m.get("created_at")
            if not isinstance(ts_val, (int, float)) or ts_val <= 0:
                ts_val = _parse_msg_timestamp(m, order_counter)

            merged_entry = {
                "id": mid,
                "name": disp,
                "display_name": disp,
                "username": sender,
                "text": "" if deleted else str(m.get("text", "")),
                "time": str(m.get("time", "")),
                "created_at": float(ts_val),
                "is_mine": is_self,
                "deleted": deleted,
                "deleted_by": m.get("deleted_by"),
                "avatar_color": color,
                "avatar_b64": b64,
            }
            if att:
                merged_entry["attachment"] = att

            if mid not in by_id:
                by_id[mid] = merged_entry
                order_rank[mid] = order_counter
                order_counter += 1
                added_entries.append(merged_entry)
            else:
                prev_ts = by_id[mid].get("created_at")
                if (
                    by_id[mid].get("deleted") != deleted
                    or by_id[mid].get("text") != merged_entry["text"]
                    or prev_ts != merged_entry["created_at"]
                ):
                    by_id[mid].update(merged_entry)
                    mutated_existing = True

        sorted_items = sorted(
            by_id.items(),
            key=lambda kv: (_parse_msg_timestamp(kv[1], order_rank.get(kv[0], 0)), order_rank.get(kv[0], 0)),
        )
        merged_list = [item[1] for item in sorted_items][-MAX_HISTORY:]

        if mutated_existing or added_entries or merged_list != local_history:
            try:
                save_json(h_file, merged_list)
            except OSError:
                pass
            if self.active_room_code == room_code:
                if mutated_existing:
                    self._render_room_history_from_disk(room_code)
                elif added_entries:
                    for entry in added_entries:
                        mid = str(entry.get("id") or "")
                        if mid and mid not in prev_ids:
                            raw_user = str(entry.get("username") or "?")
                            disp, row_color, peer_b64 = self._get_peer_appearance(
                                raw_user,
                                fallback_disp=str(entry.get("display_name") or raw_user),
                                fallback_color=entry.get("avatar_color"),
                                fallback_b64=entry.get("avatar_b64"),
                            )
                            self.render_message(
                                display_name=disp,
                                username=raw_user,
                                text=str(entry.get("text", "")),
                                time_str=str(entry.get("time", "")),
                                is_mine=bool(entry.get("is_mine", False)),
                                custom_color=row_color,
                                avatar_b64=peer_b64,
                                attachment=entry.get("attachment") if isinstance(entry.get("attachment"), dict) else None,
                                save=False,
                                message_id=mid,
                                deleted=bool(entry.get("deleted", False)),
                            )
        if self.active_room_code == room_code:
            self.refresh_room_members_indicator(room_code)

    def _room_icon(self, code, size=24, color=TEXT_MUTED):
        pm = b64_to_circular_pixmap(self.room_avatars.get(str(code).upper()), size)
        if pm is not None:
            return QIcon(pm)
        return make_vector_icon("hash", color, max(12, size - 10))

    def _update_room_icon(self, code=None):
        code = code or self.active_room_code
        if not code or not hasattr(self, "chat_room_icon"):
            return
        self._update_room_icon_tooltip(code)
        pm = b64_to_circular_pixmap(self.room_avatars.get(str(code).upper()), 34)
        if pm is not None:
            self.chat_room_icon.setPixmap(pm)
            self.chat_room_icon.setStyleSheet(
                f"background: transparent; border: 1px solid {BORDER_STRONG}; border-radius: 17px;"
            )
        else:
            self.chat_room_icon.setPixmap(make_vector_icon("hash", ACCENT_HOVER, 17).pixmap(17, 17))
            self.chat_room_icon.setStyleSheet(
                f"background-color: {ACCENT_SUBTLE}; border: 1px solid rgba(94, 106, 210, 0.30); border-radius: 17px;"
            )

    def _update_room_icon_tooltip(self, code=None):
        code = code or self.active_room_code
        if not code or not hasattr(self, "chat_room_icon"):
            return
        if self.active_room_code and self.active_room_code.upper() != str(code).upper():
            return
        self.chat_room_icon.setToolTip(
            "Change room picture" if self._is_room_owner(code) else "Only the chat creator can change the picture"
        )
        self.chat_room_icon.setCursor(
            Qt.CursorShape.PointingHandCursor if self._is_room_owner(code) else Qt.CursorShape.ArrowCursor
        )

    def _on_room_icon_clicked(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton and self.active_room_code:
            self.choose_room_photo(self.active_room_code)

    def _is_room_owner(self, code):
        owner = self.room_owners.get(str(code).upper())
        return bool(owner) and owner.casefold() == self.username.casefold()

    def _warn_not_room_owner(self):
        QMessageBox.information(
            self, "Room Picture", "Only the creator of this chat can change its picture."
        )

    def choose_room_photo(self, code):
        if not self._is_room_owner(code):
            self._warn_not_room_owner()
            return
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Room Picture", str(Path.home()), "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if not file_path:
            return
        encoded = image_file_to_b64(file_path, max_px=160)
        if not encoded:
            QMessageBox.warning(self, "Invalid Image", "Could not load the selected image file.")
            return
        self._set_room_avatar(code, encoded, send=True)

    def remove_room_photo(self, code):
        if not self._is_room_owner(code):
            self._warn_not_room_owner()
            return
        self._set_room_avatar(code, None, send=True)

    def _set_room_avatar(self, code, b64, send=False):
        key = str(code).upper()
        if b64:
            if self.room_avatars.get(key) == b64 and not send:
                return
            self.room_avatars[key] = b64
        else:
            if key not in self.room_avatars and not send:
                return
            self.room_avatars.pop(key, None)
        self.save_profile()
        if send:
            try:
                self.ws.send(json.dumps({"type": "room_avatar_set", "room_code": key, "avatar_b64": b64 or ""}))
            except Exception:
                QMessageBox.warning(
                    self, "Room Picture", "Not connected to the server, so the picture could not be saved for everyone."
                )
        self.refresh_rooms_sidebar()
        if self.active_room_code and self.active_room_code.upper() == key:
            self._update_room_icon(key)
        if self.stack.currentIndex() == 0:
            self._refresh_home_overview()

    def _fetch_room_avatar(self, code):
        worker = RoomAvatarWorker(code)
        worker.loaded.connect(self._on_room_avatar_loaded)
        self._workers.add(worker)
        worker.finished.connect(lambda w=worker: self._workers.discard(w))
        worker.start()

    def _on_room_avatar_loaded(self, code, b64, owner=None):
        key = str(code).upper()
        if owner:
            self.room_owners[key] = owner
            self._update_room_icon_tooltip(key)
        if (b64 or None) == self.room_avatars.get(key):
            return
        self._set_room_avatar(key, b64 or None)

    def _on_code_pill_clicked(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.copy_current_room_code()

    def copy_current_room_code(self):
        if self.active_room_code:
            QApplication.clipboard().setText(self.active_room_code)
            code = self.active_room_code
            self.chat_code_pill.setText("Copied!")
            QTimer.singleShot(
                1400,
                lambda c=code: self.chat_code_pill.setText(c) if self.active_room_code == c else None,
            )

    def remove_current_room(self):
        if not self.active_room_code:
            return
        self.remove_room_by_code(self.active_room_code)

    def on_rooms_list_context_menu(self, pos):
        item = self.rooms_list.itemAt(pos)
        if not item:
            return
        code = item.data(Qt.ItemDataRole.UserRole)
        room = next((r for r in self.rooms if r["code"] == code), None)
        if not room:
            return

        menu = QMenu(self)
        open_act = QAction("Open Room", menu)
        copy_act = QAction(f"Copy Code ({code})", menu)
        rename_act = QAction("Rename Room", menu)
        pic_act = QAction("Change Room Picture", menu)
        unpic_act = QAction("Remove Room Picture", menu)
        is_owner = self._is_room_owner(code)
        pic_act.setEnabled(is_owner)
        unpic_act.setEnabled(is_owner and code.upper() in self.room_avatars)
        delete_act = QAction("Leave Room", menu)
        destroy_act = QAction("Delete Room for Everyone", menu)
        if code == "GLOBAL-0001":
            delete_act.setEnabled(False)
        destroy_act.setEnabled(is_owner and code != "GLOBAL-0001")

        open_act.triggered.connect(lambda: self.open_room(code))
        copy_act.triggered.connect(lambda: QApplication.clipboard().setText(code))
        rename_act.triggered.connect(lambda: self.rename_room_by_code(code))
        pic_act.triggered.connect(lambda: self.choose_room_photo(code))
        unpic_act.triggered.connect(lambda: self.remove_room_photo(code))
        delete_act.triggered.connect(lambda: self.remove_room_by_code(code))
        destroy_act.triggered.connect(lambda: self.delete_room_for_everyone(code))

        menu.addAction(open_act)
        menu.addAction(copy_act)
        menu.addAction(rename_act)
        menu.addAction(pic_act)
        menu.addAction(unpic_act)
        menu.addSeparator()
        menu.addAction(delete_act)
        menu.addAction(destroy_act)
        menu.exec(self.rooms_list.viewport().mapToGlobal(pos))

    def rename_room_by_code(self, code):
        room = next((r for r in self.rooms if r["code"] == code), None)
        if not room:
            return
        new_name, ok = QInputDialog.getText(self, "Rename Room", "New room name:", text=room["name"])
        if ok and new_name.strip():
            room["name"] = new_name.strip()
            self.save_profile()
            self.refresh_rooms_sidebar()
            if self.active_room_code == code:
                self.chat_title_lbl.setText(room["name"])
                self.msg_input.setPlaceholderText(f"Message {room['name']}")

    def remove_room_by_code(self, code):
        """Iesire din chat (ceilalti raman). Daca esti creator, proprietatea trece la alt membru."""
        if code == "GLOBAL-0001":
            QMessageBox.information(self, "Default Room", "The General Lobby room cannot be removed.")
            return
        room = next((r for r in self.rooms if r["code"] == code), None)
        room_name = room["name"] if room else code
        msg = f"Leave '{room_name}'? You can rejoin later with the room code."
        if self._is_room_owner(code):
            msg += (
                "\n\nYou are the creator: ownership will pass to the longest-standing member. "
                "If nobody else is in the room, it will be deleted."
            )
        if QMessageBox.question(
            self, "Leave Room", msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.ws.send(json.dumps({"type": "leave_room", "room_code": code}))
        except Exception:
            pass
        self._remove_room_local(code)

    def delete_room_for_everyone(self, code):
        """Sterge definitiv camera pentru toti membrii (doar creatorul)."""
        if code == "GLOBAL-0001":
            return
        if not self._is_room_owner(code):
            self._warn_not_room_owner()
            return
        room = next((r for r in self.rooms if r["code"] == code), None)
        room_name = room["name"] if room else code
        if QMessageBox.warning(
            self, "Delete Room",
            f"Permanently delete '{room_name}' for EVERYONE?\n\n"
            "All messages will be erased and every member will be removed. This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.ws.send(json.dumps({"type": "delete_room", "room_code": code}))
        except Exception:
            QMessageBox.warning(self, "Delete Room", "Not connected to the server. Please try again.")

    def _remove_room_local(self, code, delete_history=False):
        key = str(code).upper()
        self.rooms = [r for r in self.rooms if str(r["code"]).upper() != key]
        self.room_avatars.pop(key, None)
        self.room_owners.pop(key, None)
        self.room_members_cache.pop(key, None)
        if delete_history:
            try:
                self.room_history_file(code).unlink(missing_ok=True)
            except Exception:
                pass
        self.save_profile()
        self.refresh_rooms_sidebar()
        if self.active_room_code and self.active_room_code.upper() == key:
            self.show_home_view()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w = self.width()
        if hasattr(self, "sidebar"):
            if w < 520:
                self.sidebar.setFixedWidth(68)
                self.nav_home_btn.setText("")
                self.nav_friends_btn.setText("")
            elif w < 720:
                self.sidebar.setFixedWidth(190)
                self.nav_home_btn.setText("  Home")
                self.nav_friends_btn.setText("  Friends")
            else:
                self.sidebar.setFixedWidth(260)
                self.nav_home_btn.setText("  Home")
                self.nav_friends_btn.setText("  Friends")

    # --- Chat Messaging & Media ---

    def _set_pending_attachment(self, att):
        self.pending_attachment = att
        if att:
            self.attachment_badge.setText("PHOTO")
            self.attachment_name_lbl.setText(str(att.get("name") or "Photo"))
            self.attachment_bar.setVisible(True)
        else:
            self.attachment_bar.setVisible(False)

    def _clear_pending_attachment(self):
        self._set_pending_attachment(None)

    def choose_chat_photo(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Upload Photo from Computer",
            str(Path.home()),
            "Photos (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not file_path:
            return
        att, err = prepare_media_attachment(file_path)
        if err or not att:
            QMessageBox.warning(self, "Attachment Error", err or "Could not attach photo.")
            return
        att["kind"] = "image"
        self._set_pending_attachment(att)
        self.msg_input.setFocus()

    def _dispatch_chat_payload(self, text="", attachment=None):
        if not self.active_room_code:
            return
        clean_text = (text or "").strip()
        if not clean_text and not attachment:
            return
        now = datetime.now().strftime("%H:%M")
        wire_text = (
            clean_text
            if self.active_room_code == "GLOBAL-0001"
            else f"[ROOM:{self.active_room_code}] {clean_text}"
        )
        client_msg_id = secrets.token_hex(7)
        payload = {
            "id": client_msg_id,
            "message_id": client_msg_id,
            "text": wire_text,
            "time": now,
            "display_name": self.display_name,
            "avatar_color": self.avatar_color,
            "avatar_b64": self.avatar_b64,
        }
        if isinstance(attachment, dict) and attachment.get("data_b64"):
            payload["attachment"] = {
                "kind": attachment.get("kind", "image"),
                "name": attachment.get("name", ""),
                "data_b64": attachment.get("data_b64"),
            }

        try:
            self.ws.send(json.dumps(payload))
        except (ConnectionClosed, OSError):
            self.on_ws_lost()
            return

        self.render_message(
            display_name=self.display_name,
            username=self.username,
            text=clean_text,
            time_str=now,
            is_mine=True,
            custom_color=self.avatar_color,
            avatar_b64=self.avatar_b64,
            attachment=payload.get("attachment"),
            save=True,
            room_code=self.active_room_code,
            message_id=client_msg_id,
        )

    def _collect_room_members(self, room_code):
        """Build sorted list of member dicts for a room from online_users, friends, peer_profiles, and room history."""
        seen = {}
        online_cf = {u.casefold() for u in getattr(self, "online_users", []) if isinstance(u, str)}

        def _add_user(uname, disp_hint=None, color_hint=None, b64_hint=None):
            if not uname or not isinstance(uname, str):
                return
            u_clean = uname.strip()
            if not u_clean:
                return
            u_cf = u_clean.casefold()
            if u_cf in seen:
                return
            is_me = u_cf == self.username.casefold()
            if is_me:
                seen[u_cf] = {
                    "username": self.username,
                    "display_name": self.display_name,
                    "online": True,
                    "is_me": True,
                    "avatar_color": self.avatar_color,
                    "avatar_b64": self.avatar_b64,
                }
                return
            disp, col, b64 = self._get_peer_appearance(
                u_clean,
                fallback_disp=disp_hint or u_clean,
                fallback_color=color_hint,
                fallback_b64=b64_hint,
            )
            seen[u_cf] = {
                "username": u_clean,
                "display_name": disp or u_clean,
                "online": u_cf in online_cf,
                "is_me": False,
                "avatar_color": col or default_color_for(u_clean),
                "avatar_b64": b64,
            }

        _add_user(self.username)
        room_key = str(room_code).upper()
        if room_key in self.room_members_loaded:
            # Lista oficiala de pe server: identica pentru toti utilizatorii camerei.
            for sm in self.room_members_cache.get(room_key, []):
                _add_user(sm)
            hist = []
        else:
            # Temporar (pana vine lista de pe server): doar cei vazuti in istoricul camerei.
            for sm in self.room_members_cache.get(room_key, []):
                _add_user(sm)
            hist = load_json(self.room_history_file(room_code), [])
        if isinstance(hist, list):
            for entry in hist:
                if isinstance(entry, dict):
                    u_e = entry.get("username") or entry.get("name")
                    _add_user(
                        u_e,
                        disp_hint=entry.get("display_name") or entry.get("name"),
                        color_hint=entry.get("avatar_color"),
                        b64_hint=entry.get("avatar_b64"),
                    )

        members_list = list(seen.values())
        members_list.sort(
            key=lambda item: (
                0 if item.get("is_me") else (1 if item.get("online") else 2),
                str(item.get("display_name") or item.get("username") or "").casefold(),
            )
        )
        return members_list

    def refresh_room_members_indicator(self, room_code=None):
        code = room_code or self.active_room_code
        if not code or not hasattr(self, "members_btn"):
            return
        members_info = self._collect_room_members(code)
        total_cnt = len(members_info)
        online_cnt = sum(1 for m in members_info if m.get("online"))
        self.members_btn.setText(f"  {online_cnt} online")
        self.members_btn.setToolTip(f"{online_cnt} online · {total_cnt} members")

    def toggle_room_members_popover(self):
        code = self.active_room_code or "GLOBAL-0001"
        room = next((r for r in self.rooms if r["code"] == code), {"name": code, "code": code})
        members_info = self._collect_room_members(code)
        pop = RoomMembersPopover(
            room_name=room.get("name", code),
            room_code=code,
            members_info=members_info,
            parent=self,
        )
        pop.mention_selected.connect(self.insert_mention)
        pop.ping_selected.connect(lambda u: self.send_ping_notification(target_username=u))
        pop.profile_selected.connect(lambda u, w: self.open_user_profile_card(u, w))
        pop.popup_below(self.members_btn)

    def _open_quick_mention_menu(self):
        menu = QMenu(self)
        act_all = QAction("Ping @everyone (Notify all in room)", menu)
        act_all.triggered.connect(lambda: self.insert_mention("everyone"))
        menu.addAction(act_all)

        act_here = QAction("Ping @here (Notify active members)", menu)
        act_here.triggered.connect(lambda: self.insert_mention("here"))
        menu.addAction(act_here)

        code = self.active_room_code or "GLOBAL-0001"
        members_info = [m for m in self._collect_room_members(code) if not m.get("is_me")]
        if members_info:
            menu.addSeparator()
            for m in members_info[:12]:
                uname = m.get("username")
                disp = m.get("display_name") or uname
                label = f"@{uname}" if disp == uname else f"@{uname} ({disp})"
                act_u = QAction(label, menu)
                act_u.triggered.connect(lambda _=False, u=uname: self.insert_mention(u))
                menu.addAction(act_u)

        pos = self.mention_quick_btn.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4))
        menu.exec(pos)

    def _on_msg_input_changed(self, text):
        if not hasattr(self, "mention_suggest_bar"):
            return
        m = re.search(r"(?:^|\s)@([\w.\-]*)$", text)
        if not m:
            self.mention_suggest_bar.setVisible(False)
            return
        prefix = m.group(1).casefold()
        candidates = [("everyone", "Notify everyone"), ("here", "Notify active")]
        code = self.active_room_code or "GLOBAL-0001"
        for mem in self._collect_room_members(code):
            if not mem.get("is_me"):
                u = mem.get("username")
                if u:
                    candidates.append((u, mem.get("display_name") or u))

        matched = [
            (tok, lbl)
            for tok, lbl in candidates
            if not prefix or tok.casefold().startswith(prefix) or lbl.casefold().startswith(prefix)
        ][:6]

        self._clear_layout(self.mention_suggest_lay)
        if not matched:
            self.mention_suggest_bar.setVisible(False)
            return

        for tok, lbl in matched:
            btn = QPushButton(f"@{tok}")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(lbl)
            is_broadcast = tok in ("everyone", "here")
            btn.setStyleSheet(
                "QPushButton { background-color: rgba(245, 166, 35, 0.16); color: #ffd166;"
                " border: 1px solid rgba(245, 166, 35, 0.40); border-radius: 6px;"
                " padding: 3px 9px; font-size: 11px; font-weight: 700; }"
                "QPushButton:hover { background-color: rgba(245, 166, 35, 0.28); }"
                if is_broadcast
                else f"QPushButton {{ background-color: {BG_ELEVATED}; color: {TEXT_PRIMARY};"
                f" border: 1px solid {BORDER_STRONG}; border-radius: 6px;"
                f" padding: 3px 9px; font-size: 11px; font-weight: 600; }}"
                f"QPushButton:hover {{ background-color: {ACCENT}; color: #ffffff; border: 1px solid {ACCENT}; }}"
            )
            btn.clicked.connect(lambda _=False, t=tok: self._complete_mention_token(t))
            self.mention_suggest_lay.addWidget(btn)
        self.mention_suggest_lay.addStretch()
        self.mention_suggest_bar.setVisible(True)

    def _complete_mention_token(self, token_name):
        cur = self.msg_input.text()
        replaced = re.sub(r"(?<=^@)[\w.\-]*$|(?<=\s@)[\w.\-]*$", f"{token_name} ", cur)
        if replaced == cur:
            self.insert_mention(token_name)
        else:
            self.msg_input.setText(replaced)
            self.msg_input.setFocus()
        self.mention_suggest_bar.setVisible(False)

    def send_message(self):
        text = self.msg_input.text().strip()
        att = self.pending_attachment
        if not text and not att:
            return
        if not self.active_room_code:
            return
        self._dispatch_chat_payload(text=text, attachment=att)
        self.msg_input.clear()
        if hasattr(self, "mention_suggest_bar"):
            self.mention_suggest_bar.setVisible(False)
        if att is not None:
            self._clear_pending_attachment()

    def insert_mention(self, username):
        if not username:
            return
        cur = self.msg_input.text()
        token = f"@{username} "
        if not cur or cur.endswith(" "):
            self.msg_input.setText(cur + token)
        else:
            self.msg_input.setText(cur + " " + token)
        self.msg_input.setFocus()

    def copy_message_text(self, text):
        if text:
            QApplication.clipboard().setText(text)

    def on_ws_message(self, raw):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                ev_type = data.get("type")
                if ev_type == "ping":
                    from_disp = data.get("from_display_name") or data.get("from_user") or "Someone"
                    rc = data.get("room_code") or "GLOBAL-0001"
                    target_u = data.get("target_username")
                    if target_u and str(target_u).casefold() != self.username.casefold() and str(data.get("from_user", "")).casefold() != self.username.casefold():
                        return
                    self._show_ping_alert(f"{from_disp} pinged #{rc}")
                    return
                if ev_type == "message_deleted":
                    self._apply_remote_message_deleted(
                        str(data.get("message_id") or ""),
                        str(data.get("room_code") or ""),
                        str(data.get("deleted_by") or ""),
                    )
                    return
                if ev_type == "welcome":
                    all_profs = data.get("profiles")
                    if isinstance(all_profs, list):
                        for p in all_profs:
                            if isinstance(p, dict) and p.get("username"):
                                u_raw = str(p["username"]).strip()
                                u_k = u_raw.casefold()
                                p["gradient"] = normalize_gradient_cfg(p.get("gradient"))
                                self.peer_profiles[u_k] = p
                                if p.get("avatar_b64"):
                                    self.peer_avatars[u_k] = p.get("avatar_b64")
                                if u_k != self.username.casefold():
                                    self._refresh_visible_messages_for_user(
                                        target_username=u_raw,
                                        new_display_name=p.get("display_name") or u_raw,
                                        custom_color=p.get("avatar_color"),
                                        new_avatar_b64=p.get("avatar_b64"),
                                        only_mine=False,
                                    )
                        self.save_profile()
                        if hasattr(self, "friends_list_layout"):
                            self.refresh_friends_ui()
                    return
                if ev_type == "profile_response":
                    u_name = str(data.get("username") or "").strip()
                    u_prof = data.get("profile") if isinstance(data.get("profile"), dict) else None
                    if u_name and u_prof:
                        u_prof["gradient"] = normalize_gradient_cfg(u_prof.get("gradient"))
                        self.peer_profiles[u_name.casefold()] = u_prof
                        if u_prof.get("avatar_b64"):
                            self.peer_avatars[u_name.casefold()] = u_prof.get("avatar_b64")
                        self.save_profile()
                        if hasattr(self, "friends_list_layout"):
                            self.refresh_friends_ui()
                        if u_name.casefold() != self.username.casefold():
                            self._refresh_visible_messages_for_user(
                                target_username=u_name,
                                new_display_name=u_prof.get("display_name") or u_name,
                                custom_color=u_prof.get("avatar_color"),
                                new_avatar_b64=u_prof.get("avatar_b64"),
                                only_mine=False,
                            )
                            self._refresh_user_in_room_history(
                                target_username=u_name,
                                new_display_name=u_prof.get("display_name") or u_name,
                                new_avatar_b64=u_prof.get("avatar_b64"),
                                only_mine=False,
                                new_avatar_color=u_prof.get("avatar_color"),
                            )
                            if hasattr(self, "friends_list_layout"):
                                self.refresh_friends_ui()
                        if self._active_popover is not None and getattr(self._active_popover, "username", "").casefold() == u_name.casefold():
                            is_on = any(u.casefold() == u_name.casefold() for u in getattr(self, "online_users", []))
                            self._active_popover.update_profile_data(u_prof, is_online=is_on)
                    return
                if ev_type == "profile_updated":
                    u_name = str(data.get("username") or "").strip()
                    u_prof = data.get("profile") if isinstance(data.get("profile"), dict) else None
                    if u_name and u_prof:
                        if "gradient" not in u_prof:
                            u_prof["gradient"] = normalize_gradient_cfg({
                                "mode": u_prof.get("gradient_mode", "none"),
                                "effect": u_prof.get("gradient_effect", "smooth"),
                                "colors": u_prof.get("gradient_colors", DEFAULT_GRADIENT_COLORS),
                            })
                        self.peer_profiles[u_name.casefold()] = u_prof
                        if u_prof.get("avatar_b64"):
                            self.peer_avatars[u_name.casefold()] = u_prof.get("avatar_b64")
                        self.save_profile()
                        self._refresh_visible_messages_for_user(
                            target_username=u_name,
                            new_display_name=u_prof.get("display_name") or u_name,
                            custom_color=u_prof.get("avatar_color"),
                            new_avatar_b64=u_prof.get("avatar_b64"),
                            only_mine=False,
                        )
                        self._refresh_user_in_room_history(
                            target_username=u_name,
                            new_display_name=u_prof.get("display_name") or u_name,
                            new_avatar_b64=u_prof.get("avatar_b64"),
                            only_mine=False,
                            new_avatar_color=u_prof.get("avatar_color"),
                        )
                        if hasattr(self, "friends_list_layout"):
                            self.refresh_friends_ui()
                    return
                if ev_type == "room_member_joined":
                    rc_j = str(data.get("room_code") or "").upper()
                    u_j = str(data.get("username") or "").strip()
                    if rc_j and u_j:
                        lst = self.room_members_cache.setdefault(rc_j, [])
                        if not any(x.casefold() == u_j.casefold() for x in lst):
                            lst.append(u_j)
                        if self.active_room_code and self.active_room_code.upper() == rc_j:
                            self._fetch_room_members(self.active_room_code)
                            self.refresh_room_members_indicator(self.active_room_code)
                    return
                if ev_type == "room_avatar_updated":
                    rc_a = str(data.get("room_code") or "").upper()
                    if rc_a and any(isinstance(x, dict) and str(x.get("code", "")).upper() == rc_a for x in self.rooms):
                        av_in = data.get("avatar_b64")
                        if isinstance(data.get("owner"), str) and data.get("owner").strip():
                            self.room_owners[rc_a] = data.get("owner").strip()
                        self._set_room_avatar(rc_a, av_in if isinstance(av_in, str) and av_in.strip() else None)
                    return
                if ev_type == "room_deleted":
                    rc_x = str(data.get("room_code") or "").upper()
                    if rc_x and any(str(x.get("code", "")).upper() == rc_x for x in self.rooms if isinstance(x, dict)):
                        room_x = next(x for x in self.rooms if str(x.get("code", "")).upper() == rc_x)
                        room_name_x = room_x.get("name") or rc_x
                        by_x = str(data.get("by") or "")
                        self._remove_room_local(rc_x, delete_history=True)
                        if by_x.casefold() == self.username.casefold():
                            QMessageBox.information(self, "Room Deleted", f"'{room_name_x}' was deleted.")
                        else:
                            QMessageBox.information(
                                self, "Room Deleted",
                                f"'{room_name_x}' was deleted by its creator and is no longer available.",
                            )
                    return
                if ev_type == "room_owner_changed":
                    rc_o = str(data.get("room_code") or "").upper()
                    new_o = data.get("owner")
                    if rc_o and isinstance(new_o, str) and new_o.strip():
                        self.room_owners[rc_o] = new_o.strip()
                        self._update_room_icon_tooltip(rc_o)
                    return
                if ev_type == "room_action_denied":
                    rc_n = str(data.get("room_code") or "").upper()
                    if rc_n and isinstance(data.get("owner"), str) and data.get("owner").strip():
                        self.room_owners[rc_n] = data.get("owner").strip()
                    QMessageBox.information(self, "Room", "Only the creator of this chat can do that.")
                    return
                if ev_type == "room_avatar_denied":
                    rc_d = str(data.get("room_code") or "").upper()
                    if rc_d:
                        if isinstance(data.get("owner"), str) and data.get("owner").strip():
                            self.room_owners[rc_d] = data.get("owner").strip()
                        av_d = data.get("avatar_b64")
                        self._set_room_avatar(rc_d, av_d if isinstance(av_d, str) and av_d.strip() else None)
                        self._update_room_icon_tooltip(rc_d)
                        self._warn_not_room_owner()
                    return
                if ev_type == "presence_update":
                    ous = data.get("online_users")
                    if isinstance(ous, list):
                        self.online_users = [str(x) for x in ous if isinstance(x, str)]
                        print(f"[ws] online acum: {self.online_users}", file=sys.stderr)
                        self.refresh_room_members_indicator()
                    return
            if data.get("action") in ("delete", "delete_message") or data.get("deleted_id"):
                del_id = str(data.get("message_id") or data.get("id") or data.get("deleted_id") or "")
                if del_id:
                    self._apply_remote_message_deleted(
                        del_id,
                        str(data.get("room_code") or ""),
                        str(data.get("deleted_by") or data.get("name") or ""),
                    )
                return

            sender = data.get("name")
            text = data.get("text")
            time_str = data.get("time", "")
            sender_display = data.get("display_name")
            attachment = data.get("attachment") if isinstance(data.get("attachment"), dict) else None
            msg_id = str(data.get("id") or data.get("message_id") or secrets.token_hex(7))
            if not isinstance(sender, str) or not isinstance(text, str):
                return
        except (ValueError, TypeError):
            return

        if text.startswith("[FRIEND_REQ:"):
            match = re.match(r"^\[FRIEND_REQ:([^\]]+)\]$", text)
            if match and match.group(1).casefold() == self.username.casefold():
                if sender not in self.friends and sender not in self.incoming_requests:
                    self.incoming_requests.append(sender)
                    self.save_profile()
                    self.refresh_friends_ui()
                self._ensure_peer_profile(sender)
            return

        if text.startswith("[FRIEND_ACC:"):
            match = re.match(r"^\[FRIEND_ACC:([^\]]+)\]$", text)
            if match and match.group(1).casefold() == self.username.casefold():
                self.outgoing_requests = [
                    u for u in self.outgoing_requests if u.casefold() != sender.casefold()
                ]
                if sender not in self.friends:
                    self.friends.append(sender)
                self.save_profile()
                self.refresh_friends_ui()
                self._ensure_peer_profile(sender)
            return

        room_code = "GLOBAL-0001"
        clean_text = text
        room_match = re.match(r"^\[ROOM:([A-Z0-9\-]{4,20})\]\s*(.*)$", text, re.DOTALL)
        if room_match:
            room_code = room_match.group(1)
            clean_text = room_match.group(2)

        if not any(r["code"] == room_code for r in self.rooms):
            return

        disp = sender_display.strip() if isinstance(sender_display, str) and sender_display.strip() else sender
        incoming_prof = data.get("profile") if isinstance(data.get("profile"), dict) else None
        peer_changed = False
        if incoming_prof and sender.casefold() != self.username.casefold():
            incoming_prof["gradient"] = normalize_gradient_cfg(incoming_prof.get("gradient"))
            self.peer_profiles[sender.casefold()] = incoming_prof
            peer_changed = True

        incoming_color = data.get("avatar_color") or (
            incoming_prof.get("avatar_color") if isinstance(incoming_prof, dict) else None
        )
        if isinstance(incoming_color, str) and incoming_color.strip() and sender.casefold() != self.username.casefold():
            prof_entry = self.peer_profiles.setdefault(sender.casefold(), {"username": sender})
            if prof_entry.get("avatar_color") != incoming_color.strip():
                prof_entry["avatar_color"] = incoming_color.strip()
                peer_changed = True

        incoming_b64 = data.get("avatar_b64")
        if isinstance(incoming_b64, str) and incoming_b64.strip():
            clean_b64 = incoming_b64.strip()
            if self.peer_avatars.get(sender.casefold()) != clean_b64:
                self.peer_avatars[sender.casefold()] = clean_b64
                peer_changed = True
            if sender.casefold() != self.username.casefold():
                prof_entry = self.peer_profiles.setdefault(sender.casefold(), {"username": sender})
                prof_entry["avatar_b64"] = clean_b64

        if peer_changed:
            self.save_profile()

        disp, peer_color, peer_b64 = self._get_peer_appearance(
            sender,
            fallback_disp=disp,
            fallback_color=incoming_color,
            fallback_b64=incoming_b64,
        )

        if peer_changed and sender.casefold() != self.username.casefold():
            self._refresh_visible_messages_for_user(
                target_username=sender,
                new_display_name=disp,
                custom_color=peer_color,
                new_avatar_b64=peer_b64,
                only_mine=False,
            )
            self._refresh_user_in_room_history(
                target_username=sender,
                new_display_name=disp,
                new_avatar_b64=peer_b64,
                only_mine=False,
                new_avatar_color=peer_color,
            )

        m_info = parse_message_mentions(clean_text, self.username, self.display_name)
        if m_info.get("is_ping_for_me") and sender.casefold() != self.username.casefold():
            if m_info.get("has_everyone"):
                self._show_ping_alert(f"{disp} pinged @everyone in #{room_code}")
            elif m_info.get("has_here"):
                self._show_ping_alert(f"{disp} pinged @here in #{room_code}")
            else:
                self._show_ping_alert(f"{disp} mentioned you in #{room_code}")

        if self.active_room_code == room_code:
            self.render_message(
                display_name=disp,
                username=sender,
                text=clean_text,
                time_str=time_str,
                is_mine=False,
                custom_color=peer_color,
                avatar_b64=peer_b64,
                attachment=attachment,
                save=True,
                room_code=room_code,
                message_id=msg_id,
            )
            self.refresh_room_members_indicator(room_code)
        else:
            self.append_room_history(
                room_code,
                display_name=disp,
                username=sender,
                text=clean_text,
                time_str=time_str,
                is_mine=False,
                avatar_color=peer_color,
                avatar_b64=peer_b64,
                attachment=attachment,
                message_id=msg_id,
            )

    def render_message(
        self,
        display_name,
        username,
        text,
        time_str,
        is_mine,
        custom_color=None,
        avatar_b64=None,
        attachment=None,
        save=True,
        room_code=None,
        message_id="",
        deleted=False,
    ):
        msg_row = MessageRow(
            display_name,
            username,
            text,
            time_str,
            is_mine,
            custom_color=custom_color,
            avatar_b64=avatar_b64,
            attachment=attachment,
            message_id=message_id or "",
            deleted=bool(deleted),
            current_username=self.username,
            current_display_name=self.display_name,
        )
        msg_row.profile_clicked.connect(self.open_user_profile_card)
        msg_row.delete_clicked.connect(self.request_delete_message)
        msg_row.copy_text_clicked.connect(self.copy_message_text)
        msg_row.mention_user_clicked.connect(self.insert_mention)
        msg_row.ping_user_clicked.connect(lambda target_u: self.send_ping_notification(target_username=target_u))

        insert_idx = max(0, self.messages_layout.count() - 1)
        self.messages_layout.insertWidget(insert_idx, msg_row)
        msg_row.show()
        self.messages_layout.invalidate()
        self.msg_container.adjustSize()

        def _scroll_chat_bottom():
            bar = self.scroll.verticalScrollBar()
            bar.setValue(bar.maximum())

        QTimer.singleShot(0, _scroll_chat_bottom)
        QTimer.singleShot(60, _scroll_chat_bottom)

        if save and room_code:
            self.append_room_history(
                room_code,
                display_name,
                username,
                text,
                time_str,
                is_mine,
                avatar_color=custom_color,
                avatar_b64=avatar_b64,
                attachment=attachment,
                message_id=message_id,
            )

    def append_room_history(
        self,
        room_code,
        display_name,
        username,
        text,
        time_str,
        is_mine,
        avatar_color=None,
        avatar_b64=None,
        attachment=None,
        message_id="",
    ):
        h_file = self.room_history_file(room_code)
        history = load_json(h_file, [])
        if not isinstance(history, list):
            history = []
        entry = {
            "id": message_id or secrets.token_hex(7),
            "name": display_name,
            "display_name": display_name,
            "username": username,
            "text": text,
            "time": time_str,
            "created_at": datetime.now().timestamp(),
            "is_mine": is_mine,
            "deleted": False,
            "avatar_color": avatar_color if (isinstance(avatar_color, str) and avatar_color.strip()) else None,
            "avatar_b64": avatar_b64 if (isinstance(avatar_b64, str) and avatar_b64.strip()) else None,
        }
        if isinstance(attachment, dict) and attachment.get("data_b64"):
            entry["attachment"] = {
                "kind": attachment.get("kind", "image"),
                "name": attachment.get("name", ""),
                "data_b64": attachment.get("data_b64"),
            }
        history.append(entry)
        del history[:-MAX_HISTORY]
        try:
            save_json(h_file, history)
        except OSError:
            pass

    def _show_disconnected_ui(self, text="Disconnected"):
        self.status_dot.setStyleSheet(f"background-color: {DANGER}; border: none; border-radius: 3px;")
        self.conn_status.setText(text)
        self.conn_status.setStyleSheet(
            f"color: {DANGER}; background: transparent; border: none;"
            f" padding: 0px; margin: 0px; font-weight: 500; font-size: 11px;"
        )
        self.msg_input.setEnabled(False)
        self.send_btn.setEnabled(False)

    def on_ws_lost(self, lost_ws=None):
        if lost_ws is not None and lost_ws is not self.ws:
            return  # semnal intarziat de la o conexiune veche; conexiunea curenta e buna
        self.online = False
        if self._closing or not self.ws_token:
            self._show_disconnected_ui("Disconnected")
            return
        # Prima cadere: reconectare silentioasa (statusul ramane "Connected" daca reuseste imediat).
        if self._reconnect_attempts >= 1:
            self._show_disconnected_ui("Reconnecting...")
        self._schedule_reconnect()

    # --- Auto-reconnect ---

    def _schedule_reconnect(self):
        if self._closing or self._reconnecting or not self.ws_token:
            return
        if self._reconnect_attempts >= 12:
            self._show_disconnected_ui("Disconnected")
            return
        self._reconnecting = True
        delay_ms = 250 if self._reconnect_attempts == 0 else min(2000 * self._reconnect_attempts, 15000)
        self._reconnect_attempts += 1
        QTimer.singleShot(delay_ms, self._start_reconnect)

    def _start_reconnect(self):
        if self._closing:
            self._reconnecting = False
            return
        try:
            self.ws.close()
        except Exception:
            pass
        worker = ReconnectWorker(self.ws_token, self.username, self.ws_password)
        worker.success.connect(self._on_reconnect_ok)
        worker.failed.connect(self._on_reconnect_failed)
        self._reconnect_worker = worker
        worker.start()

    def _on_reconnect_failed(self, reason="network"):
        self._reconnecting = False
        if self._closing:
            return
        if reason == "auth":
            self._closing = True
            QMessageBox.warning(
                self, "Session expired",
                "Your session is no longer valid on the server. Please sign in again.",
            )
            self.handle_logout()
            return
        self._show_disconnected_ui("Reconnecting...")
        self._schedule_reconnect()

    def _on_reconnect_ok(self, new_ws, new_token=""):
        self._reconnecting = False
        if new_token:
            global API_TOKEN
            self.ws_token = new_token
            API_TOKEN = new_token
        if self._closing:
            try:
                new_ws.close()
            except Exception:
                pass
            return
        self._reconnect_attempts = 0
        self.ws = new_ws
        self.receiver = ReceiverThread(self.ws)
        self.receiver.message_received.connect(self.on_ws_message)
        self.receiver.connection_lost.connect(self.on_ws_lost)
        self.receiver.start()
        self.online = True
        self.status_dot.setStyleSheet(f"background-color: {SUCCESS}; border: none; border-radius: 3px;")
        self.conn_status.setText("Connected")
        self.conn_status.setStyleSheet(
            f"color: {TEXT_SECONDARY}; background: transparent; border: none;"
            f" padding: 0px; margin: 0px; font-weight: 500; font-size: 11px;"
        )
        self.msg_input.setEnabled(True)
        self.send_btn.setEnabled(True)
        self._sync_rooms_with_server()

    # --- Friends Logic ---

    def search_and_request_friend(self):
        target = self.friend_search_input.text().strip()
        if not target:
            return
        if target.casefold() == self.username.casefold():
            self.friend_search_status.setStyleSheet(f"color: {DANGER}; font-size: 12px;")
            self.friend_search_status.setText("You cannot send a friend request to yourself.")
            return
        if any(f.casefold() == target.casefold() for f in self.friends):
            self.friend_search_status.setStyleSheet(f"color: {WARNING}; font-size: 12px;")
            self.friend_search_status.setText(f"{target} is already in your contacts.")
            return

        self.friend_search_status.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
        self.friend_search_status.setText(f"Looking up '{target}'...")

        worker = CheckWorker(target)
        worker.result.connect(self.on_friend_search_result)
        self._workers.add(worker)
        worker.finished.connect(lambda w=worker: self._workers.discard(w))
        worker.start()

    def on_friend_search_result(self, target, exists):
        if exists is None:
            self.friend_search_status.setStyleSheet(f"color: {DANGER}; font-size: 12px;")
            self.friend_search_status.setText("Unable to reach the server. Please try again.")
            return
        if not exists:
            self.friend_search_status.setStyleSheet(f"color: {DANGER}; font-size: 12px;")
            self.friend_search_status.setText(f"No user found with username '{target}'.")
            return

        if not any(u.casefold() == target.casefold() for u in self.outgoing_requests):
            self.outgoing_requests.append(target)
            self.save_profile()

        try:
            now = datetime.now().strftime("%H:%M")
            self.ws.send(json.dumps({"text": f"[FRIEND_REQ:{target}]", "time": now}))
        except Exception:
            pass
        self._ensure_peer_profile(target)

        self.friend_search_input.clear()
        self.friend_search_status.setStyleSheet(f"color: {SUCCESS}; font-size: 12px;")
        self.friend_search_status.setText(f"Friend request sent to @{target}.")
        self.refresh_friends_ui()

    def accept_friend_request(self, sender):
        self.incoming_requests = [u for u in self.incoming_requests if u.casefold() != sender.casefold()]
        if not any(f.casefold() == sender.casefold() for f in self.friends):
            self.friends.append(sender)
        self.save_profile()
        try:
            now = datetime.now().strftime("%H:%M")
            self.ws.send(json.dumps({"text": f"[FRIEND_ACC:{sender}]", "time": now}))
        except Exception:
            pass
        self.refresh_friends_ui()

    def decline_friend_request(self, sender):
        self.incoming_requests = [u for u in self.incoming_requests if u.casefold() != sender.casefold()]
        self.save_profile()
        self.refresh_friends_ui()

    def remove_friend(self, friend_name):
        self.friends = [f for f in self.friends if f.casefold() != friend_name.casefold()]
        self.outgoing_requests = [u for u in self.outgoing_requests if u.casefold() != friend_name.casefold()]
        self.save_profile()
        self.refresh_friends_ui()

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear_layout(item.layout())

    def refresh_friends_ui(self):
        self._clear_layout(self.incoming_list_layout)
        self._clear_layout(self.outgoing_list_layout)
        self._clear_layout(self.friends_list_layout)

        inc_count = len(self.incoming_requests)
        out_count = len(self.outgoing_requests)
        fr_count = len(self.friends)
        self.incoming_badge.setText(str(inc_count))
        self.outgoing_badge.setText(str(out_count))
        self.friends_count_badge.setText(str(fr_count))

        if not self.incoming_requests:
            self.incoming_list_layout.addWidget(make_label("No requests", TEXT_MUTED, size=12))
        else:
            for req_user in self.incoming_requests:
                req_disp, req_color, req_b64 = self._get_peer_appearance(req_user)
                row_card = QFrame()
                row_card.setObjectName("subCard")
                row = QHBoxLayout(row_card)
                row.setContentsMargins(12, 9, 12, 9)
                row.setSpacing(10)
                row.addWidget(make_avatar(req_disp, 32, custom_color=req_color, avatar_b64=req_b64))

                name_col = QVBoxLayout()
                name_col.setSpacing(1)
                name_col.addWidget(make_label(req_disp, req_color or TEXT_PRIMARY, weight=600, size=13))
                name_col.addWidget(make_label(f"@{req_user}", TEXT_MUTED, size=11))
                row.addLayout(name_col, 1)

                acc_btn = QPushButton("Accept")
                acc_btn.setObjectName("successBtn")
                acc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                acc_btn.clicked.connect(lambda _=False, u=req_user: self.accept_friend_request(u))

                dec_btn = QPushButton("Decline")
                dec_btn.setObjectName("dangerBtn")
                dec_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                dec_btn.clicked.connect(lambda _=False, u=req_user: self.decline_friend_request(u))

                row.addWidget(acc_btn)
                row.addWidget(dec_btn)
                self.incoming_list_layout.addWidget(row_card)

        if not self.outgoing_requests:
            self.outgoing_list_layout.addWidget(make_label("Nothing sent", TEXT_MUTED, size=12))
        else:
            for pending in self.outgoing_requests:
                pend_disp, pend_color, pend_b64 = self._get_peer_appearance(pending)
                row_card = QFrame()
                row_card.setObjectName("subCard")
                row = QHBoxLayout(row_card)
                row.setContentsMargins(12, 9, 12, 9)
                row.setSpacing(10)
                row.addWidget(make_avatar(pend_disp, 32, custom_color=pend_color, avatar_b64=pend_b64))

                name_col = QVBoxLayout()
                name_col.setSpacing(1)
                name_col.addWidget(make_label(pend_disp, pend_color or TEXT_PRIMARY, weight=600, size=13))
                name_col.addWidget(make_label(f"@{pending} · pending", TEXT_MUTED, size=11))
                row.addLayout(name_col, 1)

                cancel_btn = QPushButton("Cancel")
                cancel_btn.setObjectName("ghostBtn")
                cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                cancel_btn.clicked.connect(lambda _=False, u=pending: self.remove_friend(u))
                row.addWidget(cancel_btn)
                self.outgoing_list_layout.addWidget(row_card)

        query = self.friends_filter_input.text().strip().casefold() if hasattr(self, "friends_filter_input") else ""
        filtered_friends = [f for f in self.friends if query in f.casefold()]

        if not filtered_friends:
            msg = "No results" if query else "No friends yet"
            self.friends_list_layout.addWidget(make_label(msg, TEXT_MUTED, size=12))
        else:
            for fr in filtered_friends:
                fr_disp, fr_color, fr_b64 = self._get_peer_appearance(fr)
                row_card = QFrame()
                row_card.setObjectName("subCard")
                row = QHBoxLayout(row_card)
                row.setContentsMargins(12, 9, 12, 9)
                row.setSpacing(10)
                row.addWidget(make_avatar(fr_disp, 34, custom_color=fr_color, avatar_b64=fr_b64))

                name_col = QVBoxLayout()
                name_col.setSpacing(1)
                name_col.addWidget(make_label(fr_disp, fr_color or TEXT_PRIMARY, weight=600, size=13))
                name_col.addWidget(make_label(f"@{fr}", TEXT_MUTED, size=11))
                row.addLayout(name_col, 1)

                rem_btn = QPushButton("Remove")
                rem_btn.setObjectName("dangerBtn")
                rem_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                rem_btn.clicked.connect(lambda _=False, u=fr: self.remove_friend(u))
                row.addWidget(rem_btn)
                self.friends_list_layout.addWidget(row_card)

    # --- Cleanup & Logout ---

    def close_active_popover(self):
        pop = self._active_popover
        self._active_popover = None
        if pop is None:
            return
        try:
            if hasattr(pop, "cleanup_resources"):
                pop.cleanup_resources()
            for card_child in pop.findChildren(UnifiedProfileCardFrame):
                card_child._anim_timer.stop()
                card_child._cleanup_media()
            pop.hide()
            pop.close()
            pop.deleteLater()
        except Exception:
            pass

    def shutdown_ws(self):
        self._closing = True
        self.close_active_popover()
        try:
            self.ws.close()
        except Exception:
            pass
        if self.receiver.isRunning():
            self.receiver.wait(1500)

    def choose_profile_banner(self, gif_only=False):
        flt = "GIF Animations (*.gif)" if gif_only else "Images & GIFs (*.png *.jpg *.jpeg *.webp *.bmp *.gif)"
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Profile Banner",
            str(Path.home()),
            flt,
        )
        if not file_path:
            return
        kind, b64_str, err = prepare_banner_media(file_path)
        if err or not b64_str:
            QMessageBox.warning(self, "Banner Error", err or "Could not load banner.")
            return
        self.banner_kind = kind or "image"
        self.banner_b64 = b64_str
        self.banner_info_lbl.setText(f"Banner mode: {self.banner_kind} (unsaved)")
        self._sync_profile_preview()

    def reset_profile_banner(self):
        self.banner_kind = "color"
        self.banner_b64 = None
        self.banner_info_lbl.setText("Banner mode: color")
        self._sync_profile_preview()

    def _set_gradient_mode(self, mode):
        if mode in GRADIENT_MODES:
            self.gradient_cfg["mode"] = mode
            self._refresh_gradient_controls_ui()
            self._sync_profile_preview()

    def _set_gradient_effect(self, effect):
        if effect in GRADIENT_EFFECTS:
            self.gradient_cfg["effect"] = effect
            if self.gradient_cfg["mode"] == "none":
                self.gradient_cfg["mode"] = "static"
            self._refresh_gradient_controls_ui()
            self._sync_profile_preview()

    def _pick_gradient_color(self, idx):
        colors = list(self.gradient_cfg.get("colors") or DEFAULT_GRADIENT_COLORS)
        while len(colors) < 3:
            colors.append("#5e6ad2")
        current = QColor(colors[idx])
        chosen = QColorDialog.getColor(current, self, f"Choose Gradient Color {idx + 1}")
        if chosen.isValid():
            colors[idx] = chosen.name().lower()
            self.gradient_cfg["colors"] = colors
            if self.gradient_cfg["mode"] == "none":
                self.gradient_cfg["mode"] = "static"
            self._refresh_gradient_controls_ui()
            self._sync_profile_preview()

    def _apply_gradient_palette(self, colors):
        if not isinstance(colors, list) or len(colors) < 2:
            return
        self.gradient_cfg["colors"] = [str(c).lower() for c in colors[:3]]
        if self.gradient_cfg.get("mode") == "none":
            self.gradient_cfg["mode"] = "static"
        self._refresh_gradient_controls_ui()
        self._sync_profile_preview()

    def _refresh_gradient_controls_ui(self):
        if not hasattr(self, "_grad_mode_btns"):
            return
        cur_mode = self.gradient_cfg.get("mode", "none")
        cur_eff = self.gradient_cfg.get("effect", "smooth")
        for m, btn in self._grad_mode_btns.items():
            btn.setChecked(m == cur_mode)
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {ACCENT if m == cur_mode else BG_BASE};"
                f" color: {'#ffffff' if m == cur_mode else TEXT_SECONDARY};"
                f" border: 1px solid {ACCENT if m == cur_mode else BORDER_STRONG};"
                f" border-radius: 6px; padding: 5px 10px; font-size: 11px; font-weight: 600; }}"
            )
        for ef, btn in self._grad_effect_btns.items():
            btn.setChecked(ef == cur_eff)
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {BG_ELEVATED if ef == cur_eff else BG_BASE};"
                f" color: {ACCENT_HOVER if ef == cur_eff else TEXT_SECONDARY};"
                f" border: 1px solid {ACCENT if ef == cur_eff else BORDER_STRONG};"
                f" border-radius: 6px; padding: 5px 10px; font-size: 11px; font-weight: 600; }}"
            )
        colors = self.gradient_cfg.get("colors") or DEFAULT_GRADIENT_COLORS
        for i, btn in enumerate(getattr(self, "_grad_color_btns", [])):
            c_hex = colors[i] if i < len(colors) else "#5e6ad2"
            btn.setStyleSheet(
                f"background-color: {c_hex}; color: #ffffff; border: 1px solid {BORDER_STRONG};"
                f" border-radius: 6px; padding: 5px 10px; font-size: 11px; font-weight: 600;"
            )

    def _sync_banner_and_gradient_preview(self):
        if hasattr(self, "preview_unified_card"):
            self.preview_unified_card.set_appearance(
                banner_color=self.banner_color,
                banner_kind=self.banner_kind,
                banner_b64=self.banner_b64,
                accent_color=self.avatar_color,
                gradient_cfg=self.gradient_cfg,
            )

        if hasattr(self, "banner_info_lbl"):
            self.banner_info_lbl.setText(
                f"Banner: {self.banner_kind} · Gradient: {self.gradient_cfg.get('mode', 'none')} ({self.gradient_cfg.get('effect', 'smooth')})"
            )

    def send_ping_notification(self, target_username=None):
        room_code = self.active_room_code or "GLOBAL-0001"
        payload = {
            "type": "ping",
            "room_code": room_code,
            "target_username": target_username,
            "note": f"Ping from {self.display_name}",
            "time": datetime.now().strftime("%H:%M"),
            "display_name": self.display_name,
        }
        try:
            self.ws.send(json.dumps(payload))
        except Exception:
            pass
        if target_username:
            self._show_ping_alert(f"Ping sent to @{target_username} in #{room_code}")
        else:
            self._show_ping_alert(f"Pinged #{room_code} ({self.display_name})")

    def _show_ping_alert(self, msg_text):
        try:
            QApplication.beep()
        except Exception:
            pass
        if hasattr(self, "ping_banner") and hasattr(self, "ping_banner_lbl"):
            self.ping_banner_lbl.setText(msg_text)
            self.ping_banner.setVisible(True)
            QTimer.singleShot(4200, lambda: self.ping_banner.setVisible(False))

    def request_delete_message(self, message_id):
        if not message_id:
            return
        room_code = self.active_room_code or "GLOBAL-0001"
        try:
            self.ws.send(json.dumps({
                "type": "delete_message",
                "action": "delete",
                "id": message_id,
                "message_id": message_id,
                "room_code": room_code,
            }))
        except Exception:
            pass
        self._apply_remote_message_deleted(message_id, room_code, self.username)

    def _apply_remote_message_deleted(self, message_id, room_code=None, deleted_by=""):
        if not message_id:
            return
        for i in range(self.messages_layout.count()):
            item = self.messages_layout.itemAt(i)
            w = item.widget() if item else None
            if isinstance(w, MessageRow) and getattr(w, "message_id", "") == message_id:
                w.mark_deleted()
                self.messages_layout.invalidate()
                self.msg_container.adjustSize()
        target_rooms = [room_code] if room_code else [r.get("code") for r in self.rooms if isinstance(r, dict)]
        if "GLOBAL-0001" not in target_rooms:
            target_rooms.append("GLOBAL-0001")
        for rc in target_rooms:
            if not rc:
                continue
            h_file = self.room_history_file(rc)
            hist = load_json(h_file, [])
            if isinstance(hist, list):
                changed = False
                for entry in hist:
                    if isinstance(entry, dict) and (
                        entry.get("id") == message_id or entry.get("message_id") == message_id
                    ):
                        entry["deleted"] = True
                        entry["deleted_by"] = deleted_by
                        entry["text"] = ""
                        entry.pop("attachment", None)
                        changed = True
                if changed:
                    try:
                        save_json(h_file, hist)
                    except OSError:
                        pass

    def open_user_profile_card(self, username, anchor_widget=None, force_refresh=False):
        uname = (username or "").strip()
        if not uname:
            return
        if uname.casefold() == self.username.casefold():
            prof = {
                "username": self.username,
                "display_name": self.display_name,
                "status_note": self.status_note,
                "bio": self.bio_text,
                "avatar_color": self.avatar_color,
                "avatar_b64": self.avatar_b64,
                "banner_color": self.banner_color,
                "banner_kind": self.banner_kind,
                "banner_b64": self.banner_b64,
                "gradient": self.gradient_cfg,
            }
        else:
            prof = self.peer_profiles.get(uname.casefold()) or {
                "username": uname,
                "display_name": uname,
                "status_note": "Member",
                "bio": "",
                "avatar_color": default_color_for(uname),
                "avatar_b64": self.peer_avatars.get(uname.casefold()),
                "banner_color": DEFAULT_BANNER_COLOR,
                "banner_kind": "color",
                "banner_b64": None,
                "gradient": normalize_gradient_cfg(None),
            }

        prev_pos = None
        if self._active_popover is not None:
            try:
                if (
                    (not force_refresh)
                    and getattr(self._active_popover, "username", "").casefold() == uname.casefold()
                    and self._active_popover.isVisible()
                ):
                    self.close_active_popover()
                    return
                if force_refresh:
                    prev_pos = getattr(self._active_popover, "_last_global_pos", None)
            except RuntimeError:
                pass
            self.close_active_popover()

        # Profilul e deja in cache si ramane la zi prin evenimentele "profile_updated";
        # evitam cererea (profilul poate avea MB cu banner) ca sa nu incarcam conexiunea.
        _cached = self.peer_profiles.get(uname.casefold())
        if (not force_refresh) and uname.casefold() != self.username.casefold() and not _cached:
            try:
                self.ws.send(json.dumps({"type": "get_profile", "username": uname}))
            except Exception:
                pass
        is_on = any(u.casefold() == uname.casefold() for u in getattr(self, "online_users", []))
        pop = InlineProfilePopover(prof, is_online=is_on, parent=self)
        pop._anchor_widget = anchor_widget
        if prev_pos is not None:
            pop._last_global_pos = prev_pos
        pop.ping_requested.connect(lambda target_u: self.send_ping_notification(target_username=target_u))
        pop.mention_requested.connect(self.insert_mention)
        self._active_popover = pop
        pop.popup_near(anchor_widget)

    def handle_logout(self):
        self.save_profile()
        self.shutdown_ws()
        self.logged_out.emit()


# ---------- Splash / Auto-Login Screen ----------

class SplashScreen(GlowBackground):
    def __init__(self, username="Connecting..."):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(14)

        logo_tile = QLabel()
        logo_tile.setFixedSize(76, 76)
        logo_tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_tile.setPixmap(make_vector_icon("logo", size=42).pixmap(42, 42))
        logo_tile.setStyleSheet(
            f"background-color: {ACCENT_SUBTLE}; border: 1px solid rgba(94, 106, 210, 0.40); border-radius: 22px;"
        )
        logo_row = QHBoxLayout()
        logo_row.addStretch()
        logo_row.addWidget(logo_tile)
        logo_row.addStretch()

        title = make_label("MultiChat", TEXT_PRIMARY, weight=800, size=26)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        spin_row = QHBoxLayout()
        spin_row.addStretch()
        spin_row.addWidget(Spinner(40))
        spin_row.addStretch()

        self.sub = make_label(f"Signing in as @{username}", TEXT_SECONDARY, size=13)
        self.sub.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.hint = make_label("", TEXT_MUTED, size=12)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.setWordWrap(True)

        layout.addLayout(logo_row)
        layout.addWidget(title)
        layout.addSpacing(10)
        layout.addLayout(spin_row)
        layout.addSpacing(4)
        layout.addWidget(self.sub)
        layout.addWidget(self.hint)

        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.timeout.connect(
            lambda: self.hint.setText("The server is waking up. This can take up to a minute on the first start.")
        )
        self._hint_timer.start(6000)


# ---------- Main Application Window ----------

class MainWindow(QStackedWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MultiChat")
        self.setWindowIcon(make_vector_icon("logo", size=24))

        self.settings = load_json(SETTINGS_FILE, {})
        if not isinstance(self.settings, dict):
            self.settings = {}
        self.session = load_json(SESSION_FILE, {})
        if not isinstance(self.session, dict):
            self.session = {}

        width = size_setting(self.settings, "width", 1120)
        height = size_setting(self.settings, "height", 740)
        self.resize(width, height)
        self.setMinimumSize(460, 520)

        self.landing = LandingPage()
        self.landing.open_auth.connect(self.open_auth_dialog)
        self.addWidget(self.landing)

        self.dashboard = None
        self._auto_worker = None
        self._active_auth_dialog = None

        saved_user = self.session.get("username") if isinstance(self.session.get("username"), str) else ""
        saved_token = self.session.get("token") if isinstance(self.session.get("token"), str) else ""
        saved_pw = self.session.get("password") if isinstance(self.session.get("password"), str) else ""

        if saved_user and (saved_token or saved_pw):
            self.splash = SplashScreen(saved_user)
            self.addWidget(self.splash)
            self.setCurrentWidget(self.splash)
            self._auto_worker = AutoLoginWorker(saved_user, token=saved_token, password=saved_pw)
            self._auto_worker.success.connect(self._on_auto_login_success)
            self._auto_worker.failed.connect(self._on_auto_login_failed)
            self._auto_worker.start()
        else:
            self.splash = None
            self.setCurrentWidget(self.landing)
            QTimer.singleShot(0, lambda: fade_in_widget(self.landing, 520))

    def _clear_splash(self):
        if self.splash is not None:
            self.removeWidget(self.splash)
            self.splash.deleteLater()
            self.splash = None

    def _on_auto_login_success(self, username, ws, token):
        self._auto_worker = None
        self._clear_splash()
        self.on_authenticated(username, ws, token=token)

    def _on_auto_login_failed(self, _reason):
        self._auto_worker = None
        self._clear_splash()
        self.setCurrentWidget(self.landing)
        fade_in_widget(self.landing, 420)

    def open_auth_dialog(self, mode):
        if self._active_auth_dialog is not None:
            try:
                self._active_auth_dialog.raise_()
                self._active_auth_dialog.activateWindow()
                return
            except RuntimeError:
                self._active_auth_dialog = None

        last_user = self.session.get("username") if isinstance(self.session.get("username"), str) else ""
        dlg = AuthDialog(initial_mode=mode, saved_name=last_user, parent=self)
        dlg.authenticated.connect(self.on_authenticated)
        self._active_auth_dialog = dlg
        try:
            dlg.exec()
        finally:
            self._active_auth_dialog = None

    def on_authenticated(self, username, ws, token="", password=""):
        self._clear_splash()
        global API_TOKEN
        API_TOKEN = token or API_TOKEN
        self.session["username"] = username
        if token:
            self.session["token"] = token
        if password:
            self.session["password"] = password
        try:
            save_json(SESSION_FILE, self.session)
        except OSError:
            pass

        if self.dashboard is not None:
            self.removeWidget(self.dashboard)
            self.dashboard.deleteLater()
            self.dashboard = None

        self.dashboard = DashboardPage(username, ws)
        self.dashboard.ws_token = token or ""
        self.dashboard.ws_password = str(self.session.get("password") or "")
        self.dashboard.logged_out.connect(self.on_logged_out)
        self.addWidget(self.dashboard)
        self.setCurrentWidget(self.dashboard)
        fade_in_widget(self.dashboard, 480)
        self.setWindowTitle(f"MultiChat — {username}")

    def on_logged_out(self):
        self.session.pop("token", None)
        self.session.pop("password", None)
        try:
            save_json(SESSION_FILE, self.session)
        except OSError:
            pass
        if self.dashboard is not None:
            self.removeWidget(self.dashboard)
            self.dashboard.deleteLater()
            self.dashboard = None
        self.setWindowTitle("MultiChat")
        self.setCurrentWidget(self.landing)
        fade_in_widget(self.landing, 420)

    def save_window_size(self):
        if not self.isMaximized() and not self.isFullScreen():
            self.settings["width"] = self.width()
            self.settings["height"] = self.height()
            try:
                save_json(SETTINGS_FILE, self.settings)
            except OSError:
                pass

    def closeEvent(self, event):
        if self._auto_worker is not None and self._auto_worker.isRunning():
            self._auto_worker.wait(1500)
        self.save_window_size()
        if self.dashboard is not None:
            self.dashboard.save_profile()
            self.dashboard.shutdown_ws()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setPalette(make_dark_palette())
    app.setStyleSheet(GLOBAL_STYLESHEET)

    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
