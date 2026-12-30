#!/usr/bin/env python3
"""Bellhaven CRM sync.

  python3 run.py scan       read the website and CRM, save proposals (never writes to the CRM)
  python3 run.py review     open the review app at http://localhost:8767
  python3 run.py practice   same app on a local practice copy at http://localhost:8766
  python3 run.py status     what is waiting and what was decided
"""
import os
import sys

from bellhaven.app import App, serve
from bellhaven.config import ROOT, load_env
from bellhaven.crm import Crm, CrmError
from bellhaven.pipeline import scan
from bellhaven.practice import TOKEN, PracticeServer
from bellhaven.store import Store


def report(r):
    print("Read %(communities)d communities and %(accounts)d CRM accounts. %(confirmed)d already correct." % r)
    print("%(new)d new, %(already_decided)d already decided and skipped, %(withdrawn)d withdrawn, %(pending)d waiting for review." % r)
    for w in r["warnings"]:
        print("WARNING: " + w)


def open_app(base, crm, store, port, practice=False):
    server = serve(App(base, crm, store, practice), port)
    print("Review app: http://localhost:%d  (Ctrl+C to stop)" % port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


def main():
    cmd = sys.argv[1] if len(sys.argv) == 2 else ""
    if cmd == "practice":
        path = os.path.join(ROOT, "data", "practice.db")
        if os.path.exists(path):
            os.remove(path)   # every practice run starts fresh
        fake, store = PracticeServer(), Store(path)
        crm = Crm(fake.base, TOKEN)
        report(scan(fake.base, crm, store))
        return open_app(fake.base, crm, store, 8766, practice=True)
    if cmd not in ("scan", "review", "status"):
        raise SystemExit(__doc__)
    base, token = load_env()
    crm, store = Crm(base, token), Store(os.path.join(ROOT, "data", "sync.db"))
    if cmd == "scan":
        report(scan(base, crm, store))
    elif cmd == "status":
        for status in ("pending", "applied", "rejected", "withdrawn"):
            rows = store.rows(status)
            print("\n%s: %d" % (status.upper(), len(rows)))
            for r in rows:
                print("  [%s] %s" % (r["kind"], r["title"]))
    else:
        open_app(base, crm, store, 8767)


if __name__ == "__main__":
    try:
        main()
    except CrmError as e:
        raise SystemExit(str(e))
