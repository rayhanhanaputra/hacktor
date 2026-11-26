"""Authentication for a hosted hacktor instance.

* Accounts are created from the server's shell only (`python -m hacktor.users add rayhan`);
  there is no public sign-up.
* Passwords: scrypt (N=2^15, r=8, p=1) with a per-user random salt.
* Sessions: random 256-bit token in an HttpOnly, SameSite=Lax cookie; only its
  SHA-256 is stored, so a leaked database does not leak live sessions.
* CSRF: state-changing /api requests must carry `X-Requested-With: hacktor`. A
  cross-site page cannot set that header without a CORS preflight, which we refuse.
* Brute force: failed logins are throttled per client address (8 per 15 min). The
  per-username limit is much higher (60 per 15 min) so a stranger can't lock the owner
  out by typing wrong passwords; scrypt + a 12-character minimum make that rate useless.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import defaultdict, deque

from . import db

COOKIE = "hacktor_session"
SESSION_TTL_S = int(os.environ.get("HACKTOR_SESSION_DAYS", "7")) * 86400
MIN_PASSWORD = 12
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "hacktor"

_SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024, "dklen": 32}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pw_hash TEXT NOT NULL,
    created_at REAL NOT NULL,
    last_login REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    last_seen REAL NOT NULL,
    ip TEXT, user_agent TEXT
);
"""


def init() -> None:
    with db.conn() as c:
        c.executescript(SCHEMA)
        c.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
    _bootstrap_from_env()


def secure_cookies() -> bool:
    v = os.environ.get("HACKTOR_SECURE_COOKIES")
    if v is not None:
        return v == "1"
    return os.environ.get("HACKTOR_PUBLIC_URL", "").startswith("https://")


# ------------------------------------------------------------------ passwords
def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, **_SCRYPT)
    return "scrypt${}${}${}${}${}".format(
        _SCRYPT["n"], _SCRYPT["r"], _SCRYPT["p"],
        base64.b64encode(salt).decode(), base64.b64encode(dk).decode())


def verify_password(pw: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt_b64), n=int(n), r=int(r), p=int(p),
                            maxmem=_SCRYPT["maxmem"], dklen=len(base64.b64decode(dk_b64)))
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except Exception:
        return False


_DUMMY_HASH = None


def _dummy_verify(pw: str) -> None:
    """Spend the same time on unknown usernames so timing doesn't reveal which exist."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_hex(8))
    verify_password(pw, _DUMMY_HASH)


def check_strength(pw: str) -> str | None:
    if len(pw) < MIN_PASSWORD:
        return f"password must be at least {MIN_PASSWORD} characters"
    if len(set(pw)) < 6:
        return "password is too repetitive"
    return None


# ------------------------------------------------------------------ users
def user_count() -> int:
    return db.row("SELECT COUNT(*) n FROM users")["n"]


def set_password(username: str, pw: str, create: bool) -> None:
    err = check_strength(pw)
    if err:
        raise ValueError(err)
    h = hash_password(pw)
    existing = db.row("SELECT id FROM users WHERE username=?", (username,))
    if existing:
        db.execute("UPDATE users SET pw_hash=? WHERE id=?", (h, existing["id"]))
        db.execute("DELETE FROM sessions WHERE user_id=?", (existing["id"],))  # log out everywhere
    elif create:
        db.execute("INSERT INTO users(username, pw_hash, created_at) VALUES (?,?,?)", (username, h, time.time()))
    else:
        raise ValueError(f"no such user: {username}")


def _bootstrap_from_env() -> None:
    """For container/PaaS hosting: create the first account from env vars once."""
    u, pw = os.environ.get("HACKTOR_ADMIN_USER"), os.environ.get("HACKTOR_ADMIN_PASSWORD")
    if u and pw and not db.row("SELECT id FROM users WHERE username=?", (u,)):
        set_password(u, pw, create=True)


# ------------------------------------------------------------------ throttling
_fail: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()
WINDOW_S = 15 * 60
MAX_FAILS = {"ip": 8, "user": 60}


def throttled(*keys: str) -> int:
    """Seconds to wait if any key ('ip:...' / 'user:...') has too many recent failures, else 0."""
    now = time.time()
    with _lock:
        wait = 0
        for k in keys:
            q = _fail[k]
            while q and q[0] < now - WINDOW_S:
                q.popleft()
            if len(q) >= MAX_FAILS.get(k.split(":", 1)[0], 8):
                wait = max(wait, int(q[-MAX_FAILS.get(k.split(":", 1)[0], 8)] + WINDOW_S - now) + 1)
            if not q:
                _fail.pop(k, None)
        return wait


def record_failure(*keys: str) -> None:
    with _lock:
        for k in keys:
            _fail[k].append(time.time())


def clear_failures(*keys: str) -> None:
    with _lock:
        for k in keys:
            _fail.pop(k, None)


# ------------------------------------------------------------------ sessions
def _th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def login(username: str, pw: str, ip: str | None, ua: str | None) -> tuple[str, dict] | None:
    u = db.row("SELECT * FROM users WHERE username=?", (username,))
    if not u:
        _dummy_verify(pw)
        return None
    if not verify_password(pw, u["pw_hash"]):
        return None
    token = secrets.token_urlsafe(32)
    now = time.time()
    db.execute("INSERT INTO sessions(token_hash, user_id, created_at, expires_at, last_seen, ip, user_agent) VALUES (?,?,?,?,?,?,?)",
               (_th(token), u["id"], now, now + SESSION_TTL_S, now, ip, (ua or "")[:300]))
    db.execute("UPDATE users SET last_login=? WHERE id=?", (now, u["id"]))
    return token, {"id": u["id"], "username": u["username"]}


def session_user(token: str | None) -> dict | None:
    if not token:
        return None
    r = db.row("SELECT u.id, u.username, s.expires_at, s.last_seen FROM sessions s JOIN users u ON u.id=s.user_id "
               "WHERE s.token_hash=?", (_th(token),))
    if not r or r["expires_at"] < time.time():
        return None
    if time.time() - r["last_seen"] > 300:
        db.execute("UPDATE sessions SET last_seen=? WHERE token_hash=?", (time.time(), _th(token)))
    return {"id": r["id"], "username": r["username"]}


def logout(token: str | None) -> None:
    if token:
        db.execute("DELETE FROM sessions WHERE token_hash=?", (_th(token),))
