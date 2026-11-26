"""Manage hacktor accounts from the server shell (there is no web sign-up).

    python -m hacktor.users add rayhan        # prompts for a password
    python -m hacktor.users passwd rayhan     # change password, logs out all sessions
    python -m hacktor.users list
    python -m hacktor.users remove rayhan
"""
from __future__ import annotations

import argparse
import getpass
import sys
from datetime import datetime

from . import auth, db


def _ask() -> str:
    while True:
        pw = getpass.getpass("New password: ")
        err = auth.check_strength(pw)
        if err:
            print(f"  {err}")
            continue
        if getpass.getpass("Repeat password: ") != pw:
            print("  passwords do not match")
            continue
        return pw


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m hacktor.users")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("add", "passwd", "remove"):
        sub.add_parser(c).add_argument("username")
    sub.add_parser("list")
    a = ap.parse_args()

    db.init()
    auth.init()
    if a.cmd == "list":
        for u in db.rows("SELECT username, created_at, last_login FROM users ORDER BY id"):
            last = datetime.fromtimestamp(u["last_login"]).isoformat(" ", "minutes") if u["last_login"] else "never"
            print(f"{u['username']:<20} last login: {last}")
        return
    if a.cmd == "remove":
        u = db.row("SELECT id FROM users WHERE username=?", (a.username,))
        if not u:
            sys.exit(f"no such user: {a.username}")
        db.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
        db.execute("DELETE FROM users WHERE id=?", (u["id"],))
        print(f"removed {a.username}")
        return
    exists = db.row("SELECT id FROM users WHERE username=?", (a.username,))
    if a.cmd == "add" and exists:
        sys.exit(f"{a.username} already exists; use `passwd` to change the password")
    if a.cmd == "passwd" and not exists:
        sys.exit(f"no such user: {a.username}")
    auth.set_password(a.username, _ask(), create=a.cmd == "add")
    print(f"{'created' if a.cmd == 'add' else 'updated'} {a.username}"
          + ("" if a.cmd == "add" else " (all existing sessions were logged out)"))


if __name__ == "__main__":
    main()
