# Roadmap

Pace: about 4 to 5 hours a week. Months are targets, not promises. Each gate decides whether the next milestone
starts.

## M1: data pipeline (December 2026)

**Goal:** prove public data can drive the app, and measure how much hand-checking it needs.

- [x] Fetch every bank on the CDR Register, politely and with version negotiation
- [x] One documented format with JSON Schema, plus data-quality flags
- [x] Change detection, last-good-copy fallback and safety stops
- [x] Override files, drafted for every survey account that needs one
- [x] Daily job and GitHub Pages
- [x] Survey of 30 accounts: [reports/survey.md](../reports/survey.md)
- [ ] A person checks the drafts against bank pages and records the minutes. Not done: see the gate decision below

**Data gate:** at least 25 of the top 30 accounts become accurate checklists with under 15 minutes of curation each.
If it fails: cover fewer banks, or look at a commercial data supplier.

**Decision, 24 December 2026:** Dmytro chose to go ahead without the timed checks. 29 of the 30 accounts are signed off
against the bank's page, most of them as assisted checks. How long a person takes was never measured, so the gate was
waived, not passed. Virgin Money Grow Saver waits on the bank to confirm its balance cap.

## M2: iPhone app core (January 2027)

Native SwiftUI, in a new private repo.

- A local Swift package, `RateKeeperCore`, for pure logic: deadlines, checklists, streaks and rate comparison. It is
  tested with JSON fixtures that an Android version could reuse
- Product picker, including accounts closed to new customers
- Condition checklist. Accounts marked `needs_override` show the bank's wording and a link instead
- Local month-end reminders, at 9am, 3 days and 1 day before each account's own deadline, worked out in the product's
  time zone. Tested across every month end and daylight saving change
- Respect iOS's limit of 64 pending local notifications: 2 or 3 per account, rescheduled on every launch
- "As at" time, bank link and disclaimer on every screen that shows a rate

## M3: the fun part, then testers (February 2027)

- Pixel jar, streaks and badges. Rates, dates and dollars always use the system font
- Lock Screen widget with discreet mode
- Rate-change alerts, compared on the phone with `changes.json`. Moves marked `unusual` are held back
- TestFlight to 10 to 20 friends (needs the paid Apple Developer Program)

**Fix from the prototype before testers see it:** "Never miss your bonus interest" and "Bonus secured" promise too
much; a missed month needs a grace option; and the "follow 4 accounts" badge rewards buying Plus rather than a habit.

## M4: Plus and the App Store (March to April 2027)

- Plus through RevenueCat, with an anonymous ID. The paywall shows price, period, renewal and how to cancel, with no
  countdowns
- App Store launch, Australia only

**Before launch:** final name cleared and in place; written clearance on file before taking any money; privacy policy
and terms published.

**Open question:** the brief calls for an independent review of the wording and rate screens before launch. A later
decision moved one-off costs to after launch. The two need reconciling before this milestone starts. At a minimum,
review the rate screens first.

**Launch gate, about 8 weeks after launch:** at least 100 people actively following an account and at least 3 paying
for Plus. If it fails: keep the app free.

## M5: Watch app and complications (May 2027)

- Watch checklist, complications and Smart Stack
- Until then, iPhone reminders already reach the Watch when the phone is locked

## M6: decide on Android and the UK (gated)

Only if the launch gate passes.

- **Android:** Kotlin and Jetpack Compose screens, reusing this repo's JSON, schema and fixtures
- **UK:** there is no public savings product API there, so it means curating or licensing data. Cost that first

## All the gates

| Gate | When | Pass | If it fails |
|---|---|---|---|
| Data | December 2026 | 25 of 30 accounts accurate, under 15 minutes each | Cover fewer banks or consider a data supplier |
| Name | December 2026 | Australian trade mark search clear in Classes 9, 36 and 42 | Rename before spending on branding |
| Demand | 2 weeks after the first forum posts | At least 10 waitlist sign-ups | Pause and rethink before building the app |
| Clearance | Before taking any money | Confirmed in writing | Keep everything free |
| Launch | About 8 weeks after launch | 100 active followers and 3 paying subscribers | Keep it free |
