"""Compare the website with the CRM and propose changes. This file only reads; it never writes.

How a location finds its account:
  1. Same street (after normalizing) and same state plus zip or city. This is the main rule.
  2. The CRM has a PO box or no street: same name, same city.
  3. Same phone, same name, same city (the CRM street is wrong or out of date).
  A matching name on its own is never enough. Those are shown to the reviewer as look-alikes.
"""
from . import normalize as norm
from .config import CARE_TYPES, PARENT_NAME, PREDECESSORS

SUFFIX = " (Parent Account)"


def money(n):
    return "${:,.0f}".format(n or 0)


def owes(a):
    """The billing SOP: revenue history AND outstanding AR means the parent must not change."""
    return (a["lifetime_revenue"] or 0) > 0 and (a["outstanding_ar"] or 0) > 0


def operator(a):
    return (a["parent_name"] or "").replace(SUFFIX, "") or "no parent"


def full_address(a):
    return "%s, %s, %s %s" % (a["billing_street"], a["billing_city"], a["billing_state"], a["billing_zip"])


def same_city(loc, a):
    return a["billing_state"] == loc["state"] and a["billing_city"].lower() == loc["city"].lower()


def is_match(loc, a):
    if a["billing_state"] != loc["state"]:
        return False
    same_zip = norm.zip5(a["billing_zip"]) == loc["zip"]
    if norm.street(a["billing_street"]) == norm.street(loc["street"]):
        return same_zip or same_city(loc, a)
    if not same_city(loc, a):
        return False
    if norm.name(a["name"]) != norm.name(loc["name"]):
        return False   # two buildings can share a main number, so a phone alone proves nothing
    no_street = norm.is_po_box(a["billing_street"]) or not a["billing_street"]
    return no_street or (bool(norm.phone(loc["phone"])) and norm.phone(a["phone"]) == norm.phone(loc["phone"]))


def looks_like(loc, a):
    """Similar name, different place. Shown as evidence so the reviewer can see it was ruled out."""
    own = set(norm.name(loc["name"]).split()) - {"bellhaven"}
    return bool(own) and own <= set(norm.name(a["name"]).split())


