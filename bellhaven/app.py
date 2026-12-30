"""The review page. Runs on this computer only. Every change needs its own click."""
import json
import os
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from .config import PARENT_NAME
from .pipeline import approve, reject, scan
from .store import revision

# Order the reviewer should work in: simple fixes first, then ownership, then anything needing judgment.
KINDS = ["Wrong parent", "Change of ownership", "Duplicate", "New account", "Outdated details", "Not on website", "Optional name tidy"]
LABELS = {"parent_id": "Parent", "name": "Name", "billing_street": "Street", "billing_city": "City", "billing_state": "State",
          "billing_zip": "Zip", "care_type": "Care type", "status": "Status", "phone": "Phone", "note": "Note",
          "duplicate_of_account": "Duplicate of", "chow_current_account": "Change of ownership link"}

STATIC = {"app.css": "text/css; charset=utf-8", "app.js": "text/javascript; charset=utf-8", "lora.woff2": "font/woff2", "work-sans.woff2": "font/woff2"}


def ordered(rows):
    return sorted(rows, key=lambda r: (KINDS.index(r["kind"]), r["title"]))


def sentence(text):
    return text[:1].upper() + text[1:]


class App:
    def __init__(self, base, crm, store, practice=False):
        self.base, self.crm, self.store, self.practice = base, crm, store, practice
        self.names, self.accounts = {}, {}

    def crm_url(self, account_id):
        return "%s/crm/%s/accounts/%s" % (self.base, self.crm.token, account_id)

    def load_names(self):
        """Show 'Bellhaven Senior Living' where the CRM stores an id."""
        self.accounts = {a["account_id"]: a for a in self.crm.accounts()}
        self.names = {k: a["name"].replace(" (Parent Account)", "") for k, a in self.accounts.items()}

    def value(self, v):
        if v == "NEW":
            return "the new account created above"
        if v in self.names:
            return '%s <span class="id">%s</span>' % (escape(self.names[v]), escape(v))
        return escape(str(v)) if v else "blank"

    # ---- pieces ---------------------------------------------------------------------------------

    def changes(self, step):
        create = step["op"] == "create"
        rows = "".join('<tr><td>%s</td><td><span class="new">%s</span>%s</td></tr>' % (
            LABELS[k], self.value(v), '<span class="old">was %s</span>' % escape(self.names.get(step["before"][k], str(step["before"][k]))) if not create and step["before"].get(k) else "")
            for k, v in step["set"].items())
        head = "Creates a new account" if create else 'Updates %s <span class="id">%s</span>' % (escape(step["name"]), step["account_id"])
        return "<h2>%s</h2><table>%s</table>" % (head, rows)

    def evidence(self, items, left, right):
        mark = {True: ("", "Same"), False: (" no", "Different"), "wording": ("", "Reworded"), None: ("", "")}
        rows = "".join('<tr><td>%s</td><td>%s</td><td>%s</td><td class="result%s">%s</td></tr>' % (escape(a), escape(b), escape(c), *mark[ok]) for a, b, c, ok in items)
        return '<h2>Evidence</h2><div class="scroll"><table><tr><th></th><th>%s</th><th>%s</th><th></th></tr>%s</table></div>' % (left, right, rows)

    def picture(self, p, status):
        """Draw what an approval does: which parent the account sits under now, and where it ends up. app.css moves the pieces."""
        step, kind, old = p["steps"][0], p["kind"], self.accounts.get(p["account_id"], {})
        made = step["set"] if step["op"] == "create" else {}

        def tile(name, note, look="", then=""):
            text = "<div%s>%s<small>%s</small></div>"
            words = text % (' class="was"' if then else "", escape(name), escape(note)) + (text % (' class="becomes"', escape(then), escape(note)) if then else "")
            return '<div class="tile %s"%s>%s</div>' % (look, ' aria-hidden="true"' if look == "copy mover" else "", words)

        def lane(head, note, inside, home=False):
            return '<div class="lane%s"><header>%s<small>%s</small></header><div class="spot">%s</div></div>' % (" home" if home else "", escape(head), escape(note), inside)

        def place(a):
            return ", ".join(x for x in (a.get("billing_street"), a.get("billing_city")) if x)

        def parent(account_id):
            return self.names.get(account_id) or "No parent"

        # What the two sides are called while waiting, once approved, and once rejected.
        was, will = {"applied": ("before", "now"), "rejected": ("now", "proposed")}.get(status, ("now", "after you approve"))
        slot, joint = '<div class="slot"></div>', ""   # no joint means the left side points into the right one
        link = '<div class="link"></div>'
        if kind == "Wrong parent":
            now, name = step["before"].get("parent_id"), step["before"].get("name") or step["name"]
            left = lane(parent(now), "Parent " + was, slot + tile(name, place(old), "mover", step["set"].get("name", "")))
            right = lane(PARENT_NAME, "Parent " + will, slot, True)
        elif kind == "Change of ownership":
            linked = self.accounts.get(p["steps"][-1]["set"].get("chow_current_account"), {})
            new = tile(made["name"], "New account", "born") if made else tile(linked.get("name", "Existing account"), "Already in the CRM")
            now, after = parent(old.get("parent_id")), PARENT_NAME if made else parent(linked.get("parent_id"))
            left = lane(now, "Parent stays the same", tile(old.get("name", p["title"]), "Keeps its billing history"), now == PARENT_NAME)
            right, joint = lane(after, "Current owner", (slot if made else "") + new, after == PARENT_NAME), link
        elif kind == "Duplicate":
            keep = self.accounts.get(step["set"]["duplicate_of_account"], {})
            left = lane("Keep this one", "Stays as it is", tile(keep.get("name", "Account to keep"), place(keep)), True)
            right, joint = lane("Close this copy", {"applied": "Now inactive", "rejected": "Left as it was"}.get(status, "Becomes inactive"), tile(step["name"], place(old), "closing")), link
        elif kind == "New account":
            left = lane("Bellhaven website", "Listed here", tile(made["name"], place(made)) + tile(made["name"], place(made), "copy mover"))
            right = lane(PARENT_NAME, "New account in the CRM", slot, True)
        else:
            field = next(k for k in step["set"] if k != "note")
            before, after = step["before"].get(field) or "Blank", step["set"][field]
            left = lane("%s %s" % (LABELS[field], was), "In the CRM", tile(before, "" if field == "name" else step["name"]))
            right = lane("%s %s" % (LABELS[field], will), "In the CRM" if status == "applied" else "From the review" if kind == "Not on website" else "From the website", slot + tile(after, "" if field == "name" else step["name"], "born"), kind != "Not on website")
        return '<div class="map%s%s">%s%s%s</div>' % ("" if joint else " moves", " done" if status == "applied" else "", left, joint, right)

    def card(self, row, pending):
        p, key = json.loads(row["payload"]), escape(row["key"], quote=True)
        links = ""
        if p["url"]:
            links += '<a href="%s" target="_blank">Website page</a>' % escape(p["url"], quote=True)
        for label, acct in (("CRM account", p["account_id"]), ("New CRM account", row["created_id"])):
            if acct and acct != "?":
                links += '<a href="%s" target="_blank">%s</a>' % (escape(self.crm_url(acct), quote=True), label)
        name, _, does = p["title"].partition(": ")
        # Only say something about confidence when the reviewer should slow down.
        check = "" if p["confidence"] == "High" else ' <span class="check">%s.</span>' % escape(p["confidence"])
        out = '<div class="top"><h1>%s</h1><div class="links">%s</div></div><p class="does">%s</p><p>%s%s</p>' % (
            escape(name), links, escape(sentence(does)), escape(p["why"]), check)
        out += self.picture(p, row["status"])
        if p["kind"] == "Change of ownership":
            out += '<p class="rule"><b>Billing rule:</b> it has revenue history and still owes money, so the old account keeps its parent. %s</p>' % (
                "The new account carries on under Bellhaven." if len(p["steps"]) > 1 else "The new owner's account already exists, so this only adds the link.")
        sides = ("Account to keep", "Copy to close") if p["kind"] == "Duplicate" else ("Website", "CRM account")
        out += '<div class="facts"><section class="evidence">%s</section><section class="writes">%s</section></div>' % (
            self.evidence(p["evidence"], *sides), "".join(self.changes(s) for s in p["steps"]))
        if pending:
            hidden = '<input type="hidden" name="key" value="%s"><input type="hidden" name="seen" value="%s">' % (key, revision(row))
            act = ('<div class="act"><form method="post" action="/approve">%s<button class="yes-btn"><span class="plain">Approve</span><span class="held">Hold to approve</span>'
                   '<span class="rest"> and write</span></button></form>'
                   '<form method="post" action="/reject">%s<input type="text" name="reason" placeholder="Reason (optional)" aria-label="Reason for rejecting">'
                   '<button class="no-btn">Reject</button></form><div class="hint" role="status">Nothing changes in the CRM until you approve.</div></div>' % (hidden, hidden))
            if row["error"]:
                out = '<p class="check" style="margin-bottom:12px">%s</p>' % escape(row["error"]) + out
        else:
            verdict = "Approved, written and read back" if row["status"] == "applied" else "Rejected"
            out += '<p class="verdict"><b>%s</b> on %s%s</p>' % (verdict, row["decided_at"][:16], ". Reason: " + escape(row["reason"]) if row["reason"] else "")
            act = ""
        return '<main class="page">%s</main>%s' % (out, act)

    # ---- page -----------------------------------------------------------------------------------

    def link(self, tab, row):
        return "/?tab=%s&amp;key=%s" % (tab, quote(row["key"], safe=""))

    def page(self, tab="review", kind="", flash="", bad=False, done="", key=""):
        pending, applied, rejected = (self.store.rows(s) for s in ("pending", "applied", "rejected"))
        last = self.store.last_scan()
        confirmed = json.loads(last["confirmed"]) if last else []
        tabs = [("review", "To review", len(pending)), ("applied", "Approved", len(applied)), ("rejected", "Rejected", len(rejected)),
                ("confirmed", "Already correct", len(confirmed))]
        total = len(pending) + len(applied) + len(rejected)
        notes = "".join('<div class="flash bad">%s</div>' % escape(w) for w in json.loads(last["warnings"])) if last else ""
        if flash:
            link = '<a class="button" href="%s" target="_blank">See it in the CRM</a>' % escape(self.crm_url(done), quote=True) if done else ""
            notes += '<div class="flash%s" role="status"><span>%s</span>%s</div>' % (" bad" if bad else "", escape(flash), link)
        kinds = walk = ""
        if tab == "confirmed":
            rows = "".join('<tr><td><a href="%s" target="_blank">%s</a></td><td>%s</td></tr>' % (
                escape(self.crm_url(c["account_id"]), quote=True), escape(c["name"]),
                "Website and CRM differ on " + escape(" and ".join(c["differs"]).lower()) if c["differs"] else '<span class="id">Everything matches</span>')
                for c in confirmed)
            main = ('<main class="page"><h1>Already correct</h1><p class="does">Right account, right parent, right name</p><p>No change needed. Phone and administrator '
                    'differences are listed for information only, because the CRM may hold a direct line.</p><table class="plain-list">%s</table></main>' % rows)
        else:
            rows = ordered({"applied": applied, "rejected": rejected}.get(tab, pending))
            # Show the finding asked for. If it's gone, show the first of its kind, then the first of all.
            now = next((r for r in rows if r["key"] == key), None) or next((r for r in rows if r["kind"] == kind), None) or (rows[0] if rows else None)
            for k in KINDS:
                group = [r for r in rows if r["kind"] == k]
                if not group:
                    continue
                on = k == now["kind"]
                kinds += '<a class="group%s" href="/?tab=%s&amp;kind=%s">%s <span>%d</span></a>' % (" on" if on else "", tab, quote(k), k, len(group))
                if on:
                    kinds += "<ul>%s</ul>" % "".join('<li><a href="%s"%s</a></li>' % (
                        self.link(tab, r), (' class="on" aria-current="true"><i class="mark"></i><span class="t">%s</span>' if r is now else ">%s") % escape(r["title"].split(":")[0])) for r in group)
            if now:
                i = rows.index(now)
                walk = '<nav class="walk" aria-label="Findings">%s%s<span>%d of %d</span></nav>' % (
                    '<a rel="prev" href="%s"><kbd>←</kbd>Previous</a>' % self.link(tab, rows[i - 1]) if i else "",
                    '<a rel="next" href="%s">Next<kbd>→</kbd></a>' % self.link(tab, rows[i + 1]) if i + 1 < len(rows) else "", i + 1, len(rows))
                main = self.card(now, tab == "review")
            else:
                main = '<main class="page empty"><h1>%s</h1><p>%s</p></main>' % (
                    ("Nothing waiting for you", "New findings from the next scan will show up here.") if tab == "review" else ("Nothing here yet", "Decisions you make will be listed here."))
        menu = "".join('<a class="tab%s" href="/?tab=%s" aria-label="%s %d"%s>%s</a>%s' % (
            " on" if t == tab else "", t, label, n, ' aria-current="page"' if t == tab else "",
            '<i class="mark"></i><span class="t">%s</span><span>%d</span>' % (label, n) if t == tab == "confirmed" else "%s <span>%d</span>" % (label, n),
            '<div class="kinds">%s</div>' % kinds if t == tab and kinds else "") for t, label, n in tabs)
        meter = '<i class="yes"></i>' * len(applied) + '<i class="no"></i>' * len(rejected) + "<i></i>" * len(pending)
        meter = '<div class="done-so-far">%d of %d decided<div class="meter" aria-hidden="true">%s</div></div>' % (len(applied) + len(rejected), total, meter) if total else ""
        when = '<span class="when">Last scan %s. %d communities, %d accounts.</span>' % (last["at"][:16], last["communities"], last["accounts"]) if last else ""
        skeleton = ('<div class="page skeleton" aria-hidden="true"><div style="width:38%;height:28px"></div><div style="width:22%"></div><div style="width:64%"></div>'
                    '<div class="pic"></div><div></div><div></div><div></div><div style="width:70%"></div></div>')
        banner = '<div class="practice">Practice copy. Nothing you click here touches the real CRM.</div>' if self.practice else ""
        return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                '<title>Bellhaven Sync</title><script>document.documentElement.className="js"</script>'
                '<style>@media(prefers-reduced-motion:no-preference){@view-transition{navigation:auto}}</style>'
                '<link rel="preload" href="/static/lora.woff2" as="font" type="font/woff2" crossorigin><link rel="preload" href="/static/work-sans.woff2" as="font" type="font/woff2" crossorigin>'
                '<link rel="stylesheet" href="/static/app.css"></head><body>'
                '<div class="rail"><b>Bellhaven Sync</b><nav class="menu" aria-label="Decisions">' + menu + "</nav>" + meter + "</div>"
                '<div class="work">' + banner + '<div class="bar">' + walk + '<form method="post" action="/scan">' + when + '<button class="scan-btn">Scan again</button></form></div>'
                + notes + skeleton + main + '</div><script src="/static/app.js"></script></body></html>')

    def after(self, key):
        """Where to go once this one is decided: the next of the same kind, then the next of any kind."""
        rows = ordered(self.store.rows("pending"))
        i = next((n for n, r in enumerate(rows) if r["key"] == key), None)
        if i is None:
            return ""
        others = sorted(rows[i + 1:] + rows[:i], key=lambda r: r["kind"] != rows[i]["kind"])
        return others[0]["key"] if others else ""

    def act(self, path, form):
        key = form.get("key", "")
        if path == "/scan":
            r = scan(self.base, self.crm, self.store)
            self.load_names()
            return "Scan finished. %d new, %d already decided and skipped, %d waiting." % (r["new"], r["already_decided"], r["pending"]), False, ""
        if path == "/approve":
            problem = approve(self.crm, self.store, key, form.get("seen", ""))
            row = self.store.get(key)
            if problem:
                return problem, True, ""
            if row["created_id"]:
                self.load_names()
            return "Approved and written: %s." % row["title"], False, row["created_id"] or json.loads(row["payload"])["account_id"]
        problem = reject(self.store, key, form.get("reason", ""))
        return problem or "Rejected. It won't be proposed again: %s." % self.store.get(key)["title"], bool(problem), ""


