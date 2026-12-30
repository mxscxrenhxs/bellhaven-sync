"""scan() finds problems and saves them. approve() is the only code in this project that writes to the CRM."""
import json

from .crm import CrmError
from .match import Matcher, owes
from .scrape import scrape
from .store import now, revision


MAYBE = "?"   # a create was sent and we haven't heard back


def settle(store, accounts):
    """An approved write can land and only its confirmation get lost. If the CRM already shows it, record it as applied."""
    live = {a["account_id"]: a for a in accounts}
    for row in store.rows("pending"):
        if row["error"] and row["created_id"] != MAYBE:
            steps = json.loads(row["payload"])["steps"]
            if all(landed(live.get(s.get("account_id") or row["created_id"]), s, row["created_id"]) for s in steps):
                store.set(row["key"], status="applied", decided_at=now(), error="")


def landed(live, step, created=""):
    if not live or (not created and "NEW" in step["set"].values()):
        return False
    return all(live.get(k) == (created if v == "NEW" else v) for k, v in step["set"].items())


def scan(base, crm, store):
    site = scrape(base)
    if not site["communities"]:
        raise SystemExit("The website returned no communities, so nothing was changed. %s" % " ".join(site["warnings"]))
    accounts = crm.accounts()
    settle(store, accounts)
    proposals, confirmed = Matcher(site, accounts, crm.contacts(), store.refused_edits()).run()
    counts = store.record_scan(proposals, confirmed, site, len(accounts))
    return dict(counts, communities=len(site["communities"]), accounts=len(accounts), confirmed=len(confirmed),
                pending=len(store.rows("pending")), warnings=site["warnings"])


def check(crm, step, created):
    """Look at the live account right before writing. Refuse if it moved since the scan, or if the SOP forbids it."""
    live = crm.get(step["account_id"])
    if landed(live, step, created):
        return False   # an earlier try already landed and only its confirmation was lost
    changed = [k for k, v in step["before"].items() if live.get(k) != v]
    if changed:
        raise CrmError("%s changed in the CRM since the scan (%s). Scan again before deciding." % (step["name"], ", ".join(changed)))
    if step["set"].get("parent_id", live["parent_id"]) != live["parent_id"] and owes(live):
        raise CrmError("Blocked by the billing rule: %s has revenue history and money owed, so its parent can't change." % step["name"])
    return True


def verify(crm, account_id, wanted):
    live = crm.get(account_id)
    wrong = [k for k, v in wanted.items() if live.get(k) != v]
    if wrong:
        raise CrmError("The CRM accepted the write, but these fields didn't stick: %s" % ", ".join(wrong))


def find_existing(crm, wanted):
    """If an earlier create reached the CRM but the answer got lost, use that account and don't make a second one."""
    for a in crm.accounts():
        if all(a[k] == wanted[k] for k in ("name", "parent_id", "billing_street", "billing_zip")):
            return a["account_id"]


def approve(crm, store, key, seen=None):
    """seen: fingerprint of the card the reviewer clicked. If a newer scan changed it, they get to look again first."""
    with store.lock:   # one write at a time, so a double click can't apply twice
        row = store.get(key)
        if row is None or row["status"] != "pending":
            return "This one was already decided."
        if seen is not None and seen != revision(row):
            return "This card changed since you opened it. Nothing was written. Read the new version below, then decide."
        payload = json.loads(row["payload"])
        steps, needs, created = payload["steps"], payload["needs"], row["created_id"].replace(MAYBE, "")
        try:
            if needs and crm.get(needs["account_id"])["parent_id"] != needs["parent_id"]:
                raise CrmError("Approve the move for %s first. This one points to it." % needs["name"])
            todo = [s for s in steps if s["op"] == "create" or check(crm, s, created)]
            for step in todo:
                if step["op"] == "create":
                    created = created or find_existing(crm, step["set"])
                    if not created:
                        store.set(key, created_id=MAYBE)   # saved first, in case the answer never comes back
                        created = crm.create(step["set"])["account_id"]
                    store.set(key, created_id=created)
                    verify(crm, created, step["set"])
                else:
                    wanted = {k: created if v == "NEW" else v for k, v in step["set"].items()}
                    crm.update(step["account_id"], wanted)
                    verify(crm, step["account_id"], wanted)
        except (CrmError, KeyError) as e:
            store.set(key, error=str(e))
            return "Not applied. %s" % e
        store.set(key, status="applied", decided_at=now(), error="")
        return ""


def reject(store, key, reason=""):
    with store.lock:
        row = store.get(key)
        if row is None or row["status"] != "pending":
            return "This one was already decided."
        if row["created_id"]:
            return "This change is half done: a new account was sent to the CRM. Approve it again to finish it."
        store.set(key, status="rejected", decided_at=now(), reason=reason.strip()[:500], error="")
        return ""
