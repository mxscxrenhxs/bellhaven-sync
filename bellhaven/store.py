"""Remembers every proposal and decision in one SQLite file, so a re-run never asks the same thing twice.

  pending    waiting for a person
  applied    approved, written to the CRM and read back
  rejected   a person said no
  withdrawn  was pending, but the latest scan no longer finds the problem
"""
import hashlib
import json
import os
import sqlite3
import threading
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
  key TEXT PRIMARY KEY, kind TEXT, title TEXT, payload TEXT, status TEXT, first_seen TEXT, last_seen TEXT,
  decided_at TEXT, reason TEXT DEFAULT '', error TEXT DEFAULT '', created_id TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS scans (
  id INTEGER PRIMARY KEY, at TEXT, communities INTEGER, accounts INTEGER, new INTEGER, already_decided INTEGER,
  withdrawn INTEGER, warnings TEXT, confirmed TEXT);
"""


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def revision(row):
    """Fingerprint of exactly what the reviewer is looking at."""
    return hashlib.sha256(row["payload"].encode()).hexdigest()[:16]


class Store:
    def __init__(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.lock = threading.RLock()

    def record_scan(self, proposals, confirmed, site, account_count):
        counts, seen, at = {"new": 0, "already_decided": 0}, set(), now()
        with self.lock, self.db:
            for p in proposals:
                seen.add(p["key"])
                row = self.get(p["key"])
                if row is None and p["refused"]:   # every edit in it was already rejected, just grouped differently
                    counts["already_decided"] += 1
                elif row is None:
                    self.db.execute("INSERT INTO proposals (key, kind, title, payload, status, first_seen, last_seen) VALUES (?,?,?,?,?,?,?)",
                                    (p["key"], p["kind"], p["title"], json.dumps(p), "pending", at, at))
                    counts["new"] += 1
                elif row["status"] in ("applied", "rejected"):
                    self.db.execute("UPDATE proposals SET last_seen=? WHERE key=?", (at, p["key"]))
                    counts["already_decided"] += 1
                else:
                    self.db.execute("UPDATE proposals SET title=?, payload=?, status='pending', last_seen=?, error='' WHERE key=?",
                                    (p["title"], json.dumps(p), at, p["key"]))
            gone = [r["key"] for r in self.rows("pending") if r["key"] not in seen]
            self.db.executemany("UPDATE proposals SET status='withdrawn' WHERE key=?", [(k,) for k in gone])
            self.db.execute("INSERT INTO scans (at, communities, accounts, new, already_decided, withdrawn, warnings, confirmed) VALUES (?,?,?,?,?,?,?,?)",
                            (at, len(site["communities"]), account_count, counts["new"], counts["already_decided"], len(gone),
                             json.dumps(site["warnings"]), json.dumps(confirmed)))
        return dict(counts, withdrawn=len(gone))

    def get(self, key):
        with self.lock:
            return self.db.execute("SELECT * FROM proposals WHERE key=?", (key,)).fetchone()

    def rows(self, status):
        with self.lock:
            order = "decided_at DESC" if status in ("applied", "rejected") else "kind, title"
            return self.db.execute("SELECT * FROM proposals WHERE status=? ORDER BY " + order, (status,)).fetchall()

    def set(self, key, **values):
        with self.lock, self.db:
            self.db.execute("UPDATE proposals SET %s WHERE key=?" % ", ".join(k + "=?" for k in values), (*values.values(), key))

    def refused_edits(self):
        """Every single field edit a person rejected, so it never comes back bundled with something else."""
        out = set()
        for row in self.rows("rejected"):
            for s in json.loads(row["payload"])["steps"]:
                if s["op"] == "update":
                    out |= {(s["account_id"], k, v) for k, v in s["set"].items() if k != "note"}
        return out

    def last_scan(self):
        with self.lock:
            return self.db.execute("SELECT * FROM scans ORDER BY id DESC LIMIT 1").fetchone()
