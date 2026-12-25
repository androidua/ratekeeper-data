# Decisions

What was chosen, why, and what was turned down, so settled questions stay settled.

## Data

| Decision | Why |
|---|---|
| Official CDR product APIs only | Banks must publish this data free. CDR Rule 2.6 says they can't restrict how product data from these APIs is used. That position still needs confirming with CDR Support |
| Remember every product ID ever seen | Banks only list accounts open to new customers. ING Savings Maximiser left the list on 1 December 2026, but people still hold it |
| Compare content, not `lastUpdated` | Some banks refresh that date daily without changing anything |
| Cross-check the bank's wording against its structured data | Several banks structure one rule and mention another only in text. A checklist that is nearly right costs someone a month of interest |
| Only a signed override is published | Drafts are guesses. In testing, automatic guesses misread NAB's marketing line as a rule and picked the wrong deadline for Westpac Life |
| Assisted checks are allowed, and labelled | From 23 December 2026 Claude may compare a draft with the bank's page when Dmytro asks, and he approves it. The file says `check_method: assisted`, and it doesn't count towards the data gate |
| Cut-off times are a separate field, `deadline_time` | Some banks stop counting before midnight, such as 5pm. In label text only, a reminder could be late. It comes only from a checked override, in Sydney time, and stays empty when we have no checked time |
| The data gate was waived, not passed | On 24 December 2026 Dmytro went ahead with 29 of 30 accounts signed and none timed. The disclaimer and the feedback form are the safety net for mistakes. The time a check takes is still unmeasured, so watch it as accounts are rechecked |
| Saturday-counting banks get their own deadline, `last_business_day_mon_to_sat` | St.George's terms count Monday to Saturday as business days, so in a month that ends on a weekend its last business day is the Saturday. With Monday to Friday the app showed the Friday, a day early. A new value, rather than a new field, makes an older app show the bank's wording instead of a wrong date (schema 1.2.0) |
| Overrides can't contain rates | Rates change and override files don't, so a stored rate would go stale without anyone noticing |
| Withhold a total when the sum is doubtful | Up stacks two bonuses, MyState publishes one twice, and some intro rates are already totals |
| Choose the 30 survey accounts by household deposits (APRA) | CDR data says nothing about popularity. Size is neutral; choosing by rate would be a ranking |

## Pipeline

| Decision | Why |
|---|---|
| Python with uv | Easy to read, and one tool handles Python, packages and commands. The early notes suggested TypeScript; the kickoff chose Python |
| GitHub Actions in a public repo | Free minutes, and anyone can see how the data is made |
| Schedule in `Australia/Sydney`, not UTC | GitHub added time zones to schedules in 2026, so 5:30am stays 5:30am through daylight saving |
| One `products.json` for everyone | The brief suggested one file per bank. Hosting logs would then show which banks a person uses |
| `public/` is built, not committed | It can be rebuilt from `data/` and `overrides/` at any time. Committing it would store everything twice |
| Commit a readable snapshot daily | Git history becomes a rate history, which banks don't publish |
| Neutral Python package name (`cdr_savings`) | The app will be renamed. Only `config/project.toml` and the repo name mention it |

## Rejected

| Alternative | Why not |
|---|---|
| **Expo (React Native)** | Watch complications and widgets must be written in SwiftUI anyway. This would mean JavaScript, Swift and a bridge between them |
| **Flutter** | Same problem, and its Apple Watch packages are immature |
| **Kotlin Multiplatform** | Its watchOS support was still beta when checked in November 2026, and Watch screens need SwiftUI regardless. The shared logic is only a few hundred lines, so porting it later is cheaper |
| **Cloudflare Worker for the fetch** | The free tier allows 50 outgoing requests and 10 ms of processing per run. A full fetch makes close to 1,000 requests |
| **Scraping bank websites** | Not allowed by our rules. Websites have their own terms, and Rule 2.6 only covers data from the APIs |
| **A server database of user data** | An unnecessary privacy risk. A list of who banks where is sensitive, and the app works without one |
| **Per-user push notifications** | They would need a server that knows which accounts each phone follows. The phone compares the public file itself |
| **Publishing automatic guesses** | See "only a signed override is published" above |

## Still open

- **GitHub organisation or final repo name.** Renaming or moving the repo changes the GitHub Pages address, and Pages
  doesn't redirect. Settle both before the first TestFlight build.
- **Licence for the code.** There is no licence file, so by default others can read the code but not reuse it.
