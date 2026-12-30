"""A stand-in website and CRM on this computer, loaded from fixtures/. Used by tests and by practice mode."""
import copy
import html
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .config import ROOT

TOKEN = "practice"
FIELDS = {"name", "parent_id", "billing_street", "billing_city", "billing_state", "billing_zip", "care_type", "status",
          "phone", "chow_current_account", "duplicate_of_account", "note"}


def load(name):
    with open(os.path.join(ROOT, "fixtures", name)) as f:
        return json.load(f)


class PracticeServer:
    def __init__(self):
        self.pages = load("site.json")
        self.pages["/communities?page=1"] = self.pages["/communities"]
        self.accounts = {a["account_id"]: a for a in copy.deepcopy(load("accounts.json"))}
        self.contacts = load("contacts.json")
        self.writes, self.fail_next_patch, self.lock = [], False, threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code, body, kind="application/json"):
                data = (body if isinstance(body, str) else json.dumps(body)).encode()
                self.send_response(code)
                self.send_header("Content-Type", kind + "; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                url = urlparse(self.path)
                if self.path in outer.pages:
                    return self.reply(200, outer.pages[self.path], "text/html")
                parts = url.path.strip("/").split("/")
                if parts[0] == "crm" and parts[-1] in outer.accounts:
                    a = outer.accounts[parts[-1]]
                    rows = "".join("<tr><th align=left>%s<td>%s" % (html.escape(k), html.escape(str(v))) for k, v in a.items())
                    return self.reply(200, "<title>Practice CRM</title><body style='font:15px sans-serif;margin:40px'><h1>%s</h1>"
                                      "<p>Practice copy</p><table cellpadding=6>%s</table>" % (html.escape(a["name"]), rows), "text/html")
                if parts[:2] != ["api", "v1"]:
                    return self.reply(404, {"detail": "Not Found"})
                if parts[2] == "accounts" and len(parts) == 4:
                    a = outer.accounts.get(parts[3])
                    return self.reply(200, a) if a else self.reply(404, {"detail": "Not Found"})
                rows = list(outer.accounts.values()) if parts[2] == "accounts" else outer.contacts
                q = parse_qs(url.query)
                page, size = int(q.get("page", ["1"])[0]), int(q.get("page_size", ["50"])[0])
                self.reply(200, {"data": rows[(page - 1) * size:page * size], "page": page, "page_size": size, "total": len(rows)})

            def body(self):
                return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

            def do_POST(self):
                with outer.lock:
                    fields = {k: v for k, v in self.body().items() if k in FIELDS}
                    new_id = "NEW%015d" % (len(outer.accounts) + 1)
                    a = dict({k: "" for k in FIELDS}, account_id=new_id, lifetime_revenue=0, outstanding_ar=0, created_by_candidate=True)
                    outer.accounts[new_id] = self.save(a, fields)
                    outer.writes.append(("POST", new_id, fields))
                self.reply(201, outer.accounts[new_id])

            def do_PATCH(self):
                fields, a = self.body(), outer.accounts.get(self.path.split("/")[-1])
                if outer.fail_next_patch:
                    outer.fail_next_patch = False
                    return self.reply(503, {"detail": "practice failure"})
                if not a:
                    return self.reply(404, {"detail": "Not Found"})
                self.save(a, {k: v for k, v in fields.items() if k in FIELDS})
                outer.writes.append(("PATCH", a["account_id"], fields))
                self.reply(200, a)

            @staticmethod
            def save(a, fields):
                a.update(fields)
                a["parent_name"] = outer.accounts.get(a["parent_id"], {}).get("name", "")
                return a

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
