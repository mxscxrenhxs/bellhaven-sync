"""Small client for the CRM API. Reads retry; writes never do, so a create can't run twice."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request


class CrmError(Exception):
    pass


class Crm:
    def __init__(self, base, token):
        self.base, self.token = base, token

    def _call(self, method, path, body=None):
        req = urllib.request.Request(
            self.base + "/api/v1" + path, method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        for n in range(3 if method == "GET" else 1):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    out = json.loads(r.read().decode())
                    return out["data"] if method != "GET" and isinstance(out.get("data"), dict) else out
            except urllib.error.HTTPError as e:
                if e.code < 500 or method != "GET" or n == 2:
                    raise CrmError("CRM said %d: %s" % (e.code, e.read().decode(errors="replace")[:300]))
            except (urllib.error.URLError, TimeoutError) as e:
                if method != "GET" or n == 2:
                    raise CrmError("Could not reach the CRM: %s" % e)
            time.sleep(1 + n)

    def _all(self, path):
        rows, page = [], 1
        while True:
            out = self._call("GET", "%s?page=%d&page_size=50" % (path, page))
            rows += out["data"]
            if not out["data"] or len(rows) >= out["total"]:
                break
            page += 1
        if len(rows) != out["total"]:
            raise CrmError("CRM listed %d records but returned %d" % (out["total"], len(rows)))
        return rows

    def accounts(self):
        return self._all("/accounts")

    def contacts(self):
        return self._all("/contacts")

    def get(self, account_id):
        return self._call("GET", "/accounts/" + urllib.parse.quote(account_id))

    def create(self, fields):
        return self._call("POST", "/accounts", fields)

    def update(self, account_id, fields):
        return self._call("PATCH", "/accounts/" + urllib.parse.quote(account_id), fields)