def serve(app, port):
    app.load_names()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def local(self):
            """Only answer this computer's own pages, so another website can't press the buttons."""
            hosts = ("127.0.0.1:%d" % self.server.server_port, "localhost:%d" % self.server.server_port)
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in hosts and (origin is None or origin in ["http://" + h for h in hosts])

        def send(self, code, body="", headers=(), kind="text/html; charset=utf-8", cache="no-store"):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(data))), ("Cache-Control", cache),
                         ("Referrer-Policy", "same-origin"), *headers):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urlparse(self.path)
            name = url.path.replace("/static/", "", 1)
            if self.local() and url.path.startswith("/static/") and name in STATIC:
                with open(os.path.join(os.path.dirname(__file__), "static", name), "rb") as f:
                    return self.send(200, f.read(), kind=STATIC[name], cache="max-age=86400" if name.endswith("woff2") else "no-cache")
            if not self.local() or url.path != "/":
                return self.send(404, "Not found")
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            self.send(200, app.page(q.get("tab", "review"), q.get("kind", ""), q.get("flash", ""), "bad" in q, q.get("done", ""), q.get("key", "")))

        def do_POST(self):
            path = urlparse(self.path).path
            if not self.local() or path not in ("/scan", "/approve", "/reject"):
                return self.send(403, "Not allowed")
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()).items()}
            key = form.get("key", "")
            following = app.after(key)
            try:
                flash, bad, done = app.act(path, form)
            except (Exception, SystemExit) as e:   # show the problem on the page and keep the server up
                flash, bad, done = "That didn't work: %s" % e, True, ""
            show = key if bad else following   # stay on a finding that failed
            where = "/?tab=review&flash=%s%s%s%s" % (quote(flash), "&bad=1" if bad else "", "&done=" + quote(done) if done else "",
                                                    "&key=" + quote(show, safe="") if show else "")
            self.send(303, headers=[("Location", where)])

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
