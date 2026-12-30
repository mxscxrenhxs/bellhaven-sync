"""Runs the whole system against the practice server. Nothing here can reach the real CRM.

    python3 -m unittest -v
"""
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request

from bellhaven import normalize as norm
from bellhaven.app import App, serve
from bellhaven.crm import Crm, CrmError
from bellhaven.pipeline import approve, reject, scan
from bellhaven.practice import TOKEN, PracticeServer
from bellhaven.scrape import scrape
from bellhaven.store import Store, revision

BELLHAVEN = "0015QAPLGS3FVYEEEM"
TIFFIN, MARIETTA, SANDUSKY, MILLSTONE = "001U6RW32TY0WSXZZB", "001A34WFSUYHCRBLFT", "001SXSF4ELF0Z2LGDM", "0017JP8Z1UQ763BVK3"
LIMA, FINDLAY, ZANESVILLE, KETTERING = "001LGFPBJY4N9MB6KL", "001UKEFGADQ8YCZ4YM", "001H1JMVZWP46D5VUF", "001WR41PYNWXCAE2X4"


class Base(unittest.TestCase):
    def setUp(self):
        self.fake = PracticeServer()
        self.addCleanup(self.fake.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(os.path.join(self.tmp.name, "t.db"))
        self.crm = Crm(self.fake.base, TOKEN)

    def scan(self):
        return scan(self.fake.base, self.crm, self.store)

    def find(self, text, kind=None):
        rows = [r for r in self.store.rows("pending") if text in r["title"] and kind in (None, r["kind"])]
        self.assertEqual(len(rows), 1, "%s: %s" % (text, [r["title"] for r in rows]))
        return rows[0]

    def approve_all(self):
        for r in sorted(self.store.rows("pending"), key=lambda r: r["kind"] == "Duplicate"):
            self.assertEqual(approve(self.crm, self.store, r["key"]), "", r["title"])


class Scraping(Base):
    def test_finds_all_35_including_the_one_missing_from_the_directory(self):
        site = scrape(self.fake.base)
        self.assertEqual((len(site["communities"]), site["complete"]), (35, True))
        findlay = [c for c in site["communities"] if c["city"] == "Findlay"][0]
        self.assertEqual((findlay["street"], findlay["zip"], findlay["care"]), ("1800 N Blanchard St", "45840", ["Assisted Living", "Memory Support"]))

    def test_a_broken_page_never_makes_a_facility_look_sold(self):
        self.fake.pages["/communities/bellhaven-of-marion"] = "<h1>Oops</h1>"
        r = self.scan()
        self.assertTrue(r["warnings"])
        self.assertFalse([x for x in self.store.rows("pending") if x["kind"] == "Not on website" or "Sandusky" in x["title"] or "Marion" in x["title"]])


class Matching(Base):
    def test_normalizing(self):
        self.assertEqual(norm.street("4850 Northwest Sylvania Avenue"), norm.street("4850 NW Sylvania Ave"))
        self.assertEqual(norm.name("Bellhaven Health Care Center of Ashland"), norm.name("Bellhaven Healthcare Centre of Ashland"))
        self.assertNotEqual(norm.name("Bellhaven of Carlisle"), norm.name("Bellhaven of New Carlisle"))

    def test_scan_writes_nothing_and_counts_add_up(self):
        r = self.scan()
        self.assertEqual(self.fake.writes, [])
        self.assertEqual((r["new"], r["confirmed"]), (29, 16))

    def test_look_alikes_become_new_accounts_and_are_left_alone(self):
        self.scan()
        for name, twin in (("Amberly Manor", "Colorado Springs"), ("Bellhaven at Union Square", "240 Market St"), ("Bellhaven of Carlisle", "New Carlisle")):
            self.assertIn(twin, self.find(name + ": create account", "New account")["payload"])


    def page(self, slug, old, new):
        path = "/communities/" + slug
        self.assertIn(old, self.fake.pages[path])
        self.fake.pages[path] = self.fake.pages[path].replace(old, new)

    def test_shared_phone_at_another_building_is_not_a_match(self):
        self.fake.accounts["X"] = dict(self.fake.accounts[LIMA], account_id="X", name="Independent West", parent_id=BELLHAVEN,
                                       billing_street="99 Other Rd", phone="(231) 539-3617")
        self.scan()
        self.assertEqual(self.find("Crossings of Lima")["kind"], "Wrong parent")
        self.assertEqual(self.find("Independent West")["kind"], "Not on website")

    def test_wrong_city_is_shown_and_fixed(self):
        self.fake.accounts[LIMA].update(parent_id=BELLHAVEN, billing_city="Toledo")
        self.scan()
        self.assertIn('"billing_city": "Lima"', self.find("Lima: fix city")["payload"])

    def test_same_street_in_another_state_is_not_a_buyer(self):
        self.fake.accounts[MILLSTONE].update(billing_city="Erie", billing_state="PA")
        self.scan()
        self.assertEqual(self.find("Sandusky")["kind"], "Not on website")

    def test_care_offerings_survive_a_restyle_and_unknown_ones_warn(self):
        self.page("bellhaven-of-marion", 'class="badge"', 'class="badge care"')
        self.assertTrue(scrape(self.fake.base)["complete"])
        self.scan()
        self.page("bellhaven-of-marion", "Short-Term Rehabilitation", "Hospice")
        r = self.scan()
        self.assertIn("Hospice", " ".join(r["warnings"]))
        self.assertEqual((r["new"], r["withdrawn"], r["pending"]), (0, 0, 29))   # other cards stay put

    def test_extra_copies_wait_until_the_change_of_ownership_is_done(self):
        self.fake.accounts["X"] = dict(self.fake.accounts[TIFFIN], account_id="X", name="Tiffin Care", parent_id="", parent_name="", lifetime_revenue=1, outstanding_ar=1)
        self.scan()
        approve(self.crm, self.store, self.find("Tiffin")["key"])
        self.scan()
        self.assertEqual(approve(self.crm, self.store, self.find("Tiffin Care")["key"]), "")
        self.assertEqual(self.fake.accounts["X"]["chow_current_account"], self.fake.accounts[TIFFIN]["chow_current_account"])


class EndState(Base):
    def test_approving_everything_gives_the_right_crm(self):
        before = {k: dict(v) for k, v in self.fake.accounts.items()}
        self.scan()
        self.approve_all()
        after = self.fake.accounts
        # Billing SOP: old account untouched except the link; the new one sits under Bellhaven.
        for old in (TIFFIN, MARIETTA):
            link = after[old]["chow_current_account"]
            self.assertEqual(dict(after[old], chow_current_account=""), before[old])
            self.assertEqual((after[link]["parent_id"], after[link]["name"], after[link]["billing_zip"]),
                             (BELLHAVEN, before[old]["name"], before[old]["billing_zip"]))
        # Sold to Millstone with money owed: link to the account that already exists, create nothing.
        self.assertEqual(dict(after[SANDUSKY], chow_current_account=""), before[SANDUSKY])
        self.assertEqual(after[SANDUSKY]["chow_current_account"], MILLSTONE)
        for moved in (LIMA, FINDLAY, ZANESVILLE, KETTERING):
            self.assertEqual(after[moved]["parent_id"], BELLHAVEN)
        dupes = {k: v["duplicate_of_account"] for k, v in after.items() if v["duplicate_of_account"]}
        self.assertEqual(dupes, {"001QU150PM4Z15UA71": "001EGU7BMJ942ZTRE6", "001JD2MWRA74LTSN24": "001UELXDAKFRKB8932",
                                 "001BLYF02K97SZLZHH": "001CVBBCSDM7YHN220", "0011AB44D05WLA9HTX": "001U1750VLVJAGG1S5",
                                 "00159PL81N38KM4FHM": "001U1750VLVJAGG1S5", "0016KTS1UAWBRXS09J": KETTERING, "001B7XZAA3AFALS9GP": KETTERING})
        self.assertTrue(all(after[k]["status"] == "Inactive" for k in dupes))
        self.assertEqual({k for k, v in after.items() if v["status"] == "Needs Review"}, {"00116ETS45BL7DTQP7", "0016PVXH4B25HWR7QE"})
        self.assertEqual(len(after) - len(before), 6)   # 4 brand new + 2 changes of ownership
        # Every website location now has exactly one active account under Bellhaven, with the same name and address.
        active = [a for a in after.values() if a["parent_id"] == BELLHAVEN and a["status"] == "Active" and not a["chow_current_account"]]
        self.assertEqual(sorted((a["name"], norm.street(a["billing_street"]), a["billing_zip"]) for a in active),
                         sorted((c["name"], norm.street(c["street"]), c["zip"]) for c in scrape(self.fake.base)["communities"]))
        # 29 proposals, 4 of them brand new accounts, so exactly 25 existing accounts may differ. No other operator's facility moved.
        self.assertEqual(len([k for k in before if before[k] != after[k]]), 25)
        self.assertEqual(after["001GNU41AVXZRLLJ9P"], before["001GNU41AVXZRLLJ9P"])   # Union Square look-alike
        self.assertEqual(after["0015D74ZLRY810RGY5"], before["0015D74ZLRY810RGY5"])   # Amberly Manor in Colorado

        r = self.scan()   # tomorrow
        self.assertEqual((r["new"], r["pending"]), (0, 0))


class Decisions(Base):
    def test_second_run_adds_nothing_and_rejections_stick(self):
        self.scan()
        row = self.find("Grove City")
        reject(self.store, row["key"], "style only")
        r = self.scan()
        self.assertEqual((r["new"], r["already_decided"], r["pending"]), (0, 1, 28))
        self.assertEqual(self.fake.writes, [])
        self.assertTrue(approve(self.crm, self.store, row["key"]))   # can't approve after rejecting
        self.assertEqual(self.fake.writes, [])

    def test_rejected_move_does_not_return_with_a_new_zip(self):
        self.scan()
        reject(self.store, self.find("Lima")["key"])
        path = "/communities/bellhaven-crossings-of-lima"
        self.fake.pages[path] = self.fake.pages[path].replace("45801", "45802")
        self.assertEqual(self.scan()["new"], 1)
        row = self.find("Lima")
        self.assertEqual(set(json.loads(row["payload"])["steps"][0]["set"]), {"billing_zip", "note"})

    def test_rejected_move_stays_rejected_when_the_zip_goes_back(self):
        path = "/communities/bellhaven-crossings-of-lima"
        original = self.fake.pages[path]
        self.fake.pages[path] = original.replace("45801", "45802")
        self.scan()
        reject(self.store, self.find("Lima")["key"])
        self.fake.pages[path] = original
        r = self.scan()
        self.assertEqual((r["new"], r["already_decided"]), (0, 1))

    def test_create_whose_answer_was_lost(self):
        self.scan()
        key, create = self.find("Tiffin")["key"], self.crm.create

        def lost(fields):
            create(fields)
            raise CrmError("connection dropped")
        self.crm.create = lost
        self.assertIn("dropped", approve(self.crm, self.store, key))
        self.assertIn("half done", reject(self.store, key))
        self.crm.create = create
        self.assertEqual(approve(self.crm, self.store, key), "")
        self.assertEqual([w[0] for w in self.fake.writes], ["POST", "PATCH"])

    def test_landed_write_is_in_the_history_after_a_scan(self):
        self.scan()
        row, get, calls = self.find("Lima"), self.crm.get, []

        def flaky(account_id):
            calls.append(1)
            if len(calls) == 2:
                raise CrmError("read-back failed")
            return get(account_id)
        self.crm.get = flaky
        self.assertIn("read-back failed", approve(self.crm, self.store, row["key"]))
        self.scan()
        self.assertEqual(self.store.get(row["key"])["status"], "applied")
        self.assertEqual(len(self.fake.writes), 1)

    def test_protected_copy_waits_for_the_kept_copy_too(self):
        self.fake.accounts["0016KTS1UAWBRXS09J"].update(lifetime_revenue=1, outstanding_ar=1, status="Inactive")
        self.scan()
        self.assertIn("first", approve(self.crm, self.store, self.find("Kettering Nursing")["key"]))
        self.assertEqual(self.fake.writes, [])

    def test_card_that_changed_after_it_was_opened_is_not_applied(self):
        self.scan()
        row = self.find("Batavia")
        path = "/communities/bellhaven-of-batavia"
        self.fake.pages[path] = self.fake.pages[path].replace("(231) 698-3092", "(555) 010-9999")
        self.scan()
        self.assertIn("changed since you opened it", approve(self.crm, self.store, row["key"], revision(row)))
        self.assertEqual(self.fake.writes, [])

    def test_duplicate_waits_for_the_kept_copy_to_be_moved(self):
        self.scan()
        dupe = self.find("Kettering Senior Campus")["key"]
        self.assertIn("first", approve(self.crm, self.store, dupe))
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(approve(self.crm, self.store, self.find("Bellhaven of Kettering")["key"]), "")
        self.assertEqual(approve(self.crm, self.store, dupe), "")

    def test_write_that_landed_but_was_not_confirmed(self):
        self.scan()
        row = self.find("Lima")
        self.fake.accounts[LIMA].update(json.loads(row["payload"])["steps"][0]["set"])
        self.assertEqual(approve(self.crm, self.store, row["key"]), "")
        self.assertEqual(self.store.get(row["key"])["status"], "applied")
        self.assertEqual(self.fake.writes, [])   # nothing sent twice

    def test_double_click_creates_one_account(self):
        self.scan()
        key = self.find("Batavia")["key"]
        threads = [threading.Thread(target=approve, args=(self.crm, self.store, key)) for _ in range(5)]
        [t.start() for t in threads], [t.join() for t in threads]
        self.assertEqual(len([w for w in self.fake.writes if w[0] == "POST"]), 1)

    def test_failure_halfway_through_a_change_of_ownership(self):
        self.scan()
        key = self.find("Tiffin")["key"]
        self.fake.fail_next_patch = True
        self.assertIn("Not applied", approve(self.crm, self.store, key))
        self.assertEqual(self.store.get(key)["status"], "pending")
        self.assertIn("half done", reject(self.store, key))
        self.assertEqual(approve(self.crm, self.store, key), "")
        self.assertEqual(len([w for w in self.fake.writes if w[0] == "POST"]), 1)
        self.assertTrue(self.fake.accounts[TIFFIN]["chow_current_account"])

    def test_failure_halfway_then_a_new_scan_still_makes_one_account(self):
        self.scan()
        self.fake.fail_next_patch = True
        approve(self.crm, self.store, self.find("Tiffin")["key"])
        self.scan()
        self.assertEqual(approve(self.crm, self.store, self.find("Tiffin")["key"]), "")
        self.assertEqual(len([w for w in self.fake.writes if w[0] == "POST"]), 1)
        self.assertEqual(self.fake.accounts[TIFFIN]["parent_name"], "Cedar Trail Communities (Parent Account)")

    def test_refuses_when_money_becomes_owed_after_the_scan(self):
        self.scan()
        self.fake.accounts[LIMA]["outstanding_ar"] = 900
        self.assertIn("changed in the CRM", approve(self.crm, self.store, self.find("Lima")["key"]))
        self.assertEqual(self.fake.writes, [])
        self.scan()   # the next scan switches it to the billing-safe route
        self.assertEqual(self.find("Lima")["kind"], "Change of ownership")

    def test_billing_rule_blocks_the_write_even_if_a_bad_proposal_gets_through(self):
        self.scan()
        row = self.find("Lima")
        payload = json.loads(row["payload"])
        self.fake.accounts[LIMA]["outstanding_ar"] = payload["steps"][0]["before"]["outstanding_ar"] = 900
        self.store.set(row["key"], payload=json.dumps(payload))
        self.assertIn("billing rule", approve(self.crm, self.store, row["key"]))
        self.assertEqual(self.fake.writes, [])


class ReviewApp(Base):
    def test_page_and_buttons(self):
        self.scan()
        server = serve(App(self.fake.base, self.crm, self.store, True), 0)
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:%d" % server.server_port

        def post(path, headers=None, **form):
            if "key" in form:
                form.setdefault("seen", revision(self.store.get(form["key"])))
            return urllib.request.urlopen(urllib.request.Request(base + path, urllib.parse.urlencode(form).encode(), headers or {})).read().decode()

        self.assertIn("To review 29", urllib.request.urlopen(base).read().decode())
        key = self.find("Lima")["key"]
        with self.assertRaises(urllib.error.HTTPError):   # another website can't press the button
            post("/approve", {"Origin": "http://evil.example"}, key=key)
        self.assertEqual(self.fake.writes, [])
        self.assertIn("Approved and written", post("/approve", key=key))
        self.assertEqual(self.fake.accounts[LIMA]["parent_id"], BELLHAVEN)
        self.assertIn("be proposed again", post("/reject", key=self.find("Grove City")["key"], reason="style"))
        self.assertIn("0 new, 1 already decided", post("/scan"))
        for tab in ("applied", "rejected", "confirmed"):
            self.assertIn("Bellhaven", urllib.request.urlopen(base + "/?tab=" + tab).read().decode())


if __name__ == "__main__":
    unittest.main()
