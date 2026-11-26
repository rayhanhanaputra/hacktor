"""Auth / API access-control test (FastAPI TestClient, temp data dir). Run via run_all.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient  # noqa: E402

from hacktor import api, auth, db  # noqa: E402

H = {"x-requested-with": "hacktor"}
PW = "test-only-Passw0rd-1"
FAILED = []


def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        FAILED.append(m)


db.init()
auth.init()
auth.set_password("rayhan", PW, create=True)
with TestClient(api.app) as c:
    ok(c.get("/api/runs").status_code == 401, "API requires login")
    ok(c.get("/api/findings/1/report").status_code == 401, "report export requires login")
    ok(c.post("/api/auth/login", json={"username": "rayhan", "password": PW}).status_code == 403, "CSRF header required")
    ok(c.post("/api/auth/login", json={"username": "rayhan", "password": "wrong"}, headers=H).status_code == 401, "wrong password rejected")
    ok(c.post("/api/auth/login", json={"username": "ghost", "password": "x"}, headers=H).status_code == 401, "unknown user rejected")
    r = c.post("/api/auth/login", json={"username": "RAYHAN", "password": PW}, headers=H)
    ok(r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower(), "login sets an HttpOnly cookie")
    ok(c.get("/api/runs").status_code == 200, "API works when logged in")
    ok(c.post("/api/runs", json={"repo_url": "https://github.com/a/b"}).status_code == 403, "state change without CSRF header blocked")
    ok(c.post("/api/auth/password", json={"current": PW, "new": "short"}, headers=H).status_code == 400, "weak password refused")
    ok(c.post("/api/auth/logout", headers=H).status_code == 200 and c.get("/api/runs").status_code == 401, "logout ends the session")
    for _ in range(9):
        c.post("/api/auth/login", json={"username": "rayhan", "password": "bad"}, headers=H)
    ok(c.post("/api/auth/login", json={"username": "rayhan", "password": PW}, headers=H).status_code == 429, "brute force throttled")
    ok(all(len(x["token_hash"]) == 64 for x in db.rows("SELECT token_hash FROM sessions")), "only session hashes stored")
sys.exit(1 if FAILED else 0)
