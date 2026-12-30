# Bellhaven Sync

Keeps the CRM's picture of who owns each Bellhaven facility in line with Bellhaven's own website. It scans daily, a person approves or rejects each proposed change, and only approved changes are written.

Needs Python 3.9 or newer. Nothing to install.

```
cp .env.example .env          # then paste your CRM token into .env
python3 run.py scan           # read the website and CRM, save proposals (never writes to the CRM)
python3 run.py review         # review app at http://localhost:8767
python3 run.py practice       # same app on a local copy at http://localhost:8766
python3 run.py status         # what is waiting and what was decided
python3 -m unittest           # tests, all against the local copy
```

## How it works

| Step | File | What it does |
|---|---|---|
| Scrape | `bellhaven/scrape.py` | Follows community links from every page, then checks the total against the counts the site states |
| Compare | `bellhaven/normalize.py`, `match.py` | Finds each location's account and proposes what to change |
| Remember | `bellhaven/store.py` | One SQLite file (`data/sync.db`) holds proposals and decisions |
| Review | `bellhaven/app.py` | Shows one finding at a time with a picture of the change and its evidence. Approving takes a short press and hold, because it writes to the CRM. The look and the three small scripts are in `bellhaven/static/` |
| Write | `bellhaven/pipeline.py` | `approve()` is the only code that writes. It re-checks the live account first and reads it back after |
| Repeat | `schedule/crontab.txt` | Daily scan. The scan can't write to the CRM |

## Matching rules

1. **Address decides.** Same street after normalizing ("Northwest" = "NW", "Pike" = "Pk"), same state, and same zip or city.
2. If the CRM has a PO box or no street, the same name in the same city counts.
3. The same phone and name in the same city counts. A phone alone doesn't, because two buildings can share a main number.
4. A name alone never counts. Similar names at other addresses are shown to the reviewer as look-alikes that were ruled out.

| Finding | Proposed change |
|---|---|
| Wrong or missing parent, no revenue history or nothing owed | Change the parent on the existing account |
| Wrong parent, revenue history **and** money owed | Leave the old account alone, create a new one under Bellhaven, set `chow_current_account` on the old one |
| Several accounts at one address | Keep one. The others get `duplicate_of_account` and Inactive |
| On the website, not in the CRM | Create the account |
| Old name, PO box or wrong zip | Fix the field and keep the old value in the note |
| Under Bellhaven, not on the website, another operator has an account at the address | Treat as sold. If money is owed, only set the change-of-ownership link to that operator's account |
| Under Bellhaven, not on the website, no sign of a new owner | Needs Review with a note. The parent stays until a person confirms |
| Same facility, name worded differently | Optional tidy. Fine to reject |

When there are several copies, the one kept is the first that is: already under Bellhaven, active, highest in revenue, matching on phone or administrator, then from the group the About page says joined Bellhaven.

## Safe to run every day

- Each finding has a key built from the account and the exact change. Once it is approved or rejected, the same finding is skipped.
- If the site's stated counts and the pages read don't agree, nothing is reported as missing. A broken page can't make a facility look sold.
- If an account changed since the scan, the write is refused until the next scan. The billing rule is checked again at that moment.
- If a new scan changes a card you already have open, approving the old version is refused and you see the new one.
- A duplicate can't be approved before the account it points to is under Bellhaven.
- If a write stops halfway, approving again picks up where it stopped and doesn't create a second account.

## Known limits

- It covers one operator. Another one needs its own scraper and settings in `config.py`.
- Phone and administrator differences are shown and never proposed, because the CRM may hold a direct line on purpose.
- Contacts stay on a duplicate after it is closed. Moving them would be a sensible next step.
- A rejected edit stays rejected until the proposed value changes. There is no undo button.
- The billing check runs right before the write. If someone else adds a balance in the split second between, only a check on the CRM's own server could catch it.