class Matcher:
    def __init__(self, site, accounts, contacts, refused=()):
        """refused: (account_id, field, value) for every single edit a person already said no to."""
        self.site, self.contacts, self.refused = site, contacts, set(refused)
        parents = {a["parent_id"] for a in accounts if a["parent_id"]}
        self.facilities = [a for a in accounts if a["account_id"] not in parents and not a["name"].endswith(SUFFIX)]
        roots = [a for a in accounts if a["name"].replace(SUFFIX, "") == PARENT_NAME and not a["parent_id"]]
        if len(roots) != 1:
            raise SystemExit("Expected exactly one %s parent account, found %d." % (PARENT_NAME, len(roots)))
        self.parent_id = roots[0]["account_id"]
        # Already closed out by an earlier decision: a merged duplicate, or an account a CHOW replaced.
        self.live = [a for a in self.facilities if not a["duplicate_of_account"] and not a["chow_current_account"]]
        self.proposals, self.confirmed = [], []

    # ---- evidence -------------------------------------------------------------------------------

    def people(self, a):
        return [c["name"] for c in self.contacts if c["account_id"] == a["account_id"] and c["is_active"]]

    def evidence(self, loc, a):
        people = self.people(a)
        return [
            ["Address", "%s, %s, %s %s" % (loc["street"], loc["city"], loc["state"], loc["zip"]), full_address(a),
             norm.street(loc["street"]) == norm.street(a["billing_street"]) and loc["zip"] == norm.zip5(a["billing_zip"]) and same_city(loc, a)],
            ["Name", loc["name"], a["name"], loc["name"] == a["name"] or ("wording" if norm.name(loc["name"]) == norm.name(a["name"]) else False)],
            ["Phone", loc["phone"], a["phone"], norm.phone(loc["phone"]) == norm.phone(a["phone"])],
            ["Administrator", loc["administrator"], ", ".join(people) or "no contacts", loc["administrator"] in people],
            ["Care", ", ".join(loc["care"]), a["care_type"], a["care_type"] in self.care(loc)],
            ["Parent", PARENT_NAME, operator(a), a["parent_id"] == self.parent_id],
            ["Billing", "", "%s lifetime revenue, %s owed" % (money(a["lifetime_revenue"]), money(a["outstanding_ar"])), None],
        ]

    @staticmethod
    def care(loc):
        return [CARE_TYPES[c] for c in loc["care"] if c in CARE_TYPES]

    def rank(self, loc, a):
        """Best copy to keep, highest first: Bellhaven's own, then billing history, then live contact details."""
        op = operator(a)
        return (a["parent_id"] == self.parent_id, a["status"] == "Active", a["lifetime_revenue"] or 0,
                norm.phone(a["phone"]) == norm.phone(loc["phone"]), loc["administrator"] in self.people(a),
                -PREDECESSORS.index(op) if op in PREDECESSORS else -99,
                norm.name(a["name"]) == norm.name(loc["name"]), a["account_id"])

    def site_matches(self, loc, a):
        return [w for w, ok in (("phone", norm.phone(a["phone"]) == norm.phone(loc["phone"])), ("administrator", loc["administrator"] in self.people(a))) if ok]

    def phone_note(self, loc, a):
        return a["phone"] + (" (same as website)" if "phone" in self.site_matches(loc, a) else " (not the website's)")

    def why_this_copy(self, loc, a):
        """Say honestly what decided between copies when none was under Bellhaven yet. Follows rank()."""
        if a["lifetime_revenue"]:
            return "It was picked because it holds the most billing history."
        if self.site_matches(loc, a):
            return "It was picked because its phone or administrator matches the website."
        if operator(a) in PREDECESSORS:
            return ("This copy has no revenue and nothing on it matches the website beyond the address, so it was picked on ownership history: "
                    "the About page says the %s communities joined Bellhaven. Check this one yourself." % operator(a))
        return "Nothing clearly separates the copies, so check this one yourself."

    # ---- proposals ------------------------------------------------------------------------------

    def propose(self, kind, target, title, why, steps, evidence, loc=None, confidence="High", account=None, needs=None, refused=False):
        """The key describes the decision itself, so the same finding tomorrow is recognized as decided."""
        facts = ["%s=%s" % (k, v) for s in steps for k, v in sorted(s["set"].items()) if k not in ("note", "phone")]
        self.proposals.append({
            "key": "|".join([kind, target] + facts), "kind": kind, "title": title, "why": why, "steps": steps,
            "evidence": evidence, "confidence": confidence, "url": loc["url"] if loc else "",
            "account_id": account["account_id"] if account else "", "needs": needs, "refused": refused})

    @staticmethod
    def update(a, fields, note=""):
        """An edit to one account. `before` lets the write step refuse if the CRM changed since the scan."""
        fields = dict(fields)
        if note:
            fields["note"] = (a["note"] + " | " if a["note"] else "") + note
        return {"op": "update", "account_id": a["account_id"], "name": a["name"], "set": fields,
                "before": {k: a[k] for k in list(fields) + ["parent_id", "lifetime_revenue", "outstanding_ar"]}}

    def create(self, loc, note):
        return {"op": "create", "name": loc["name"], "set": {
            "name": loc["name"], "parent_id": self.parent_id, "billing_street": loc["street"], "billing_city": loc["city"],
            "billing_state": loc["state"], "billing_zip": loc["zip"], "care_type": (self.care(loc) or [""])[0],
            "phone": loc["phone"], "status": "Active", "note": note}}

    def retire(self, a, keep, why, evidence, loc=None, confidence="High"):
        """Close out `a` in favor of `keep`. If money is owed, the SOP says link it and touch nothing else."""
        # The kept account has to be under Bellhaven before anything points at it.
        needs = {"account_id": keep["account_id"], "name": keep["name"], "parent_id": self.parent_id} if loc else None
        if owes(a):
            self.propose("Change of ownership", a["account_id"], "%s: link to %s" % (a["name"], keep["name"]),
                         why + " It has %s of revenue history and %s still owed, so billing needs it left exactly as it is. "
                         "Only the change-of-ownership link is set." % (money(a["lifetime_revenue"]), money(a["outstanding_ar"])),
                         [self.update(a, {"chow_current_account": keep["account_id"]})], evidence, loc, confidence, a, needs)
        else:
            title = "%s: close the second copy" % a["name"] if a["name"] == keep["name"] else "%s: close as a duplicate of %s" % (a["name"], keep["name"])
            self.propose("Duplicate", a["account_id"], title, why,
                         [self.update(a, {"duplicate_of_account": keep["account_id"], "status": "Inactive"},
                                      "Duplicate of %s (%s), same address." % (keep["name"], keep["account_id"]))],
                         evidence, loc, confidence, a, needs)

    def missing_account(self, loc):
        near = [a for a in self.facilities if looks_like(loc, a)]
        evidence = [["Look-alike ruled out", "%s, %s, %s" % (loc["street"], loc["city"], loc["state"]),
                     "%s (%s): %s" % (a["name"], operator(a), full_address(a)), False] for a in near]
        why = "It is on the website and no CRM account has this address."
        if near:
            why += " The similar name below is a different building, so it is left alone."
        self.propose("New account", loc["slug"], "%s: create account" % loc["name"], why,
                     [self.create(loc, "Created from the Bellhaven website. Care offerings: %s." % ", ".join(loc["care"]))],
                     evidence or [["CRM search", "%s, %s" % (loc["street"], loc["city"]), "no account found", False]], loc)

    def fix_match(self, loc, a, contested):
        evidence, fields = self.evidence(loc, a), {}
        if a["parent_id"] != self.parent_id and owes(a):
            self.propose("Change of ownership", a["account_id"], "%s: new account under Bellhaven, old one kept" % loc["name"],
                         "It now belongs to Bellhaven but sits under %s with %s of revenue history and %s still owed. Billing needs the old "
                         "account preserved, so its parent must not change. This creates a new account and links the old one to it."
                         % (operator(a), money(a["lifetime_revenue"]), money(a["outstanding_ar"])),
                         [self.create(loc, "Change of ownership from %s. Previous account: %s." % (operator(a), a["account_id"])),
                          self.update(a, {"chow_current_account": "NEW"})], evidence, loc, account=a)
            return
        if a["parent_id"] != self.parent_id:
            fields["parent_id"] = self.parent_id
        if norm.name(a["name"]) != norm.name(loc["name"]):
            fields["name"] = loc["name"]
        if norm.street(a["billing_street"]) != norm.street(loc["street"]) and not (norm.is_po_box(a["billing_street"]) and owes(a)):
            fields["billing_street"] = loc["street"]
        if not same_city(loc, a):
            fields["billing_city"] = loc["city"]
        if norm.zip5(a["billing_zip"]) != loc["zip"]:
            fields["billing_zip"] = loc["zip"]
        if self.care(loc) and a["care_type"] not in self.care(loc):
            fields["care_type"] = self.care(loc)[0]
        if a["status"] != "Active" and a["status"] != "Needs Review":
            fields["status"] = "Active"
        # An edit someone already refused doesn't come back bundled with a new one. If nothing new is left,
        # it is marked as refused so the store counts it as decided.
        fresh = {k: v for k, v in fields.items() if (a["account_id"], k, v) not in self.refused}
        fields = fresh or fields
        was = (("parent_id", "Moved under Bellhaven, previously %s." % operator(a)), ("name", "Formerly %s." % a["name"]),
               ("billing_street", "Billing street was %s." % (a["billing_street"] or "blank")),
               ("billing_city", "City was %s." % (a["billing_city"] or "blank")), ("billing_zip", "Zip was %s." % (a["billing_zip"] or "blank")))
        notes = [text for field, text in was if field in fields]
        if fields:
            kind = "Wrong parent" if "parent_id" in fields else "Outdated details"
            parts = []
            if "parent_id" in fields:
                parts.append("The address is a current Bellhaven location, but the account has %s. %s, so it can move directly." % (
                    "no parent" if not a["parent_id"] else "%s as its parent" % operator(a),
                    "It has revenue history but nothing is owed" if a["lifetime_revenue"] else "It has no revenue history"))
            if "name" in fields:
                parts.append("Same building, old name.")
            if "billing_street" in fields and norm.is_po_box(a["billing_street"]):
                parts.append("Name, city and zip match, but the CRM has a PO box. Nothing is billed here yet, and the PO box is kept in the note.")
            if "billing_zip" in fields:
                parts.append("The street and city match, so the zip looks mistyped.")
            if "billing_city" in fields:
                parts.append("The street, state and zip match, so the city looks wrong.")
            if contested:
                parts.append("This is the copy to keep out of %d at this address." % contested)
            changed = [w for f, w in (("parent_id", "move to Bellhaven"), ("name", "rename"), ("billing_street", "fix street"), ("billing_city", "fix city"),
                                      ("billing_zip", "fix zip"), ("care_type", "fix care type"), ("status", "reactivate")) if f in fields]
            judgment = contested and a["parent_id"] != self.parent_id
            if judgment:
                parts.append(self.why_this_copy(loc, a))
            self.propose(kind, a["account_id"], "%s: %s" % (loc["name"], " and ".join(changed)), " ".join(parts),
                         [self.update(a, fields, " ".join(notes))], evidence, loc, "Judgment call" if judgment else "High", a, refused=not fresh)
        elif a["name"] != loc["name"]:
            self.propose("Optional name tidy", a["account_id"], "%s: match the website's spelling" % loc["name"],
                         "Already matched and under the right parent. Only the wording of the name differs, so this is a style choice.",
                         [self.update(a, {"name": loc["name"]})], evidence, loc, "Optional", a)
        else:
            self.confirmed.append({"name": loc["name"], "account_id": a["account_id"], "url": loc["url"],
                                   "differs": [e[0] for e in evidence if e[3] is False]})

    def not_on_website(self, a):
        elsewhere = [b for b in self.live if b is not a and b["parent_id"] and b["parent_id"] != self.parent_id
                     and norm.street(b["billing_street"]) == norm.street(a["billing_street"])
                     and norm.zip5(b["billing_zip"]) == norm.zip5(a["billing_zip"]) and b["billing_state"] == a["billing_state"]
                     and b["billing_city"].lower() == a["billing_city"].lower() and b["status"] == "Active"]
        listed = ["On Bellhaven website", "not listed (%d of %d read)" % ((len(self.site["communities"]),) * 2), a["name"], False]
        billing = ["Billing", "", "%s lifetime revenue, %s owed" % (money(a["lifetime_revenue"]), money(a["outstanding_ar"])), None]
        if len(elsewhere) == 1:
            b = elsewhere[0]
            self.retire(a, b, "It is no longer on the Bellhaven website, and %s already has an active account at the same address, "
                        "so it looks sold." % operator(b),
                        [listed, ["Same address", "", "%s (%s): %s" % (b["name"], operator(b), full_address(b)), None], billing])
        elif a["status"] != "Needs Review":
            self.propose("Not on website", a["account_id"], "%s: flag for review" % a["name"],
                         "It is under Bellhaven in the CRM but not on the website, and nothing shows who has it now. It may be sold or closed. "
                         "A person should confirm before the parent changes, so this only flags it.",
                         [self.update(a, {"status": "Needs Review"},
                                      "Not on the Bellhaven website. Confirm if it was sold or closed before changing the parent.")],
                         [listed, ["Address", "", full_address(a), None], billing], confidence="Owner unknown", account=a)

    def run(self):
        claimed = set()
        for loc in self.site["communities"]:
            copies = sorted((a for a in self.live if is_match(loc, a) and a["account_id"] not in claimed),
                            key=lambda a: self.rank(loc, a), reverse=True)
            if not copies:
                self.missing_account(loc)
                continue
            claimed.update(a["account_id"] for a in copies)
            keep, extra = copies[0], copies[1:]
            self.fix_match(loc, keep, len(copies) if extra else 0)
            settled = keep["parent_id"] == self.parent_id
            if not settled and owes(keep):
                continue   # a new account is about to replace this one; the extra copies get linked to that on the next scan
            for a in extra:
                why = "Same building as %s (%s), entered more than once." % (keep["name"], operator(keep))
                why += (" That copy is already under Bellhaven, so it stays." if settled else " None is under Bellhaven yet; that copy is the one being moved.")
                mine, theirs = self.site_matches(loc, keep), self.site_matches(loc, a)
                if set(mine) - set(theirs):
                    why += " The kept copy also has the website's %s; this one doesn't." % " and ".join(x for x in mine if x not in theirs)
                ev = [["Address", full_address(keep), full_address(a), norm.street(keep["billing_street"]) == norm.street(a["billing_street"])], ["Name", keep["name"], a["name"], None],
                      ["Phone", self.phone_note(loc, keep), self.phone_note(loc, a), None],
                      ["Contacts", ", ".join(self.people(keep)) or "none", ", ".join(self.people(a)) or "none", None],
                      ["Billing", "", "%s lifetime revenue, %s owed" % (money(a["lifetime_revenue"]), money(a["outstanding_ar"])), None]]
                self.retire(a, keep, why, ev, loc, "High" if settled else "Judgment call")
        if self.site["complete"]:
            for a in self.live:
                if a["parent_id"] == self.parent_id and a["account_id"] not in claimed and a["status"] != "Inactive":
                    self.not_on_website(a)
        return self.proposals, self.confirmed
