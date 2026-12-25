# Savings data pipeline

Daily job that turns banks' public CDR product data into static JSON for an iPhone and Apple Watch app. The app
(code name in `config/project.toml`) reminds people about their own savings accounts' monthly bonus conditions.
This repo is the data half only. App code will live in a separate private repo from milestone 2.

## Product rules (not negotiable)

1. **Facts, not advice.** Show what banks publish, with an "as at" date and time and a link to the bank's own page.
   Never use "best", "top pick", "recommended", "you should switch", "earn $X more", or any ranking that implies a
   judgement. Every screen that shows rates carries the disclaimer in `config/project.toml`. Rate changes are worded
   neutrally.
2. **Private by design.** No bank logins, no balances, no account needed for the free tier. The user's list lives on
   the device and in their own iCloud (CloudKit private database). Analytics are anonymous (TelemetryDeck). In-app
   "delete everything". A "discreet mode" hides bank names on the Lock Screen and watch faces.
3. **No bank logos.** Bank names in text only, plus a "not affiliated with any bank" note.
4. **Gamification rewards the user's own habits only.** No leaderboards, no comparing money with other people, no
   paid random rewards.
5. **One place for names.** App name, display name and bundle ID prefix live only in `config/project.toml`. The name
   will change. Do not create an App Store Connect record yet.
6. **Official CDR public APIs only.** Never scrape bank websites. A person may read a bank's page to check an
   override. Code must not. An agent may read one only when Dmytro asks for that check, in a normal browser, one
   page at a time. The override is then marked `check_method: assisted` and he approves it before it is signed.

Standard disclaimer (the source of truth is `config/project.toml`):

> {display_name} shows information published by banks. It is not financial advice and does not consider your
> circumstances. Banks set their own rates and rules and can change them at any time, so details may be out of
> date or wrong. Always confirm with your bank before you act. To the extent the law allows, we accept no
> responsibility for loss caused by relying on this information.

## Working with Dmytro

- He reads code well but doesn't write it alone. Explain the why, give exact terminal commands, and say where each
  file goes. One decision at a time.
- Australian English. No em dashes anywhere: code comments, docs or UI copy. No emoji.
- About 4 to 5 hours a week, recurring costs near zero. Ask before installing, buying or signing up for anything.
- Personal computer and personal accounts only.
- **This repo is public.** Never commit anything about his employer, legal questions, finances or users.

## Commands

| Command | What it does |
|---|---|
| `uv sync` | Install everything |
| `uv run pytest` | Run the tests (no network) |
| `uv run ruff check .` then `uv run ruff format .` | Lint and format |
| `uv run cdr-savings run` | Everything the daily job does. Calls every bank, about 3 minutes |
| `uv run cdr-savings update --from-cache` | Re-run the normaliser on the last download, without calling banks |
| `uv run cdr-savings build` | Rebuild `public/` from `data/` and `overrides/` |
| `uv run cdr-savings survey` | Rewrite `reports/survey.md` |
| `uv run cdr-savings draft-override "nab reward saver"` | Create a pre-filled override file |

## How it works

```
CDR Register -> fetch.py -> .cache/raw (not committed)
                              |
                normalise.py + wording.py   one tidy record per product, with flags
                              |
                update.py + diff.py         keep last good data, record changes
                              |
                data/ (committed daily)     snapshot, known IDs, status, changes
                              |
                publish.py + overrides.py   apply checked overrides, validate
                              |
                public/ -> GitHub Pages     products.json, changes.json, manifest.json
```

- **Fail closed.** If a bank is down, its last good data stays, with its old "as at" time. If over 25% of banks
  fail, or over 10% of products vanish at once, the run stops and nothing is saved or published.
- **Overrides win, but only when signed.** A file in `overrides/` does nothing until a person sets `status: checked`
  with their name and the date. Only sign for Dmytro when he says to, and never estimate `minutes_taken`: leave it
  empty if he gave no time. Untimed and assisted checks don't count towards the data gate. Overrides can't contain
  rates, because rates change. If the bank's wording changes, the override is marked for a fresh check.
- **Bump `NORMALISER_VERSION`** in `normalise.py` when its output changes meaning. Otherwise our own code change
  looks like hundreds of banks changing their terms.

## Checklist status

| Status | Meaning for the app |
|---|---|
| `structured` | The data is complete and the bank's wording agrees. Show the checklist |
| `needs_override` | Don't show a checklist. Show the bank's wording and a link |
| `override` | Checked by a person. Show the checklist |
| `override_needs_recheck` | Checked, but the bank has changed its wording since |
| `no_monthly_bonus` | Nothing to do each month |

## Gotchas

- **Structured doesn't mean complete.** Beyond Bank structures its deposit rule but mentions "no withdrawals" only in
  a sentence. `wording.py` looks for rules like that and blocks the checklist.
- **Month end isn't always the deadline.** NAB Reward Saver uses the second last banking day. Several banks use the
  last business day. `deadline_source: assumed` means the bank named no day.
- **A business day isn't always Monday to Friday.** St.George counts Saturday as a business day, so its last business
  day can be a Saturday. That is `last_business_day_mon_to_sat`. Check the bank's own definition before signing.
- **The day may end early.** `deadline_time` is a cut-off on the deadline day, Sydney time, such as 17:00. Null means
  we have no checked time, not that midnight is safe. "Before the last day" is `second_last_day`.
- **The money may go elsewhere.** Purchases, and sometimes the deposit, happen on a linked account (BOQ, ME, ING).
- **Closed accounts vanish from bank lists** but people still hold them. ING Savings Maximiser closed on 1 December
  2026. `data/known_products.json` remembers every ID so we keep asking. Accounts that closed before our first run
  can't be discovered: add their IDs to `config/seed_products.yaml`. Banks needn't keep closed products up to date.
- **Don't trust `lastUpdated`.** Some banks refresh it daily. Compare content.
- **Base + bonus isn't always the total.** Up stacks two bonuses, MyState publishes one twice, Revolut's intro rate
  is already a total. `headline.total_rate` is null, with a reason, whenever the sum is doubtful.
- **Percentages:** Traditional Credit Union writes 2.25 for 2.25%. This is decided per bank, never per rate.
- **User-Agent:** about 39 banks block Python's default. Keep ours.
- **Versions:** some banks answer 406 unless `x-v` matches exactly, so `fetch.py` tries each version in turn.
- **One products file, on purpose.** Per-bank files would let hosting logs show which banks someone uses.
- **Bank wording is quoted unchanged,** including banks' own typos and dashes. Only our own text follows the style.
