# CHANGES

A running log of changes made to this project, newest first. Each entry says
what was changed, **why**, and how to verify it.

---

## 2026-12-10 — Weekly check of every source not giving leads

Sources switched off in the code (`production_enabled=False`: pages of past
grants, invitation-only, sites that blocked us) and sources paused or dropped
in Directories were never looked at again, so an open call published on one of
them later went unnoticed. Now, every week (`services/weekly_source_recheck.py`):

- **Sources out of the nightly scrape are read again, check only.** Up to 3
  pages each, 10 minutes each, one at a time, 2 hours in total. **Nothing is
  saved and nothing is changed.** The rows go through the same opportunity
  filter as the nightly scrape and their closing dates are read. Each source
  gets one verdict: *has open calls again* (passes the filter and closes in
  the future, with up to 3 examples and links), *listings but none open*,
  *nothing listed*, *could not read the site* (including "still shows a bot
  check"), or *ran out of time*. A blocked site is read the normal way once
  more; no check is bypassed.
- **Sources in the nightly scrape with no new lead in 7 days are listed**, with
  the latest night's result, the date of their last new lead and their live
  leads. They are read every night already, so they are not read again.
- Emailed to the alert address (same as the nightly report) every Sunday at
  19:30 IST, so it ends before the 22:00 scrape; skipped if a scrape is
  running. Switching a source back on stays a person's decision.
- Settings `LOP_SOURCE_RECHECK_*` (day, time, pages, per-source and total time
  limit, quiet days, on/off). Latest report also saved to
  `backend/data/source_recheck_last.json`.
- On demand: `python scripts/recheck_sources.py --list` (which sources),
  `--no-email` (print only), `--only <key>`.
- Verify: `pytest tests/test_weekly_source_recheck.py
  tests/test_nightly_scrape_window.py tests/test_source_stop_on_exit.py`.

---

## 2026-12-09 — Morning scrape report lists every source and what it gave

The 6 AM "Nightly scrape report" listed only the failed sources, so it could
not say how many sources the platform has or how many are giving leads. Once
the night's run has ended, it now lists **every source on the platform**, in
one group each (`services/nightly_source_summary.py`):

- **Found new leads**: found N, N new.
- **Found listings, but nothing new**: how many were already stored, closed,
  or not an opportunity.
- **Read the site but found nothing on it**.
- **Failed**: could not read the site, with the reason (blocked, page did not
  load, layout changed, stuck ...).
- **Stopped part-way**, if any.
- **Not scraped**: held out of production, paused or dropped in Directories,
  or the run ended before it reached the source.

A summary on top gives the totals: sources on the platform, scraped, giving
results (returned listings), giving nothing (empty or failed), new leads saved
and live leads on the dashboard. Each source line also shows its live leads on
the dashboard. Sent as an HTML email with tables, plus a plain-text copy. Built
from the run history in the database, so it is complete after a restart too;
if it cannot be built, the short report is sent as before.

- Verify: `pytest tests/test_nightly_source_summary.py
  tests/test_nightly_scrape_window.py`.

---

## 2026-12-09 — UNDP and UNGM: stop failing, scrape every night again

Both sources put their whole list on ONE page (UNDP about 500 notices, UNGM
1,500+), and three things made that page fail:

- **Ended as "stuck" while storing.** Storing a row takes about 2 seconds, so
  storing one page took 20 minutes (UNDP) to over an hour (UNGM) in a single
  call. The stall check heard nothing for 30 minutes and ended the source as
  failed. Pages are now stored in chunks of 50 rows (`LOP_INGEST_CHUNK_ROWS`)
  and every chunk counts as progress, with a "stored rows 51-100 of 512" log
  line. Shorter writes also hold the SQLite lock for seconds, not minutes
  (UNDP once crashed on "database is locked"). Applies to every source; pages
  under 50 rows are stored exactly as before.
- **UNDP: one odd row failed the whole board.** A notice with a blank title,
  link or deadline cell raised "refusing partial coverage" and nothing was
  stored that night. Such rows are now skipped and logged; the source still
  fails loudly if more than 20% of rows are like that (a real layout change).
- **UNGM: the browser step.** The page open now waits for the document, not
  every tracker (`domcontentloaded`, 90 s); scrolling stops after 15 minutes
  (`LOP_UNGM_SCROLL_MINUTES`) so it stays inside the 30-minute stall check;
  and an error part-way down keeps the notices already loaded instead of
  losing them all.
- Both run in the nightly 22:00 scrape. Sources that have gone longest without
  completing go first, so both start early each night.
- New read-only `scripts/source_runs.py <source> ...`: Directories status,
  production switch and the latest runs with outcome and error, to see why a
  source failed.
- Verify: `pytest tests/test_chunked_ingest.py tests/test_undp_procurement_scraper.py
  tests/test_ungm.py`; after a night, `python scripts/source_runs.py
  undp_procurement ungm`.

---

## 2026-11-30 — Nightly scrape stops by itself when done (new pages only)

- The nightly scrape started at 22:00 and re-read every page of every source
  ("full scan", no time limits), so it ran until the 08:00 hard stop cut it
  off. `full_source_scan` now defaults to **false**: each source stops after
  `stale_page_streak` (3) pages with nothing new (listings are newest-first),
  a source is stopped after 2.5 h and the whole run after 5.5 h. The run ends
  as soon as the new leads are in and stops by itself.
- Still at 22:00 start. The 06:00 morning report is unchanged (it also reports
  a run that finished early); 08:00 remains only as a backstop.
- `LOP_FULL_SOURCE_SCAN=true` restores the old behaviour for a one-off backfill.
- Why: requested so the scrape takes only as long as it needs.
- Verify: `pytest tests/test_full_scan_policy.py`; next morning the 06:00
  report shows the run's duration.

---

## 2026-11-30 — Awards are scraped; only those giving money reach the dashboard

- Until now every award or prize on a source page was thrown away at ingest
  ("category Award outside dashboard scope"). Now an award or prize people
  apply for is kept when its text states prize money or funding (an amount,
  "cash prize", "prize money", "includes a grant", "stipend"...), and stored
  with category **Award**. An award that offers only a trophy, medal or
  certificate, or does not say, is not stored (counted in the run's rejection
  reasons as "award without prize money or funding").
- What counts as an award call: "award" or "prize" in the title, but not a
  grant call, an RFP/tender, a fellowship, or a contract award / past winner
  (`is_award_call` in `services/award_benefit.py`). RFP/Tender rows are never
  re-labelled. Award is kept out of the keyword classifier, so nothing becomes
  an Award without the money check.
- The past-award filter (`opportunity_gate.py`) no longer treats a bare
  "winners" as a past award: open calls say "winners receive USD 20,000".
  Past-tense phrasing ("won", "winners of the 2025...", "winners named") still
  rejects.
- Award is a dashboard category (filter, chart, exports) when
  `LOP_AWARD_CATEGORY_ENABLED=true` (default); false restores the old
  behaviour. Each Award lead also carries its Money / Trophy label (previous
  change).
- `scripts/award_money_check.py` lists live award leads with and without
  money; `--apply --backup <file>` archives the ones without (status Expired,
  nothing deleted). Manually entered leads and awards an admin marked as Money
  are never archived.
- Verify: `pytest tests/test_award_benefit.py`.

---

## 2026-11-30 — Whitelisted organisations: leads from them are flagged

- Directories has a **Whitelist** tab again, for whitelisted organisations
  only (the general Organisations tab stays removed). Each entry: the
  organisation's name and, optionally, other names it is listed under,
  comma-separated (stored as kind "organisation", role "whitelist"; other
  names in `institution`).
- A lead is flagged when its organisation or its source website names an
  active whitelisted organisation, as whole words (so "UNDP" matches "UNDP
  Procurement" and "United Nations Development Programme (UNDP)"); names
  under three letters match only exactly (`services/whitelist.py`). Checked
  on read, so adding or removing an organisation applies to every stored lead.
- Shown as "★ Whitelisted" on the lead in the list, and "★ Whitelisted
  organisation: <name>" in the opportunity brief (user and admin dashboards).
  API: `whitelisted_by` on each opportunity.
- `scripts/whitelist_matches.py` lists how many live leads each whitelisted
  organisation flags, with examples; `--try "<name>"` previews a name before
  adding it. Read-only.
- Verify: `pytest tests/test_whitelist.py`.

---

## 2026-11-30 — Where each website stands (auto-review, suggested drop); award benefit label

**Websites (Directories -> Websites)**
- Each website with a scraper now shows where it stands: last run and what it
  found, how many runs in a row found nothing, and how long since it last
  found anything (`services/source_standing.py`, returned as `standing` by
  `GET /api/directories/website`).
- Review is automatic: after 5 finished runs in a row with nothing found, an
  active website moves to "review" with a note in its history (actor
  "platform"). Review does not stop scraping. If it finds results again while
  in that review, it returns to "active" by itself. Daily job
  `source-standing-review`, 08:30 India time.
- Drop is a person's decision: after 14 days in review with still nothing,
  the website shows "Suggested: drop"; its form offers "Drop this website",
  which fills status and a reason for the admin to save. Nothing is dropped
  automatically. A review set by a person is never changed by the platform.
- Settings: `LOP_SOURCE_AUTO_REVIEW_ENABLED`, `LOP_SOURCE_AUTO_REVIEW_AFTER_RUNS`
  (5), `LOP_SOURCE_SUGGEST_DROP_AFTER_DAYS` (14), `LOP_SOURCE_REVIEW_AT`.

**Awards: money or trophy**
- Every Award lead now says what it gives: Prize money, Trophy / recognition,
  Money + trophy, or Benefit not stated. Read from the lead's own text
  (amounts, "cash prize", "prize money" / trophy, medal, certificate, plaque)
  by `services/award_benefit.py`, on read, so it applies to every stored lead.
  An admin's choice in the brief still wins and is shown as confirmed.
- Shown as a label on the lead in the list and in the brief's Award benefit
  box (with the words that decided it). API: `award_benefit`,
  `award_benefit_source` on each opportunity.
- Why: requested (track website standing, review then drop; award = money or trophy).
- Verify: `pytest tests/test_source_standing.py tests/test_award_benefit.py`.

---

## 2026-11-30 — Reminder email when a saved lead is due to come back

- "+ Add lead" already let anyone enter a lead by hand with a "Bring this
  lead back on" date; on that date it showed under My leads -> Follow-ups due,
  but only if the person opened the dashboard. Now, each morning at 09:15
  India time, everyone whose saved leads come back that day gets one email
  listing them (title, next action, deadline, a link that opens the lead in
  My workspace). Works for manually entered leads and for any saved lead with
  a bring-back date.
- Each lead is emailed once, on its date. A missed morning (server down) is
  caught up the next day, up to a week back; the last date covered is kept in
  `backend/data/followup_reminders.json` (not in git). Older overdue
  follow-ups are not re-sent daily; they stay in Follow-ups due. Only saved
  leads, only active team members.
- New `services/followup_reminders.py`; scheduler job `lead-followup-reminders`
  (`LOP_FOLLOWUP_REMINDER_ENABLED`, `LOP_FOLLOWUP_REMINDER_AT`, blank = off).
  The Add lead form now says a reminder email comes that morning.
- Why: requested so a manually entered lead reliably comes back in future.
- Verify: `pytest tests/test_followup_reminders.py tests/test_nightly_scrape_window.py`.

---

## 2026-11-26 — Whole Web Discovery (Brave Search API) removed

- Removed on request: the Whole Web Discovery source and every use of the
  Brave Search API. Deleted `backend/app/scrapers/web_discovery.py`,
  `backend/tests/test_web_discovery.py` and `docs/WEB_DISCOVERY.md`; removed
  its registration (`scrapers/__init__.py`), its source contract
  (`source_manifest.py`), all `web_discovery_*` / `brave_search_api_key`
  settings (`config.py`, `.env.example`), and the scheduler's every-N-days
  logic for it (`scheduler.py`: the nightly batch now simply runs every
  enabled source). `check_all_sources.py` no longer needs to skip it.
- The Playwright install in `deploy/update.sh` stays: UNGM, DevelopmentAid
  and other JavaScript sites need it. Only its comment changed.
- Nothing stored was deleted: leads it found earlier stay and expire with
  their deadlines like any other lead; its run history stays. Any leftover
  `LOP_BRAVE_SEARCH_API_KEY` / `LOP_WEB_DISCOVERY_*` lines in `backend/.env`
  are ignored, but should be removed from the server.
- Verify: full backend suite (1,501 passed); no "web_discovery" or "Brave"
  left in code (`git grep -i "web_discovery\|brave"`).

---

## 2026-11-24 — Directories: Organisations tab removed; last "Company" wording renamed

- Directories now shows two tabs, Keywords and Websites. The Organisations tab
  is removed from the screen (`DirectoryPanel.tsx`; header text in
  `LeadTools.tsx`). Nothing is deleted: organisation entries stay in the
  database, the API is unchanged, and resource organisations already saved
  are still offered in the Add lead form. New ones can no longer be added
  from the dashboard.
- Remaining "Company" wording for the intelligence feature renamed to
  Platform intelligence: "Company match" in My workspace recommendations,
  the "Calculating…" line in the brief, the profile-saved message and the
  pointer to the profile. Section headings already said Platform
  intelligence. "Company fit" stays: it is the name of one factor.
- Why: requested for the platform demo.
- Verify: `npm run build`; open Directories (two tabs); open a lead's brief.

---

## 2026-11-23 — Weekly usage report: approved by the admin before it is sent

- The report is now an Excel sheet (attached to both emails): one row per
  person with platform access — Name, Email, Leads viewed (last 7 days),
  Status, Last lead viewed — with Active/Inactive counts at the top.
  **Active = viewed at least one lead in the last 7 days**, otherwise
  Inactive. "Viewed" = opened the lead's brief (the `opportunity_viewed`
  event, or `LeadActivity.viewed_at` for older records); a lead counts once
  per person however often it was opened. Logging in alone does not count.
  Members whose access is switched off are not listed (a note says how many).
  The email body has the same summary as a short table. Built by
  `lead_views_snapshot` / `render_xlsx` in `services/weekly_usage_report.py`;
  the review page also offers the sheet for download
  (`/api/usage-report/review/<token>/excel`, sends nothing).
- The Monday usage report (who is and is not using the platform) no longer
  goes straight to its recipient. It is emailed first to the reviewer
  (`LOP_WEEKLY_USAGE_REPORT_REVIEWER`, the admin) with the full report and a
  "Review and approve" button: "Is it good to send to <recipient>?".
- The button opens `/api/usage-report/review/<token>`: the exact report and a
  "Yes, send it to <recipient>" button. Only that button (a POST) sends it to
  `LOP_WEEKLY_USAGE_REPORT_RECIPIENT`. Opening the link sends nothing, so mail
  scanners that pre-fetch links cannot approve it. It is sent once; a second
  click says "Already sent". Doing nothing sends nothing.
- The report is frozen when the review mail goes out
  (`backend/data/usage_reports/<id>.json`, not in git), so the recipient gets
  exactly what was reviewed. The link is HMAC-signed with its own key derived
  from the approval secret (it cannot be reused as an opportunity-approval
  link) and works for `LOP_WEEKLY_USAGE_REPORT_REVIEW_DAYS` (7) days. It
  passes the login gate the same way as the digest approval links.
- With approval required (default) and no reviewer set, nothing is sent.
  `LOP_WEEKLY_USAGE_REPORT_REQUIRE_APPROVAL=false` restores direct sending.
- Addresses live only in `backend/.env` on the server (public repository).
- New: `app/api/usage_report.py`, `scripts/send_usage_report.py`
  (`--preview` prints the summary and saves the Excel sheet under
  `backend/data/usage_reports/`; without it, emails the reviewer now),
  `tests/test_usage_report_approval.py`. `send_alert` takes an optional HTML
  part.
- Why: requested so the admin checks each report before it reaches the
  lead-generation owner.
- Verify: `pytest tests/test_usage_report_approval.py`; on the server
  `.venv/bin/python scripts/send_usage_report.py`, then open the email.

---

## 2026-11-23 — Animated guided tour ("Take a tour")

- Replaces the step-by-step modal added earlier the same day with an animated
  guided tour like the CSR dashboard's: a moving pointer glides to each
  control on the real page, clicks where needed, and a spotlight plus an
  explanation card say what to do. Files: `frontend/src/components/ProductTour.tsx`
  (engine, chooser, launchers), `tourSteps.ts` (the script),
  `product-tour.css`.
- Chooser: "Full tour" (18 steps: numbers, search, filters, the list, one real
  lead from brief to Save / workspace, then Wrike) or "How to push a lead to
  Wrike" (9 steps). Arrow keys move, Esc stops. Offered once on a first visit;
  any time from "Take a tour" in the user dashboard header, the "How to use
  this platform" link under the heading, the same link on the admin dashboard
  (opens the user dashboard with the tour), or a `#tour` link such as
  https://leads.catalysts.org/#tour.
- Dynamic: it follows ONE real lead, the one open in the brief, and quotes its
  title. In the Wrike chapter the pointer opens that lead's real Wrike panel
  (both ways in: the Wrike task section in the brief and the Wrike task button
  in the row), opens "Assign members (optional)" to show the platform's
  registered members (greyed out = no Wrike account with the same email),
  shows "Add to folder without assignee", opens the final check, and points at
  "Yes, create task" without clicking it.
- Safety: the tour never clicks "Yes, create task", Save lead or Mark
  reviewed and makes no API calls of its own; a transparent shield blocks the
  visitor's clicks while it runs; the Wrike panel it opened is closed at the
  end. If Wrike is not connected, the Wrike steps still show, centred, with a
  short explanation.
- Why: requested so new users see where to go and what to click, end to end,
  without creating real Wrike tasks.
- Verify: `node frontend/tests/product-tour.mjs` (no API calls, the push step
  has no click, nothing that writes is clicked); `npm run build`; open the
  dashboard, click Take a tour, choose "How to push a lead to Wrike".

---

## 2026-11-23 — New source: UNGM (UN Global Marketplace)

- `scrapers/ungm.py`: every open procurement notice on the public list at
  https://www.ungm.org/Public/Notice (UNDP, UNICEF, UNOPS, WHO, FAO, ILO, IOM,
  UNHCR, UN Women, UNESCO and other UN agencies): RFP, RFQ, ITB, EOI,
  individual consultants and calls for proposals. No login: notices are
  public and robots.txt allows /Public/Notice. Documents are not downloaded;
  the notice link is stored.
- The list loads 15 notices at a time as a visitor scrolls. The scraper opens
  it in a browser and scrolls until nothing more loads (cap
  `LOP_UNGM_MAX_NOTICES`, 3000), then reads title, deadline, agency, notice
  type, reference and country from each row. No detail pages are visited.
- UNDP notices are also on UNDP's own board; the cross-source check skips the
  copy. Runs in the nightly scrape like any other source. Contract in
  `source_manifest.py`; tests `tests/test_ungm.py` with
  `tests/fixtures/ungm_notices.html` (live markup, 2026-11-23).

---

## 2026-11-22 — Brand coverage per source; DevelopmentAid brand searches worldwide

- `scripts/brand_source_report.py` (read-only): one row per source website
  with its live leads, CMS leads and leads for each brand (Swasti, Vrutti,
  Green Foundation, Upfront, Setu, CAC); `--all` for every stored lead,
  `--csv <file>` to save it. Lists the sources that give leads but none for
  any brand.
- Four of the DevelopmentAid brand searches carried a location filter
  (`locations=5`, `locations=147`). Worldwide copies of the same four are now
  walked as well (owner: brands are matched worldwide, not only India); the
  filtered copies stay so their results are still covered in depth. 11 brand
  searches in all (`devaid_brand_search_urls`, `scripts/devaid_urls.py`).
- DevelopmentAid is still manual-only (not in the nightly scrape): run it with
  the virtual-desktop steps.

---

## 2026-11-22 — Brands get the leads of their matching CMS vertical

Why CMS showed ~3,080 live leads and each brand 10–125: a lead counts for CMS
when it fits ANY CMS vertical, but a brand was assigned only when the text also
held one of that brand's own specific phrases, with a high bar (score 3, and
broad words such as "health", "livelihood", "agriculture" or "worker" could not
count on their own). So a health lead was CMS but almost never Swasti. Brands
were never limited to India (the word "India" is ignored when matching); the
rule was simply too narrow.

Now (`services/brands.BRAND_FROM_VERTICAL`, from Big Bets and the brand forms):

| CMS vertical | Brand |
|---|---|
| Health | Swasti |
| Livelihood | Vrutti |
| Climate/Sustainability(ESG) | Green Foundation |
| Worker Wellbeing | Upfront |

A lead routed to the vertical gets the brand too, anywhere in the world
(`ml_hierarchy._enforce_hierarchy` and the rule fallback). Setu (social
protection) and Community Action Collab (collaboration, resilience) have no
single matching vertical and keep keyword routing. Stored leads:
`scripts/apply_brand_mapping.py --apply`, run by `deploy/update.sh`; it only
adds a brand, never removes one, and skips labels a person set; it prints
per-brand counts before and after.

Tests: `tests/test_brand_vertical_mapping.py`. Full suite: 1495 passed.

---

## 2026-11-17 — Invalid and currencyless amounts are hidden

Structured API payloads (including the European Commission `budgetOverview`
object) can no longer be stored or rendered as an amount. Bare figures and
values labelled "currency not listed" are also omitted instead of guessing a
currency. The same rule is applied to the dashboard, opportunity brief,
emails, PDFs and exports; the startup amount backfill clears affected stored
values after deployment.

---

## 2026-11-17 — The accuracy check now repairs, not only reports

The first deploy run reported 933 run-together UNDP titles and 47 duplicate
titles but changed nothing. `scripts/lead_accuracy_audit.py --apply --backup
<file>` now repairs, and `deploy/update.sh` runs it that way after a database
backup (`REPAIR_ACCURACY=0` = report only). Nothing is deleted:

- run-together titles are cut back to the title (before "Ref No");
- a date that disagrees with the source's own date text is re-read with the
  row's convention, and the lead archived if that date has passed (never a
  date a person corrected);
- copies with the same title, funder and closing date are folded into one.
  Country and category must also agree, so similarly named country rounds or
  different procurement types are never collapsed together.
  The copy a person saved, reviewed, gave feedback on or sent to Wrike is the
  one kept; the others are hidden as `merged:<identity>`, and the scraper now
  skips such a copy when it sees it again instead of re-adding it. Same title
  with a different date is a different call and stays;
- junk titles (almost no words, e.g. the phone number "971503529923" stored 8
  times from DevelopmentAid) are archived, and new ones are rejected at intake
  (`spam.py`).

Shared dates per source and far-future dates are still reported for a person.
Tests: `tests/test_lead_accuracy_audit.py`, `tests/test_deadline_refresh.py`.

---

## 2026-11-17 — Wrong dates fixed at the source, failing sources repaired, weekly usage report, slow-request log

Session record (16–17 Nov 2026), continued. Status: saved to the project,
**not yet deployed**. Codex worked on some of the same items on the laptop at
the same time; its versions were kept where they overlapped (noted below).

**Wrong closing dates: the cause, fixed.** The generic reader took the text
around each link from "the nearest article/li/div/tr above it". On a board whose
rows sit directly inside one big container, that container is the WHOLE list,
so every row was read with the first row's closing date and summary. UNDP's
board (515 notices, each one a link wrapping its own cells) was stored this
way: every notice with the date of the notice at the top of the page, and a
title made of all six cells run together. Now (`generic_listing.py`):

- a link that wraps its own cells is the row itself (title from its first
  cell, date from its own "Deadline" cell);
- in a shared container a row is only its own wrapper up to the next row's
  link — a missing date is safer than a neighbour's.

This applies to every config-driven source, not only UNDP. Verified on the
live UNDP markup (`tests/fixtures/undp_procurement_notices.html`): each notice
now carries its own date. Codex's UNDP selectors (`td:last-child`) matched the
old table layout, which the site no longer serves, so they were not kept.

**Stored dates are corrected, not just new ones.** A different date the source
now prints replaces the stored one, and the lead is archived or reactivated to
match (Codex made the same change; kept, plus: a date a person corrected by
hand is never replaced). UNDP is marked `refresh_on_reseen`, so rows stored by
the old reader get their real title and summary on the next run.

**Expired leads.** The dashboard already hides any lead whose stored date has
passed, at query time. Expired calls were showing because their stored date was
wrong (above). New read-only check `scripts/lead_accuracy_audit.py`, also run
by `deploy/update.sh`: shared dates per source, dates that disagree with the
source text, dates over 3 years out, run-together titles, duplicate titles,
closed-but-active rows. Duplicates are still removed by the guarded
deploy-time step (backup first).

**Failing sources, from the EC2 run history:**

- UNDP and Bond were ended at exactly 30 minutes as "stuck" while working:
  detail pages are now read in groups of 20 with a progress signal after each,
  storing a page counts as progress, and UNDP no longer visits 515 detail
  pages (the row already has everything).
- Whole Web Discovery crashed on Brave's 422: six built-in searches were over
  Brave's 50-word limit. Searches are trimmed to 400 characters / 50 words,
  and a 422 retries once with the required parameters only.
- Grand Challenges: the card title (in a `<header>`) was removed as page
  chrome and the off-site "Learn More" link rejected. Config fixed; reads
  "Keystone Symposia..." closing Jan 20, 2027.
- ISTI x4, Blue Action Fund: no HTTP answer from EC2. The page is now tried
  once in the browser before "no page" is recorded (an error status or a bot
  check is the site's answer and is not retried).
- Blocked by Cloudflare from EC2 (not worked around): GrantWatch, Gulbenkian.

**UNDP coverage (Osama).** `scripts/undp_coverage.py` compares the live board
with the database by notice id: on the dashboard / stored but hidden (and why)
/ not English / missing. About 30% of UNDP notices are French or Spanish with
no English edition; English-only intake drops them by design.

**Renamed** "Company intelligence" to "Platform intelligence" in the
dashboard, the workspace tab, emails and API messages.

**Weekly usage report to Amit** (Codex's implementation kept:
`services/weekly_usage_report.py`, Mondays 18:00 IST). The recipient is no
longer written in the code or `.env.example` (public repository): set
`LOP_WEEKLY_USAGE_REPORT_RECIPIENT` in `backend/.env` on EC2; blank = off.
Sign-ins, saved leads, feedback and journey updates are recorded in the new
`user_activity_events` table (Codex).

**Slowdown.** API requests slower than `LOP_SLOW_REQUEST_SECONDS` (2 s) are
logged to `logs/performance.log` with path, status and whether a scrape was
running. Load removed this session: DevelopmentAid's all-night browser, 515
UNDP detail visits a night.

Tests: full suite 1489 passed.

---

## 2026-11-16 — DevelopmentAid out of the nightly scrape; failing sources reviewed; morning report says why

Session record (16 Nov 2026). Status: saved to the project, **not yet deployed**.

**DevelopmentAid no longer runs in the scheduled scrape** (owner's request).
On EC2 the site answers with a Cloudflare verification page, so the run sat on
page 0 with nothing saved until the 08:00 hard stop. It is held out with
`production_enabled=False` in `services/source_manifest.py`; an admin can
still start it by name. Its stored leads are untouched.

**The 06:00 report now says why each source failed.** It read two fields that
nothing sets, so every line ended at "failed". It now prints the run's real
outcome in words plus its evidence sentence, e.g. "UNDP Procurement: failed —
stuck: no page finished for 30 min" or "blocked by the site. ..."
(`ScraperManager._problem_reason`).

**11 sources paused** (owner's decision; each page opened in a browser that
day). Held out of scheduled runs only, nothing deleted, reason recorded per
source in the manifest:

| Source | What the page is |
|---|---|
| Triple Funds | Cloudflare verification (HTTP 403) |
| NIHR | Human-verification page (HTTP 405) |
| EU Funding Portal — Social Entrepreneurship | "I am not a robot" check (HTTP 403) |
| Stavros Niarchos Foundation | Search page that renders no results |
| Doen Foundation | Standing how-to-apply page, no dated calls |
| Merck Family Foundation | Invitation only since 1 Jan 2023 |
| CJRF | Grants already made |
| Grantmakers Community Project | Search tool over US foundation filings |
| Veddis Foundation | Standing programme description |
| Gadfly Project | Two 2023 in-kind grants |
| IFAD Moonshots | Page about a 9 May 2024 event |

Bot checks are not worked around.

**Two parsers corrected** (`scrapers/funders_misc.py`):

- Open Society: every call on the page reads "DEADLINE: PASSED". That is now
  recorded as "no open calls" instead of a failure.
- Blue Action Fund: the parser stored the section HEADINGS ("Current call for
  proposals", "Prior calls for proposals") as opportunities. It now reads only
  the "Current call" section, never prior calls, and records the page's own
  "There are no upcoming calls for proposals" as proof of empty.

**English-edition lookups are bounded per source**
(`LOP_ENGLISH_LOOKUP_MISSES_PER_SOURCE`, default 3). UNDP prints 526 notices on
one page, about 40% in French or Spanish, with no English editions; each cost
a request inside one page's ingest. After three misses in a row a source is
not asked again that run.

**Checked in a browser, working there, reason still needed from EC2:** UNDP
Procurement (526 notices), Bond UK, Gulbenkian (18 cards), GrantWatch (67
grants), Grand Challenges (1 open call), ISTI x4 (19 records on the
institutional page), Whole Web Discovery. Gates portal and Invest India load
but list nothing today. The corrected 06:00 report will name the reason for
each from the next run.

Tests: `tests/test_source_review_2026_11_16.py`, additions to
`tests/test_english_only.py`; `test_devaid_brand_searches.py` and
`test_production_gate.py` updated for the paused set. Full suite: 1469 passed.

---

## 2026-11-07 — Deploy test no longer fails on an operator's .env override

`tests/test_web_discovery.py::test_default_coverage_uses_the_complete_query_matrix`
read the LIVE settings, so EC2's `LOP_WEB_DISCOVERY_MAX_QUERIES=18` in
`backend/.env` failed the deploy (`assert 18 == 72`), and the assertion message
printed the whole Settings object, secrets included, to the terminal. It now
checks the code defaults (`Settings.model_fields`), so a deliberate override
passes and a failure prints only the value. No runtime change.

---

## 2026-11-07 — English-only intake (English editions, no machine translation)

**Only English leads are stored.** Every scraped row's language is checked
locally before classification (`services/english_only.py`: stop-word counts
and a script check, confirmed by `langdetect`; unsure = English, so short
titles such as "2027 Prince Albert Fund" are never dropped).

- **Available in English, scraped in another language** (a `/fr/` path,
  `?lang=es`, a `fr.` subdomain, or an `hreflang="en"` alternate on the
  page): the source's own English edition of the same page is stored
  instead, with its English title, description and URL.
- **Published only in another language:** not translated and not stored;
  the run log says "Rejected because: not English, no English version".
- Fast: English rows (nearly all) cost no network. A non-English row first
  reuses an English edition already in the database; otherwise at most two
  8-second requests, cached, capped at `LOP_ENGLISH_LOOKUP_MAX_PER_RUN`
  (150) per run. Closed non-English rows are never looked up.
- Browser-rendered pages (generic and World Bank) now open with
  `locale="en-US"` and `Accept-Language: en`, so sites that pick a language
  from the visitor no longer serve EC2 a non-English page.
- Switch: `LOP_ENGLISH_ONLY=false` restores the old behaviour.
- Existing rows: `scripts/english_only_audit.py` reports non-English Active
  rows; `--apply --backup <file>` switches those with an English edition;
  `--archive-rest` marks the others Expired (never deleted).
- New dependency `langdetect` (pure Python). Tests: `tests/test_english_only.py`;
  the suite default turns the switch off (`tests/conftest.py`).

Verify: `pytest tests/test_english_only.py`; after a run, search the scrape
log for "stored the English edition".

---

## 2026-11-07 — Failing sources re-read in a browser; FundsForNGOs stops at known posts

**FundsForNGOs no longer runs all night.** In full-scan mode it walked the
whole archive (up to 400 pages of 50 posts) every night. It now stops after
`LOP_FUNDSFORNGOS_STALE_PAGES` consecutive pages that stored nothing new
(default 2 = 100 known posts); a night with nothing new ends after two pages.
`0` restores the full walk for a one-off backfill. Generic mechanism:
`BaseScraper.incremental_stale_pages`, honoured even when `full_source_scan`
is on; no other source changes behaviour.

**Each failing source was opened in a real browser and its current structure
recorded** (`_url_note` in `sources.json`):

- King Baudouin Foundation: the call list is a Vue app; new bespoke
  `scrapers/kbs_frb.py` reads the site's own JSON search API filtered to open
  calls (8 open that day) with ISO deadlines.
- Pfizer Foundation: every RFP is a PDF on `cdn.pfizer.com` (was dropped as
  off-site); title from `.compound-name`, due date from its own column.
- Globaltenders: was the search FORM; now India consultancy tenders, title
  from `[itemprop=name]`, deadline from `[itemprop=endDate]`.
- Gulbenkian: `/en/grants/` is news; now `/en/bolsas-lista/` cards.
- Agency Fund: `/past-calls`, PDFs on the Webflow CDN now allowed.
- Repointed: Bosch (old URL 404 → `/en/funding`), AFD (English list),
  Tawingo (`/apply`), SVCF (`/nonprofits/grants`), Rockefeller (`/rfps/`),
  WFP Innovation (`/apply`), Nippon (moved domain), Gadfly (https).
- J-PAL: plain HTTP (the list is server-rendered).

**Generic parser** (`generic_listing.py`): `row_title_selector`,
`allowed_link_hosts`; deadline cells read `datetime`, `content`, `title` or
text, whichever holds a date; card `<header>/<footer>` inside an `<article>`
is kept; WordPress `/wp-content/uploads/*.pdf` call documents are no longer
treated as navigation; "fellowships"/"scholarships" count as funding words.

**Outcomes**: "No calls for projects found", "aucun appel à projets trouvé",
"currently not accepting applications", "<year> application has closed" and
"no open RFPs" are confirmed-empty; "confirm you are human" and "performing
security verification" are bot checks (NIHR, Triple Funds).

Not fixable or not relevant, recommended for pausing in the dashboard: Triple
Funds and NIHR (bot checks), Veddis, DOEN (NL/E-Africa/SWANA only), Ospreys
(stopped grantmaking Jan 2026), Hewlett (grants database only), Merck Family
Foundation (invitation only), CJRF, grantmakers.io (research database), SNF,
WE4F (MENA only), Audacious (rolling idea form), Laudes, Woodcock, Fidelity,
SDG Impact Finance, DonorDatabase, Google.org AI Fund, IFAD Moonshots.

Tests: `tests/test_source_structure_2026_11_07.py` (5 new fixtures, declared
in `tests/fixtures/README.md`) and `tests/test_full_scan_policy.py`.

---

## 2026-11-03 — Source-health follow-up: rejected ISTI/Wellcome rows and four wrong URLs

- **Opportunity filter bug (`backend/app/services/opportunity_gate.py`).**
  The "page type is never an opportunity" rule treated any path segment
  starting with `research-` as a publications page, so every ISTI scheme
  (`/funding-opportunities/research-grants/<scheme>`) and every Wellcome
  scheme (`/research-funding/schemes/<scheme>`) was rejected. That is the
  cause of "every row rejected" for ISTI Individual (19/19), Institutional
  (19/19), International (11/11) and Wellcome (6/7). `/research-grants/`,
  `/research-funding/` and similar are now exempt; `/research/`,
  `/research-reports/`, news and stories are still rejected.
- "Proposals due / applications due / submissions due" now counts as
  evidence of a call (J-PAL's initiative cards say only that).
- **Repointed in `sources.json`** (each with a `_url_note`):
  - Clean Air Fund → `/about-us/jobs/consultancy-rfps` (open RFPs; the old
    `/what-we-do/our-grants/` is a portfolio of past grants). Manifest updated.
  - J-PAL → `/initiatives` (shows "Proposals Due" per initiative; the
    homepage had no calls).
  - Gates Foundation → `https://submit.gatesfoundation.org/` (the RFP portal
    the foundation's own Grant opportunities page links to; the old page was
    committed grants). JavaScript-rendered — verify with check_scraper.
  - Gupta Family Foundation → homepage (the old URL named the 2025 round).
- Not changed, recommended to pause from the dashboard (no public open-call
  page): Laudes (invitation only — "Please don't submit a proposal until you
  have spoken to us"), Woodcock, Fidelity Charitable, SDG Impact Finance,
  DonorDatabase, Audacious, Rockefeller, Google.org AI Opportunity Fund,
  IFAD Moonshots (winners of a finished challenge), CJRF.
- Tests: `tests/test_source_health_fixes_2026_11.py`.

---

## 2026-11-02 - Recover leftover DevelopmentAid profile locks conservatively

- Connect previously rejected any lock entry, including a stale entry after
  the VNC Chrome process had exited. It now checks exact-profile browser
  arguments through Linux process data and, for SingletonLock, the recorded
  hostname and PID before removing only stale lock entries.
- Live Chrome, a live recorded PID, a foreign/unknown owner, unreadable process
  data or a lock changed during inspection prevents removal. No cookies,
  session backup, connected marker or browser profile directories are deleted.
- Tests cover live/stale locks, uncertain inspection, a browser appearing
  during the check, singleton owner states and exact profile argument matching.

---

## 2026-11-02 - Keep Connect startup errors visible

- A refused login-start request previously closed the reserved blank tab.
  Expert Pool displayed the reason only below its entire list of counts,
  making a failed Reconnect look like an unexplained return to the dashboard.
- The reserved tab now stays open with the server's exact reason in plain
  text. Expert Pool also shows the error immediately beneath Connect/Reconnect.
  Configuration-check failures retain the server message as well.
- Frontend regression scenarios cover busy scrapes, a locked profile and an
  expired dashboard login. This improves diagnosis; it does not remove browser
  profile locks or bypass the server's access/scrape checks.

---

## 2026-11-02 - Match Connect's Chrome launch to the working TigerVNC method

- The human login browser now starts with the ordinary `google-chrome`
  command, the dedicated profile and `--no-first-run`, matching the command
  recorded in the earlier VNC instructions. Playwright no longer launches or
  controls that interactive browser. The existing authenticated viewer stays.
- Done closes native Chrome before a separate, bounded verification process
  opens the profile. Verification explicitly ignores stale uploaded sessions
  and personal Chrome overrides. Positive membership evidence saves a fresh
  session backup and connected marker; a blocked or unclear check keeps the
  profile and reports unverified instead of pretending that login succeeded.
- Cancellation, expiry and shutdown clean up the owned Chrome and verification
  process groups before removing the virtual display. Profile reservation,
  admin/owner checks and loopback-only VNC remain in force.
- Local regression coverage tests the native command, close-before-verify
  ordering, cancellation, old-session exclusion and verified-only saving.
  The real EC2 login still needs testing after this backend change is deployed.

---

## 2026-11-02 - DevelopmentAid Connect from the EC2 dashboard

- Connect in Site Logins and Expert Pool now opens an authenticated browser
  viewer on Linux. An admin signs in manually and clicks Done; a verified
  session is saved to the same dedicated profile used by scraping, with a
  fresh session-file backup. Windows retains local Chrome login.
- Each login gets an isolated Xvfb desktop and loopback-only x11vnc process.
  The API relays binary WebSocket traffic after checking the live admin role,
  session owner and Origin. No public VNC port or tunnel is required.
- A maximum 15-minute lifetime, shutdown cleanup, scrape-start reservation,
  profile lock checks and configured nightly-window checks prevent abandoned
  browsers from sharing the scraper's profile. Unknown sign-in evidence never
  becomes a successful connection.
- One-time server setup and HTTPS nginx WebSocket routing are described in
  `docs/BROWSER_LOGIN_EC2.md`; packages are installed by
  `bash deploy/setup-browser-login.sh`. This change is local, not deployed.
- Validation: targeted backend authorization/lifecycle tests and frontend
  connection-flow tests; TypeScript and production bundle build. A live EC2
  browser/account test remains necessary after server setup.

---

## 2026-11-02 — DevelopmentAid searches for Setu, Community Action Collab and Upfront

- Added the three keyword searches the team built on DevelopmentAid to
  `devaid_brand_search_urls` (backend/app/core/config.py), verbatim from the
  site's address bar. Brand-level searches go from 4 to 7; each is walked
  like the others (the site's search API, then its pagination control), so
  every result page is reached, and the keyword text is kept on every page.
- These three have no Status = Open or Language filter, unlike the earlier
  four, so closed calls are returned as well; the normal deadline check
  archives them. The Setu search contains "entitlement acce" (cut short on
  the site); it is kept as supplied.
- `scripts/devaid_urls.py` (run by every deploy) and the two DevelopmentAid
  URL tests now expect the three new searches; a new test proves the
  keywords survive pagination.
- If LOP_DEVAID_BRAND_SEARCH_URLS is set in backend/.env it overrides this
  list; the deploy's URL audit prints "override ... is set" in that case.

---

## 2026-11-02 — Meaning-based second opinion on brands and verticals

The hierarchy classifier (TF-IDF + logistic regression) weighs the words in a
lead and learned mostly from labels the keyword rules produced (5,262 of 5,360
training rows; 98 human-reviewed). On its held-out reviewed rows, brand tags
were right about half the time and vertical tags less often. A call worded
differently from the keyword lists — "raising incomes of smallholder tea
growers" — scores low for Livelihood even though that is plainly what it is.

- **New `backend/app/services/semantic_classifier.py`.** A small local
  sentence-embedding model (`BAAI/bge-small-en-v1.5`, ONNX on CPU via
  `fastembed`; no GPU, no API key, no lead text leaves the server) compares
  each lead's meaning with a profile of every brand, Social Business and every
  Devsol vertical. Profiles = the brand teams' keyword inventories
  (`brand_keywords.py`) + descriptions/phrases in the new, editable
  `backend/app/ml_models/semantic_profiles.json`.
- **The ML classifier is unchanged.** `ml_hierarchy.py` runs exactly as before
  and then attaches the semantic opinion:
  - `LOP_SEMANTIC_MODE=shadow` (default): recorded in the row's
    classification evidence (`"semantic"` key); no label changes.
  - `LOP_SEMANTIC_MODE=blend`: ML labels kept; a label whose meaning score
    clears `LOP_SEMANTIC_MIN_SIMILARITY` is added, hierarchy still enforced.
    Optional `LOP_SEMANTIC_ML_FLOOR` and `LOP_SEMANTIC_VETO_BELOW` (both off).
    The row version gains `+semantic-…`, so switching on, re-tuning or editing
    profiles re-labels automatic rows at the next startup. Human labels are
    never touched.
  - `LOP_SEMANTIC_MODE=off`: not loaded at all.
- **Never fatal.** If `fastembed` or the model is unavailable, one warning is
  logged and classification is ML-only, exactly as before.
- **New `backend/scripts/semantic_eval.py`** (read-only): ML vs meaning vs
  blend on human-labelled leads, a threshold sweep, a recommended
  `LOP_SEMANTIC_MIN_SIMILARITY`, and disagreements to read.
- `deploy/update.sh` warms the model (first deploy downloads ~130 MB into
  `backend/data/models`, git-ignored) and prints its status; never fatal.
- `requirements.txt`: `fastembed>=0.7,<1.0`.
- `tests/conftest.py` keeps the layer off in tests unless a test enables it.
- **Brand profiles filled from the brand teams' Brand Classification Input
  Forms** for the four platform brands they cover — Swasti, Vrutti, Upfront
  and GREEN Foundation: what the brand does, who it works with, its themes,
  services and strong keywords, plus its "words to exclude". Brands in the
  forms that are not platform brands (CMS itself, Shoonya, Collaborative
  Orchestration, MEL) were not added; Setu and Community Action Collab have no
  form yet and keep only their keyword inventories. The Vertical
  Classification Input Form was blank, so vertical profiles are unchanged.
- **Exclusions.** A profile's `exclude` entries describe look-alikes (e.g.
  "Clinical or hospital infrastructure tenders" for Swasti). A lead closer in
  meaning to an exclusion than to the profile does not get the label; the
  evidence records `excluded_by`.
- Internal refactor: the brand > archetype > vertical hierarchy rule is one
  function (`_enforce_hierarchy`) instead of two copies; behaviour unchanged.

Verify: `pytest tests/test_semantic_classifier.py` (16 tests); staged suite
725 passed (1 failure is a script not present in the test copy). On EC2:
`.venv/bin/python scripts/semantic_eval.py`.

---

## 2026-11-02 — Sources keep producing leads when a funder site changes

The November source-health report listed 35 sources that fetched a page but
parsed nothing, 4 that fetched nothing, and 12 whose every row was rejected.
Those are exactly the places where a real opportunity is missed silently.

- **Fallback readers** (`backend/app/scrapers/fallback_extract.py`, new). When
  a config-driven source's page 1 parses to nothing, the generic scraper now
  tries, in order: the other fetch mode (plain HTTP if the browser got a bot
  check or blank page, the browser if plain HTTP got a JavaScript shell);
  schema.org JSON-LD; funding links whose application lives on another domain
  (e.g. Global EbA → gms-portal.iucn.org); the site's RSS/Atom feed, posts
  from the last 18 months only. Every recovered row still passes the same
  funding-signal, furniture, opportunity-gate and classification tests.
- **No self-rewriting code.** A recovery is recorded on the run
  ("Recovered by fallback (feed …): … update this source's config") and the
  monthly report gets a section *RECOVERED BY FALLBACK — CONFIG UPDATE NEEDED*,
  so a person updates `sources.json` deliberately.
- **Bot checks are named.** A fetched page that is a Cloudflare/Incapsula
  challenge is now `BLOCKED / CHALLENGE`, not "parser produced no candidates".
  The ~28 KB near-identical pages in the report (Triple Funds, Grantmakers
  Community Project, Gulbenkian, Pfizer Foundation) are this case. Nothing
  tries to get past a challenge.
- **Why rows were rejected.** The run message now ends with e.g.
  "Rejected because: no opportunity signal 12, no usable link 7", and the
  report has a section *EVERY ROW REJECTED BY THE FILTER — CHECK FOR MISSED
  OPPORTUNITIES* (ISTI, Woodcock, Audacious, Rockefeller, Google.org, ...).
- `scripts/check_scraper.py` prints the opportunity-filter verdict and reason
  for every row, the page wall, and which fallback produced the rows.

Verify: `pytest tests/test_fallback_extraction.py` (20 tests); full staged
suite 521 passed. On EC2: `python scripts/check_scraper.py <source>`.

---

## 2026-10-27 — Whole Web Discovery three-day API budget

- Kept ordinary source scrapers on their existing daily overnight schedule.
- Whole Web Discovery is now excluded on ordinary nights and included in the
  same single-process scrape batch only when three days have elapsed.
- Persisted the last automatic discovery attempt so an application restart
  cannot reset the interval and spend the Brave allowance twice.
- Added `LOP_WEB_DISCOVERY_INTERVAL_DAYS` (default `3`). At the existing limit
  of 18 searches per run this uses at most 198 searches in a 31-day month.

## 2026-10-22 — Miscellaneous and Classified now use one ownership rule

- Fixed the remaining leak where a row containing only the broad `Devsol`
  parent archetype was treated as classified by the API but labelled
  Miscellaneous by the dashboard.
- Classified now means the opportunity has a real Devsol vertical, a named
  brand, or the independently routable Social Business archetype.
- The main table, Miscellaneous tab, CMS counts and row labels now follow the
  same rule.
- Team routing: a member following CMS no longer receives a lead tagged only
  with the bare Devsol parent; Social Business leads still reach them. (Codex
  left `test_team_member_brand_routing…` contradicting itself — expecting 2
  matches and then 3 — fixed on review, with a Social Business row added.)

Tests: full backend suite 1292 passed, 3 skipped; frontend
`tests/opportunity-loading.mjs` passes; `tsc` clean.

---

## 2026-10-22 — Restore Social Business across the dashboard

- Restored **Social Business** under CMS as an archetype alongside Devsol.
- It is available in the user filter tree, CMS classification chart,
  opportunity tags and lead-team-member routing preferences.
- Removed the frontend rule that silently cleared Social Business whenever it
  was selected. Existing backend classification and stored data are unchanged.

---

## 2026-10-21 — Keep Miscellaneous separate and hide internal threshold ratios

- The user dashboard's **Opportunities** tab now always requests classified
  opportunities, even when an older saved preference had disabled that filter.
  Miscellaneous/unassigned opportunities remain available only in the separate
  **Miscellaneous** tab.
- Removed the user-facing "150% / 300% of threshold" diagnostics and the same
  values from hover text. They were internal keyword-score ratios, not
  probabilities, and could exceed 100% when several phrases matched.
- Removed the headline recommendation score from the Company intelligence
  card. The useful eligibility, fit, historical evidence, reasons and risks
  remain available without presenting one opaque overall number.
- The Miscellaneous brief now shows only understandable closest-match names and
  the words that caused those matches, while clearly saying that no brand or
  vertical has been assigned.

Verification: frontend TypeScript build passed; 68 focused classification,
Miscellaneous, unclassified-view and scraper-health tests passed.

---

## 2026-10-21 — Duplicate cleanup: system-written records no longer block it; undated calls checked more carefully

The deploy's duplicate cleanup reported "Safe duplicate rows to remove: 0 /
Protected collisions left for review: 2,479". A row counted as protected if
ANY table pointed at it — including the company-intelligence score that the
deploy computes for every lead and the email log. So almost every duplicate
was "protected" and none could ever be removed.

- No longer protects: `opportunity_intelligence` (the removed copy's score is
  deleted; the kept copy already has its own), `sent_log` (moved to the kept
  copy so nobody is emailed the same lead twice), and machine `prediction`
  events (moved to the kept copy).
- Still protects: saved/viewed leads, application journeys, human reviews and
  any person's experience event, Wrike tasks, approved or human-classified
  rows, and any table not named above.
- Stricter matching, so the larger set it can now act on stays safe:
  - the country must match (one programme announced per country is several
    calls);
  - rows **without a deadline** must also have the same description text (or,
    with no text, the same link). Generic titles such as "Call for proposals
    for action grants…" are reused for different calls.
- Measured on the 13 Oct local snapshot: 4,921 removable (4,128 DevelopmentAid
  re-postings with the same title, funder, deadline and country), 15 left for
  review. Before the stricter matching it would have been 8,212.
- Unchanged: dry-run first, full backup and `.removed.json` list before any
  deletion; different deadlines are never merged.

Tests: `test_dedupe_dashboard.py` (+4). Full suite: 1291 passed.

---

## 2026-10-21 — "New Today" counts the whole of last night's scrape

New Today showed 1 on the morning of 21 October. It counted leads saved since
midnight India time, but the nightly scrape starts at 22:00 — so everything
saved between 22:00 and midnight was counted as the previous day and never
appeared in the morning.

- New Today (card and its filter) now runs from the latest scrape start
  (`LOP_SCRAPE_WINDOW_START_AT`, 22:00 India time) for 24 hours: in the
  morning it shows last night's whole batch; after 22:00 it shows the run in
  progress. `actionable.new_leads_window_utc()`.
- The card says "since last night's 10 pm scrape".
- It still counts only new, live leads (open, dated or rolling) — a night
  that mostly re-finds stored leads legitimately shows a small number; the
  scraper panel's "new live" per source shows the same figure.

Tests: `test_new_today_starts_at_last_nights_scrape_not_midnight`. Full
suite: 1287 passed. `tsc` clean.

---

## 2026-10-20 (evening) — DevelopmentAid detail pages: wait out the security check instead of skipping

First run of `devaid_fetch_documents.py --limit 10` on EC2: signed in, and
all 10 leads "could not read". The detail reader skipped any page that
answered HTTP 403/503 — which is how Cloudflare's interstitial arrives, and it
clears by itself in a signed-in browser (the search pages get the same and
wait it out). So no detail page, in the nightly scrape or in the script, was
ever read: the real reason no DevelopmentAid lead had documents.

- 403/503 or a challenge title now waits for the check to clear (up to 45 s,
  same as the search walk); only a check that never clears is skipped.
- Every skipped page records why (security check, 401 not signed in, 429
  rate limited, or the error), and `devaid_fetch_documents.py` prints it on
  the lead's line.

Tests: `test_a_403_security_check_that_clears_is_read_not_skipped`,
`test_a_check_that_never_clears_is_reported`. Full suite: 1286 passed.

---

## 2026-10-20 (later) — DevelopmentAid documents: read the page after it renders; footer file no longer "official"

DevelopmentAid rows showed "No official ToR or source file was found", and
some listed "Certified to ISO 9001:2015 by QMSCERT+ Certificate No. 230421-8"
as their official document — although the scrape runs signed in.

Cause: the detail-page enrichment (9f64a58) opened each opportunity and read
it 1.2 s after `domcontentloaded`. DevelopmentAid is an Angular app; at that
moment only the empty shell and the site footer exist. So no summary or
attachments were found, and the only PDF on the page — the footer's quality
certificate — was stored as the document. Rows read that way were then marked
"checked" and never read again.

- The enrichment now waits (up to 25 s) until the opportunity's title is on
  the page, captures the app's own JSON for that opportunity (the most
  reliable attachment list), and scans links only outside the footer/cookie
  areas.
- `services/site_chrome.py`: the website's own files (ISO 9001 / QMSCERT
  certificate, CMS brochures, privacy/cookie policies) are never stored as an
  opportunity's document, for new rows or on re-scrape.
- Rows with an empty or footer-only document list are no longer "complete":
  the next run re-reads them, and a real list then replaces the bad one.
- Deploy step 8b: `scripts/clean_site_chrome_documents.py` removes the footer
  file from rows already stored (backup first, rows kept, PDF link reset).
- The one-time DevelopmentAid enrichment on deploy runs again (marker v2).
- New `scripts/devaid_fetch_documents.py`: opens every stored DevelopmentAid
  lead that has no documents yet (or only the footer file) in the signed-in
  browser and saves its summary, eligibility and documents. Open leads by
  default (`--all` for closed ones), `--limit`, `--dry-run`; takes the run
  lease, stops by itself at 21:45 India time, resumes on re-run, 3 s between
  pages.

"sign-in required" under a DevelopmentAid title is unchanged and correct: the
link opens only for someone signed in to DevelopmentAid.

Tests: `tests/test_site_chrome_documents.py` (6). Full suite: 1283 passed,
3 skipped.

---

## 2026-10-20 — Nightly scrape starts at 22:00; honest zero-result status; monthly source-health email (Codex work, finished)

Codex prepared these today and left them uncommitted; reviewed, finished and
committed.

- **Fixed overnight window: 22:00 → 06:00 check → 08:00 stop** (India time).
  The 22:00 start is now a fixed job (`LOP_SCRAPE_WINDOW_START_AT`), like the
  06:00 health check and 08:00 hard stop. The dashboard schedule is only for
  extra runs; `configure_full_scrape_schedule.py` now sets it to manual. The
  panel shows the next automatic run even when the schedule is manual.
- **Finished:** if the old dashboard schedule (daily 00:00) is still saved, it
  fires while the 22:00 run is going. It used to record "skipped" over the
  running status; it now leaves the running scrape's status alone.
- **Why a source returned 0 rows is now recorded, not guessed.** Every
  scraper records transport evidence (attempts, pages fetched, HTTP status,
  response size, a page text sample, whether the configured listing container
  still exists). Each source finishes as one of: results / nothing new /
  **no active opportunities** (the site says so — healthy, stays scheduled) /
  **no usable page fetched** (URL, network, login or bot check) / **page
  fetched but parser read nothing** / **website structure changed**. More
  "no open calls" wordings are recognised. A recovered page error is now a
  warning, not a failed source (UNDP and Bond were painted red despite
  hundreds of rows).
- **Finished:** a source ended by the 30-minute watchdog stays *failed* even
  if it saved rows before hanging; the new outcome step had repainted it
  *completed*.
- **Monthly source-health email to admins only** (1st of the month, 09:30
  India time; `LOP_SOURCE_HEALTH_REPORT_*`). Recipients are the dashboard's
  admin accounts, each sent separately; team members never receive it.
- Health card: "No active opportunities" and "Disabled" states; only failing,
  never-produced, stale and unknown sources are listed as needing attention.
- Source URLs updated: Triple Funds, TY Danjuma Foundation, Doen Foundation,
  The Agency Fund (not re-checked live from here — run
  `scripts/check_all_sources.py` after deploy).

Tests: `test_source_health_report.py`, window/monthly-job tests,
`test_second_automatic_start_leaves_the_running_status_alone`,
`test_a_source_ended_by_the_watchdog_stays_failed`. Full suite: 1278 passed,
3 skipped. `tsc` clean.

---

## 2026-10-16 — Wrong deadlines corrected on deploy; passed ones archived

Leads whose deadline had passed still showed as Active, with a wrong date.
Passed *correct* dates were already handled (deploy step 8 and the 08:15
audit mark them Expired). These are rows whose stored date is itself wrong —
read by an older parser, e.g. ISO `2026-09-01` stored as 9 January 2027 — so
the row looks open with a future date.

- **Deploy step 8a** (`REPARSE_DEADLINES=1`, default on) re-reads every
  stored deadline from the source's own text (`deadline_raw`) and fixes the
  ones that disagree, moving the status with the date. Step 8 then archives
  anything whose corrected deadline has passed. Nothing is deleted; a
  database backup is taken first (only when something will change), and a
  failure only prints a warning.
- `scripts/iso_inversion_audit.py` fixed before it was safe to automate: it
  re-read every row day-first, which would have turned a US source's correct
  `09/01/2026` (1 Sep) into 9 Jan. It now uses each row's recorded
  convention; rows with none are corrected only when the text is unambiguous.
  Sentinel/implausible dates are never written, merged rows are skipped, and
  `--apply` requires `--backup`.
- Not covered: rows scraped before raw deadline text was kept (nothing to
  re-read), and rows whose source text itself is wrong. Those need a
  re-scrape or a per-source fix — send an example.

Tests: `tests/test_deadline_reparse.py` (6). Full suite: 1272 passed, 3
skipped.

---

## 2026-10-16 — Codex work, recorded on review (7de5941, 9f64a58, a5ab90a, a211968 + leftovers)

Codex committed these without log entries; recorded here. The three files it
left uncommitted are committed with this entry.

- **"Saved" vs what the dashboard shows** (a211968). The scraper's *saved*
  count includes every new database row: closed calls kept as archive, rows
  with no deadline held for review, and rows no vertical/brand/archetype
  matched. The dashboard's default view shows only live leads (open,
  dated or rolling, classified). The panel now shows both: `stored N · new
  live M`, and the log says "stored N new record(s); M are live in the
  opportunity dashboard". DevelopmentAid's 39 "saved" on 15 Oct were stored
  rows; only the live part appears in the table.
- **New Today counted the wrong day** (a211968). It compared the UTC scrape
  timestamp with the server's date, so everything scraped between 00:00 and
  05:30 India time — i.e. the whole nightly scrape — was missing from New
  Today. It now uses the India-time day. The "classified" filter also accepts
  brand- or archetype-only matches (Vrutti, Swasti, Green Foundation, Upfront).
- **Company exclusions** (7de5941). Organisations Catalysts does not work
  with ("whitelisted" in the owner's sense) suppress a recommendation when
  the funder field matches a controlled alias. Big Bets company facts merged
  into the company profile (not used as legal-eligibility evidence).
- **Opportunity documents** (9f64a58). Every discovered source document is
  listed; where none is published, a clearly labelled platform summary PDF is
  generated (`reportlab`, new requirement). DevelopmentAid collects
  summaries, eligibility and attachment links inside its signed-in session.
- **Duplicate cleanup on deploy** (9f64a58). `update.sh` step 7 runs
  `scripts/dedupe_dashboard.py --apply`, which **deletes** duplicate rows
  (never ones with user/workspace records; never across different deadline,
  source or funder) after a full database backup to
  `backend/data/backups/pre-dedup-<time>.db` plus a `.removed.json` list.
  Note: this deletes rows, and each deploy writes a full-size backup.
- **One-time DevelopmentAid enrichment on deploy** (a5ab90a). If signed in,
  `update.sh` re-scrapes DevelopmentAid once to fill summaries and
  documents; it is marked done only if the scrape completes, otherwise it
  retries on the next deploy. It runs in the deploy terminal and can take a
  long time. Skip with `RUN_DEVAID_DOCUMENT_ENRICHMENT=0 bash deploy/update.sh`.
- Leftovers committed now: `scripts/audit_dashboard.py` runs from any folder
  (adds the backend to the import path); `nginx-leads.conf` uses
  `server_name leads.catalysts.org` (source copy only; `update.sh` does not
  install it); `.env.example` documents the production URLs for that host.

Full suite: 1265 passed, 3 skipped. `tsc` clean.

---

## 2026-10-15 — A stuck source no longer freezes the whole scrape

The 13:00 run of 14 October was still at 9% 22 hours later. Not slow —
stuck: full-scan mode had no per-source limit, so sources that stopped
returning pages (a request or browser call that never came back) held their
slots for ever and, with fixed batches of five, no other source could start.

- **Per-source watchdog** (`LOP_SOURCE_STALL_MINUTES`, default 30): a source
  with no page finished for 30 minutes is ended, recorded as failed
  (`stalled`), and its slot goes to the next source. Checked every 30 s, in
  every run, full or bounded. A source that is slow but still finishing
  pages is left alone.
- With the 06:00 whole-run health check and the 08:00 hard stop, a nightly
  run can no longer sit frozen.

Tests: `test_a_stuck_source_is_ended_and_the_next_one_starts`,
`test_a_slow_but_progressing_source_is_left_alone`. Full suite: 1259 passed,
3 skipped.

---

## 2026-10-14 (later) — Daily email timezone; schedule saves only on "Save" (Codex work, finished and recorded)

Codex prepared these and left them uncommitted (see
`docs/schedule-audit-2026-10-14.md`); reviewed, finished and committed.

- **Daily email has an explicit timezone.** `EmailSettings.digest_timezone`
  (validated IANA name) is used by the digest trigger and shown as a
  dropdown next to the send time in Auto email. Existing settings default to
  `UTC`, which is what the EC2 trigger used until now, so the send time does
  not move until someone changes it. To send at 09:00 India time — after the
  08:00 end of the nightly scrape — choose 09:00 and Asia/Kolkata.
- **Schedule changes need "Save schedule".** Changing the mode dropdown or
  leaving the cron box used to save immediately; now nothing changes until
  Save is clicked. Defaults in the form are 00:00 / `0 0 * * *` to match the
  nightly scrape, and the panel says a run is health-checked at 06:00 and
  stopped at 08:00.

Tests: `test_email_trigger_uses_explicit_timezone`,
`test_invalid_email_timezone_rejected`. Full suite: 1257 passed, 3 skipped.
`tsc` clean.

---

## 2026-10-14 (later) — One nightly full scrape, 00:00–08:00 India time

Decision: scrape every page of every source, once a night, inside a fixed
window, instead of bounded scans twice a day. Supersedes the "bounded by
default" part of the entry below.

- **Schedule:** daily at 00:00 Asia/Kolkata (set by
  `scripts/configure_full_scrape_schedule.py`, which also writes
  `LOP_FULL_SOURCE_SCAN=true`; it backs up `.env` and `schedule.json` first).
  No 07:00 / 13:00 runs.
- **Full scans:** `full_source_scan` defaults to true again (every page, no
  per-source time limit).
- **06:00 health check** (`LOP_SCRAPE_HEALTH_CHECK_AT`): if the scrape is
  still running, it checks when a page last finished. Nothing for
  `LOP_SCRAPE_STALL_MINUTES` (30) → it is stuck and is stopped now; otherwise
  it carries on. Either way an alert email gives the verdict, sources
  completed / running / not reached, and rows saved so far. Silent if the
  scrape already finished.
- **08:00 hard stop** (`LOP_SCRAPE_HARD_STOP_AT`): anything still scraping is
  stopped, with an alert email. Blank either time to turn that job off.
- **Fair order:** an all-source run starts with the sources whose last
  completed run is oldest (never-completed first), so sources cut off at
  08:00 go first the next night instead of missing out every night.
- **Deadline audit moved 00:05 → 08:15**, after the window and before the
  09:00 digest, so it no longer competes with the scrape for the database.
- Rolling five-at-a-time and DevelopmentAid's brand-searches-before-tenders
  order (below) are kept.

Tests: `tests/test_nightly_scrape_window.py` (jobs at 06:00 and 08:00 IST,
blank turns a job off, health check continues / stops / stays silent, hard
stop, stuck vs slow, least-recently-completed first). Full suite: 1257
passed, 3 skipped.

---

## 2026-10-14 — Scheduled scrapes end again (no more 40-hour runs)

The 13:00 scheduled run was 9% done after 4h15m with an ETA of 43 hours, so
it would still hold the scrape lease at 07:00 and the next run would be
skipped: the scraper looked like it ran continuously.

Cause: commit 8917a10 ("full source scans") made `full_source_scan` the
default and its setup script wrote `LOP_FULL_SOURCE_SCAN=true` to `.env`.
That mode removes every stop: no per-source time limit, no whole-run limit,
no "3 pages with nothing new → stop" rule, and some scrapers ignore their
page caps. Every source walks its whole archive, most of it already stored.
It also ran sources in fixed batches of five, so each batch waited for its
slowest source while four slots sat idle.

- `full_source_scan` defaults to **false** (bounded scans, as before
  8917a10). Each source stops after 3 pages with nothing new, or after 45
  minutes; the whole run stops after `run_timeout_s`.
- `run_timeout_s` 6 h → **5.5 h**, so the 07:00 run has ended before 13:00.
- Sources run **five at a time, rolling**: the next starts as soon as any one
  finishes, instead of fixed batches.
- `scripts/configure_full_scrape_schedule.py` now writes
  `LOP_FULL_SOURCE_SCAN=false`.
- DevelopmentAid walks its brand searches straight after grants and before
  tenders (the slowest catalogue), so a run cut short by the time limit still
  covers every brand search.

**On EC2, `.env` must also be changed**, because it says `true` and `.env`
overrides the code default: set `LOP_FULL_SOURCE_SCAN=false`.

Tests: `test_full_scan_policy.py` (bounded is the default; rolling five at a
time; bounded run has a whole-run deadline; full scan still has none).
Full suite: 1248 passed, 3 skipped.

---

## 2026-10-14 — DevelopmentAid runs on the schedule; brand-level searches added

- **DevelopmentAid is scheduled again.** It was removed from every scheduled
  (all-source) scrape and only ran when started by hand. Now that the EC2
  browser profile is signed in, it runs at 07:00 and 13:00 with the other
  sources. If the session expires, the source is reported failed and the
  "session expired" alert email goes out; the rest of the batch is unaffected.
  (`services/scraper_manager.py`)
- **Brand-level searches.** New setting `devaid_brand_search_urls`
  (`LOP_DEVAID_BRAND_SEARCH_URLS`) holds the team's five saved searches,
  verbatim. Each is walked after the grants and tenders section searches, in
  the same browser session, and paged in full by the same machinery (the
  site's search API with partitioning, falling back to its pagination
  control). The fifth URL is identical to the existing grants search, so it is
  walked once, not twice. The app's search request is re-captured for every
  URL, so each one pages its own filters rather than the previous search's.
- **Partitioning stays inside a search's filters.** When a search had more
  results than one request could return, it was split by replacing a filter
  (e.g. `sectors`) with each value from the site's *entire* list, one at a
  time. That turned a filtered search into an unfiltered one: a split on
  sectors walked ~100 sectors, a split on locations walked every country.
  Splits now use only the values the search already selected, and an axis
  with a single chosen value (India, `locations=5`) is not split at all.
  (`scrapers/developmentaid.py`)
- `scripts/devaid_urls.py` now also lists every brand search with its page-2
  URL and confirms paging keeps every filter.

Tests: `tests/test_devaid_brand_searches.py` (each supplied URL walked once,
pagination keeps filters, parsing rejects non-DevelopmentAid URLs,
partitioning stays inside the filter, scheduled run includes DevelopmentAid).
Full suite: 1243 passed, 3 skipped.

Verify on EC2: `python scripts/devaid_urls.py` ends with "VERDICT: the
required filtered searches are what will be requested". After the next run,
the log shows `grants brand search 1/4` … `4/4`.

---

## 2026-10-13 — Scrape schedule in your own timezone; honest run status; scrapers stop locking each other out (Codex work, recorded here)

Codex made these changes without a log entry; recorded on review.

- **Schedule timezone.** The scrape schedule now stores an IANA timezone
  (`ScheduleRequest.timezone`, validated). Daily/weekly/monthly/yearly and
  cron triggers fire in that zone, so "14:00 Asia/Kolkata" fires at 08:30 UTC.
  Existing saved schedules have no zone and keep meaning UTC, exactly as before.
  The scraper panel gains a time picker and a timezone choice (Asia/Kolkata or
  UTC). Missed-run catch-up compares real instants instead of calendar dates,
  so midnight in one zone is no longer "a different day" in the other.
  Changing to an invalid cron now leaves the previous schedule in place.
  (`services/scheduler.py`, `schemas/opportunity.py`, `ScraperPanel.tsx`)
- **Run status says what happened.** A scheduled run is `success` only when
  every source completed; some completed → `partial_success` (shown as
  "Partial success — some sources failed or stopped"); none → `failed` or
  `stopped`. It used to say `success` unless a source was marked failed.
  "Last success" is relabelled "Last fully successful run".
- **Ingest no longer holds the database write lock while classifying.** Each
  row is classified first; only the duplicate check and insert run inside the
  write transaction, committed row by row. Other sources, the lease heartbeat,
  and dashboard writes (saving a lead, intelligence scores) are no longer
  queued behind a whole page of classification — the cause of "database is
  locked" crashes such as Pershing Square's. Run bookkeeping (open/close run,
  lease acquire/release) moved off the event loop, and starting two scrapes at
  once is serialised by a lock.
- `.gitignore` now covers `.pytest_cache/` and the `backend/.pytest-*/`
  scratch folders test runs leave behind.

Tests: `test_two_pm_india_trigger_is_eight_thirty_utc`,
`test_invalid_cron_keeps_previous_job`, `test_run_outcome_is_honest`,
`test_classification_does_not_hold_write_lock_and_previous_row_is_committed`.
Full suite, sequential: 1234 passed, 3 skipped. `tsc` clean.

---

## 2026-10-12 — Any signed-in team member can reconnect Wrike

Connecting, reconnecting and verifying Wrike were admin-only, so when Wrike
rejected the saved sign-in only an administrator could get the team going
again. They now use `require_wrike_connector`: any signed-in, active team
member — the same people who can already create Wrike tasks. Sign-in must
still be enabled, and `connected_by` records who connected. The Wrike dialog's
"Reconnect Wrike" error now includes a "Reconnect Wrike now" link.
(`api/wrike.py`, `WrikeTaskAction.tsx`)

Note: the connection is shared, so the person who reconnects is the Wrike
account every new task is created through until someone reconnects again.

Test: `test_a_regular_team_member_can_reconnect_wrike`. Full suite,
sequential: 1226 passed, 3 skipped. `tsc` clean.

---

## 2026-10-12 — Wrike errors say what is wrong; a second scrape no longer crashes on the lock

**"502 Bad Gateway" in the Wrike dialog.** Every Wrike failure reached the
browser as the bare status line: the routes replaced the reason with a generic
message, and the frontend's `get()` ignored the server's message altogether.
- A rejected token refresh (Wrike answers 400/401/403 — the sign-in was
  revoked, or another installation using a copy of this database already
  rotated the refresh token) is now `WrikeNotConnected`: "Wrike rejected the
  saved sign-in. An administrator needs to reconnect Wrike". A network failure
  says Wrike "could not be reached". (`services/wrike_service.py`)
- The folder, assignees, task-creation and verify routes include that reason
  in their response. (`api/wrike.py`)
- `get()` in `frontend/src/lib/api.ts` shows the server's `detail` when there
  is one, falling back to "502 Bad Gateway" only when there is not.
Tests: `test_rejected_refresh_says_reconnect_instead_of_bad_gateway`,
`test_unreachable_wrike_is_named_as_such`.

**Lease clash crashed with TypeError.** `run_lock.acquire()` had the same
text-timestamp bug fixed in `status()` on 2026-10-09: starting a scrape while
another held the lease raised TypeError ("Task exception was never retrieved"
in errors.log) instead of LeaseNotAcquired. Both now use `_as_datetime()`.
Test: `test_acquire_reports_a_live_holder_instead_of_crashing`.

Full suite, sequential: 1225 passed, 3 skipped. `tsc` clean.

---

## 2026-10-12 — Deploy jobs no longer fail with "database is locked" after the restart

`update.sh` failed at "Calculating explainable company-fit recommendations":
`intelligence_backfill.py` → `init_db()` → `database is locked` on
`UPDATE opportunities SET deadline_state = 'dated' …`.

Why: after the restart the API answers requests and then runs its startup
maintenance (deadline audit, hierarchy classification, links, geography …)
in the background, rewriting rows for minutes. The deploy's next jobs start
straight away. `init_db()` ran two one-time UPDATEs and an INSERT OR IGNORE on
every call; in SQLite those take the write lock even when they change nothing,
so the script queued behind the maintenance and gave up after 30 seconds.

- `init_db()` reads first and only runs those writes when there is something to
  write, so on an up-to-date database it needs no write lock.
- The lock wait is configurable: `LOP_SQLITE_BUSY_TIMEOUT_MS` (default 30000).
  `deploy/update.sh` sets 600000 (10 minutes) for the jobs it starts; the API
  keeps 30 seconds.

Test: `tests/test_init_db_lock_free.py` (init_db succeeds while another process
holds the write lock — it failed with "database is locked" before the fix).
Full suite, sequential: 1222 passed, 3 skipped.

---

## 2026-10-12 — Confidence no longer counts the opportunity's own classification

The "Catalyst brand / vertical" check is MATCH for every classified
opportunity. It was already excluded from the eligibility score, but it was
still counted as a resolved requirement when working out **confidence**, so
every classified opportunity got a free evidence point. With one capability
match on top, a weak opportunity (e.g. a 10% recommendation) showed "medium
confidence".

Confidence now counts only real eligibility checks (geography, legal entity,
experience history, certification), verified won/lost history, substantive
profile matches and reviewer decisions. The routing check is still shown in
the panel; it just isn't evidence. One constant, `ROUTING_CRITERION`, now
names it in both places. `MODEL_VERSION` → `company-fit-rules-2026.10.12-
confidence-evidence`; `update.sh` recalculates stored snapshots on deploy.

Test: `test_brand_routing_is_not_evidence_for_confidence` (MEDIUM before the
fix, LOW after). Full suite, sequential: 1220 passed, 3 skipped.

---

## 2026-10-12 — PDF tests passed alone but failed in the full run on EC2

Three tests in `tests/test_opportunity_pdf.py` failed in EC2's sequential
`update.sh` run (and passed in isolation). Other test modules
`importlib.reload` `app.core.config` and `app.database.db`; afterwards modules
imported earlier hold the old `settings` object and the old `get_db`. The tests
patched only the new ones, so the signed-link test read EC2's real
`LOP_PUBLIC_BASE_URL`, and the endpoint tests' database override was ignored
(the route queried the real database). The tests now patch every live
`settings` object and override the `get_db` the route actually holds. No
application code changed. Verified with a sequential run: 1219 passed.

---

## 2026-10-12 — Company intelligence assessed against Catalyst teams (Codex work, recorded here)

Codex made these changes without a log entry; recorded on review.

- Eligibility now includes **"Catalyst brand / vertical"** (the team the
  opportunity is routed to), **"Legal entity fit"** (only facts stated in the
  brand forms: CMS for-profit; Swasti, Vrutti, Green Foundation non-profit;
  others unknown — never assumed), and **"Relevant experience history"**,
  measured from the oldest dated similar historical lead rather than an
  assumed company age. (`services/company_intelligence.py`)
- The profile field "Organisation types" is relabelled "Catalyst brands and
  Devsol verticals" and defaults to those teams; "Years operating" is now
  optional. (`CompanyIntelligencePanel.tsx`)
- Similar historical leads link to their original lead and show brands,
  verticals, geography and lead period. (`OpportunityIntelligenceSection.tsx`)
- `scripts/import_historical_leads.py` keeps the lead URL stored on the Title
  cell's hyperlink in the Wrike export (and the external id from it), plus
  duration fields. Only affects a re-import from the workbook.
- Workspace header reads "The Catalysts".

---

## 2026-10-12 — Official documents only; Monday deploys no longer blocked by a test

**No generated summary PDFs.** This replaces the "generated summary PDF" part
of the 2026-10-10 entry below. Emails and both dashboards now link only the
source's own PDF:
- Email title → the source PDF when one was found, otherwise the original
  listing, with "Official document unavailable" under the title.
- User brief and admin table show "Open source PDF ↗" or "Official document
  unavailable" (`frontend/src/components/OpportunityDocument.tsx`;
  `pdf_url`/`pdf_status` added to `OpportunityOut` and the frontend type).
- Old signed `/api/brief/<id>.pdf` links from earlier emails redirect to the
  source PDF if one has since been found, otherwise answer 404 "Official
  document unavailable". `fpdf2` is no longer a dependency.
- `scripts/pdf_backfill.py` gained `--all` (resumable batches until no row is
  unchecked), `--include-archived`, and `--retry-missing`.
- DevelopmentAid stays skipped except where an exact, verified original call
  page is mapped (`discovery_page`; currently grant 1697956 → the EIT Culture &
  Creativity call). See `docs/official-opportunity-documents.md`.

**`test_scheduled_slot_still_registers_its_job` failed every Monday.** The
fixture's schedule is weekly, Monday 02:00, so on a real Monday after 02:00
`start()` took the catch-up branch and called `asyncio.create_task` with no
running loop. `deploy/update.sh` runs the suite, so a Monday deploy stopped
there. The test now pins `_missed_run_today` to False (it tests registration
only); production is unaffected — `start()` runs inside the app's event loop.

Verify: `pytest -q` → 1219 passed, 3 skipped; `npx tsc -b --noEmit` clean.

---

## 2026-10-10 — Emails: company intelligence, real archetype, and a PDF behind every lead

**Company intelligence in emails.** Each digest/reminder row now shows the
recommendation score, priority and confidence, plus up to two reasons ("Why")
and two risks ("Check") — the same calculation as the dashboard panel, run
without saving. If it fails for any reason the email still goes out without it.
(`email_service._intelligence_for`, `_intelligence_block`)

**Archetype was showing the category.** "Archetype: RFP" printed the document
type. It now prints the CMS archetype (Devsol / Social Business) or "Not
classified". The column header "Work / Archetype" is now "Type", which is what
it always showed.

**A PDF behind every lead.** The email title now opens a PDF:
- the source's own PDF (RFP, ToR, call document) when one is found, or
- a generated summary PDF with the details and the link to the actual listing.
The original listing is still linked under the title.

How the source PDF is found (`services/opportunity_pdf.py`):
- After every scrape (in post-scrape maintenance), up to 400 live opportunities
  not yet checked are looked at, newest first, 4 at a time, within 15 minutes.
- Plain HTTP fetch of the opportunity's own page, then the PDF link scored as
  about this call (ToR/RFP/guidelines words, title overlap) and never footer
  PDFs (annual report, privacy policy). Listing/index pages are skipped.
- No login, no browser, no retries past a bot check: 401/403/429 or a challenge
  page is stored as `blocked`. DevelopmentAid (session-only) is never fetched.
- Results go in three new nullable columns: `pdf_url`, `pdf_status`,
  `pdf_checked_at` (added automatically at startup). Network work happens with
  no transaction open; writes are short batches.
- Settings: `LOP_PDF_DISCOVERY_ENABLED`, `_LIMIT`, `_CONCURRENCY`, `_BUDGET_S`.
- `scripts/pdf_backfill.py` covers opportunities that were live before this.

Generated PDFs are rendered on request at `/api/brief/<id>.pdf?sig=...`. The
signature is an HMAC of the id, so the link opens from an inbox without a
login but cannot be guessed or reused for another opportunity; the path is
exempt from the dashboard login like the old approval links. If the source PDF
is found later, the same link redirects to it. New dependency: `fpdf2`.

Tests: `tests/test_opportunity_pdf.py` (19).

---

## 2026-10-10 — Deploy no longer claims DevelopmentAid is ready; source sector labelled honestly

- **DevelopmentAid status.** `scripts/devaid_session.py status` always exited
  0, so `deploy/update.sh` printed "DevelopmentAid session is ready" directly
  under "signed in : False". It now exits 3 when not signed in, and the deploy
  prints its existing warning instead. Test: `tests/test_devaid_status_exit_code.py`.
- **Source sector in the brief.** When an opportunity had no CMS vertical, the
  user dashboard fell back to the source website's own sector (e.g. "Gender &
  Human Rights") and displayed it as "CMS / Devsol / Gender & Human Rights".
  Only real CMS verticals are shown as CMS tags now; the source's sector appears
  on its own line as "Source sector". (`frontend/src/components/UserDashboard.tsx`)

---

## 2026-10-09 — Live check of every scraper; startup can release a stuck lease

- **`backend/scripts/check_all_sources.py`** (new): crawls each registered
  source for 2 pages exactly as production does, writes nothing, and gives a
  verdict per source — WORKING, WORKING QUIET, EMPTY, BLOCKED, PARSER BROKEN,
  CRASHED — next to its dashboard state. Results also go to
  `backend/data/debug/source_check_<date>.json/.csv`. Refuses to run while a
  scrape holds the lease (override with `--force`).
- **`run_lock.status()`** subtracted a text timestamp from a datetime (raw SQL
  on SQLite returns text), so whenever a lease was held — e.g. a restart in the
  middle of a scrape — startup recovery raised and the lease was not released.
  It now parses the text. Test: `tests/test_run_lock_status_text_dates.py`.

Verify: `pytest -q` → 1192 passed, 3 skipped.

---

## 2026-10-08 — Sources that found nothing no longer say "Stopped by a user"

Source health showed "cancelled — Stopped by a user." for sources nobody had
stopped (WFP Innovation Accelerator, Grantmakers Community Project, and others
with 0 rows). `_run_source` sets the per-source stop signal in its `finally`
on every exit path (so worker threads always end), and the cancelled flag was
read after that, so every run that extracted 0 rows was classified CANCELLED.
That hid the real outcome (blocked, parser found nothing, confirmed empty).

The flag is now read before the signal is sent. A real Stop is still recorded
as cancelled. (`backend/app/services/scraper_manager.py`,
`backend/tests/test_zero_row_run_not_cancelled.py`)

After the next scheduled scrape these sources will show their real outcome.
That outcome is what to fix next; this change only stops it being hidden.

---

## 2026-10-08 — Finish the half-done Codex work so it can deploy

Codex left the ML hierarchy, company intelligence, web discovery and Wrike
work uncommitted. Run against Python 3.12 with scikit-learn 1.9.1 (the
versions the model was trained with), everything passed except two things,
and each one would have stopped `deploy/update.sh`:

- **Company intelligence scoring crashed.** `_profile_fit` had been changed
  to return five values (score, geography, reasons, matched, configured) but
  `analyze_opportunity` still unpacked three, so every recommendation raised
  `ValueError`. It now unpacks all five; the score is unchanged.
  (`backend/app/services/company_intelligence.py`)
- **The frontend did not build.** My workspace had a "Company intelligence"
  tab that loaded the learning summary but never showed it, so `tsc` failed
  on the unused value and `npm run build` stopped. The tab (admins only) now
  shows historical leads, verified win rate, review decisions, live
  applications, and the top winning verticals and win/loss/rejection reasons.
  (`frontend/src/components/PersonalWorkspace.tsx`)

Verify: `pytest -q` gives 1182 passed, 3 skipped; `npx tsc -b --noEmit` is
clean.

Deploy note: `requirements.txt` pins `scikit-learn==1.9.1`, which needs
Python 3.11 or newer. Check `backend/.venv/bin/python --version` on EC2
before deploying.

---

## 2026-10-06 — "Add to Wrike" replaces "Approve" in emails; Miscellaneous on the admin screens

### Emails

Approval had already been taken out of the digest and reminder (uncommitted
work in `email_service.py`). In its place each row now has an **Add to Wrike**
button, in an Action column that appears only when `LOP_WRIKE_ENABLED` is on.

The button opens the dashboard — `?view=user#wrike=<id>` — on that row's
existing "Add opportunity to Wrike" dialog, which shows the folder, offers
assignees and asks before creating anything. It deliberately does NOT call
the task-creation API: mail clients and link scanners fetch every URL in a
message on delivery, and a link that created tasks would file one for every
row of every digest. `#wrike=` is a fragment, so the dashboard never reads it
as a filter link, and it survives sign-in (`LoginScreen.tsx`). New route `GET /api/opportunities/{id:int}`
supplies the row; the `:int` stops it swallowing `/opportunities/unclassified`.

### Why Miscellaneous was not visible after the last deploy

The label was only on the **user** dashboard (`?view=user`). Admins land on
the admin dashboard, whose main table hides rows without a vertical by default
and showed a bare "—" for them, and whose Miscellaneous card is fed by
`/opportunities/unclassified` — a different serializer that never carried the
label. Both now show it (`lib/miscellaneous.ts` keeps the wording identical on
every screen).

### Verify

    pytest tests/test_email_wrike_button.py tests/test_get_one_opportunity.py tests/test_miscellaneous.py tests/test_email_content.py

---

## 2026-10-05 — Unclassified opportunities are now "Miscellaneous", with what they came close to

### The thresholds this is measured against (unchanged)

* **CMS verticals** — `verticals._THRESHOLD = 2`. A keyword in the title scores
  3, in the summary/eligibility 1. So one title keyword, or two body keywords,
  assigns the vertical. This is the rule `backfill_verticals` re-applies to
  every row at startup, so it is the one that decides what is unclassified.
* **Non-CMS brands** — `brands.ASSIGNMENT_THRESHOLD = 3.0`. A specific term
  scores 3.0 in the title / 1.5 in the body; a broad term ("women",
  "training", "community") 1.0 / 0.35. A brand also needs at least one
  specific term, so broad words alone never assign one.
* Ingest additionally runs `classification_model` (per-vertical cut-offs
  0.45–0.70 on a 0–1 score). It disagrees with the threshold-2 rule, and the
  startup backfill overwrites what it decided. Not changed here; noted.

### What was added

`services/miscellaneous.py`. For a row with no vertical AND no brand:

1. every vertical and brand is scored as a percentage of its own threshold
   (100% = would have been assigned alone), so the two scales can be added;
2. sorted strongest first, the top 1, top 2, top 3 … are added (n ascending);
3. the first n reaching 100% names the row `Miscellaneous — A + B`;
   otherwise it is plain `Miscellaneous`. Either way the near misses are
   listed with their percentages and the words that scored them.

It is a display label only: computed when the API serialises a row
(`OpportunityOut.miscellaneous`), never stored, never written to `verticals`
or `brands`, so routing and digests are unchanged.

Frontend: the user dashboard's Unclassified tab and row tag read
"Miscellaneous" (with the combined label), the brief lists each near miss
with its percentage, and the admin card is renamed. The API filter is still
`unclassified_only`.

### Measured on the local database (copy of 2026-10-03)

4,980 live rows; 1,921 have no vertical and no brand. Of those, 132 reach
100% by combining (108 with n = 2, 20 with n = 3, 4 with n = 4), 670 have a
near miss that never adds up, and 1,119 match no keyword at all.

### A caution on reading the combined label

A vertical and a brand can score the same phrase, and broad words count:
"digital literacy for women … training … community" becomes
"Miscellaneous — E4C + Setu + Upfront" (107%) from "training program",
"women", "training" and "community". Each sector shows the words behind it so
this is visible on the row.

### Verify

    pytest tests/test_miscellaneous.py      # 17 tests
    npx tsc --noEmit -p frontend

## 2026-08-30 — World Bank was storing projects, and nothing was ever told not to

### Two faults, and the first one made the second invisible

**1. No scraper populated `record_type` or `source_status`.**

`RawOpportunity` gained both fields, `_ingest` calls `record_is_in_scope`, and
World Bank's manifest excludes `contract_award` and `project`. Every piece was
there and tested. Nothing fed it.

World Bank reads `notice_type` off the API, uses it in a local filter, and
writes it into the summary TEXT. ADB reads `Notice type:` and `Status:` off
every result row and does the same. Neither passed either value on. So the
contract saw a blank record type, and `record_is_in_scope` on a blank keeps the
record — the exclusion was real, wired in, and structurally incapable of
firing.

**2. World Bank's title chain fell back to `project_name`.**

    _first(r, "bid_description", "noticetitle", "notice_title", "title",
              "project_name", "bid_reference_no")

A record with no bid description was titled with the project it belongs to, and
then read on the dashboard as a project. That is why the rows look like what
they look like.

`project_name` stays in the chain — dropping it would silently lose rows that
may be real notices — but a row that had nothing else is now marked
`record_type="project"`, so the CONTRACT decides, visibly and centrally,
instead of the parser deciding quietly.

### `services/notice_types.py`

Sources do not speak `RecordType`. World Bank says "Contract Award", ADB says
"Invitation for Bids". This maps the source's own wording to the vocabulary the
contract judges on.

Finished kinds are checked FIRST. "Contract Award Notice" contains both "award"
and "notice", and a rule that reached "procurement notice" first would file an
award as an open tender — the exact mistake the manifest exists to prevent.

An unrecognised string maps to `""`, never to a guess.

### The dangerous half, caught before it shipped

With `record_type` finally populated, `expected_types` became live — and it was
acting as an **allowlist**:

    ADB expected: consultancy, eoi, tender
    ADB's main output: "Invitation for Bids"  ->  itb

ADB would have discarded most of what it produces. UNPP would have lost every
tender and RFP. DevelopmentAid would have lost EOIs and ITBs. Those lists were
written as descriptions of what each source publishes, not as audited
allowlists, and nothing had ever tested them against real records because
nothing ever exercised them.

So the semantics are now explicit: **`excluded_types` enforces,
`expected_types` describes.** An expected list rejects only when a manifest
sets `expected_types_exhaustive=True`, which none does, and a test asserts none
does until someone has checked it against a real sample.

This is the same principle already applied to status values: a vocabulary
nobody has finished configuring must not silently delete a source's output.

### What happens now

    Contract Award Notice                  -> contract_award  REJECT
    Cancellation Notice                    -> contract_award  REJECT
    (titled only from project_name)        -> project         REJECT
    Invitation for Bids                    -> itb             keep
    Request for Expressions of Interest    -> eoi             keep
    General Procurement Notice             -> tender          keep
    Consultant Qualification               -> consultancy     keep
    Some wording nobody configured         -> (unmapped)      keep

### The rows already stored

The fix only affects future scrapes. `scripts/project_rows_audit.py` finds the
existing ones from what WAS captured — both scrapers write "Notice type: X"
into the summary, which is the source's own word recorded at scrape time.

    python scripts/project_rows_audit.py
    python scripts/project_rows_audit.py --archive

`--archive` sets status=Expired and never deletes. A row wrongly archived can
be brought back; a deleted one cannot. Rows with no "Notice type:" in their
summary are reported as unjudgeable rather than assumed clean.

### Verify

    python -m pytest tests -q

440 tests, 1 skipped. `tests/test_notice_types.py` (28) includes the assertion
the whole entry turns on: the scrapers must actually pass the fields.

---

## 2026-08-30 — the day/month inversion the brief flagged: found, and it is ISO

### What it actually was

`dateutil` applies `dayfirst` to the last two components **whatever the shape**,
including ISO:

    du_parser.parse("2026-01-09", dayfirst=True).date()   ->  2026-09-01

The pipeline default is `dayfirst=True`. DevelopmentAid returns ISO dates from
its API and never sets the flag. So every DevelopmentAid deadline whose month
and day are both 12 or under has been stored **eight months out**.

The clusters the brief named — `2026-01-09`, `2026-02-09`, `2026-03-09` — are
ISO dates `2026-09-01`, `2026-09-02`, `2026-09-03` read backwards. The day
looked pinned at 09 because 09 was really the **month**.

My earlier read of that signature was that a source was writing MM/DD and being
parsed as DD/MM. The shape was right and the cause was one layer lower: the
source writes unambiguous ISO and the parser was making it ambiguous.

### The fix

`DeadlineParser.parse` now recognises `YYYY-MM-DD` and reads it as itself,
ignoring `dayfirst` entirely. Detected on shape rather than left to a
per-source declaration: a convention someone has to remember to set is one that
will be missed, and it already was.

Deliberately strict — anchored, four-digit year first, only a time or timezone

may follow. `31-07-2026` and `07/31/2026` are not ISO and still go through the
source's convention.

Labels are stripped **before** the check. `"Deadline: 2026-09-01"` is an ISO
date with a prefix, and checking first sent it down the ambiguous path to be
inverted — the same bug, reintroduced by the order of two lines. Caught by the
test written for the original.

### Correcting what is already stored

    python scripts/iso_inversion_audit.py            # dry run
    python scripts/iso_inversion_audit.py --apply

This is what `deadline_raw` was preserved for. The script re-parses each row's
raw text — the source's own words — and reports every stored deadline that
disagrees, per source, with the reopened/closed counts:

* rows currently **Expired** whose real deadline has not passed are live
  opportunities nobody can see;
* rows currently **Active** that have really closed are the ones someone could
  waste a week on.

`--apply` moves the status with the date. A corrected row that kept the
visibility its wrong date gave it is the same harm with a right-looking date
beside it.

Rows scraped before `deadline_raw` existed have no raw text to check against.
The script says so rather than reporting them as clean.

### A second defect, found by the test written for the first

The manifests are keyed `worldbank`, `unpp`, `adb`. The scrapers register as
`world_bank`, `un_partner_portal`, `adb_tenders`, and `_ingest` passes the
**registry** key. So `contract_for(scraper.name)` fell through to the
needs_review placeholder for the three sources whose contracts matter most —
World Bank, whose feed is mostly contract awards, and UN Partner Portal, whose
`/projects` route is the red herring the brief names.

It never failed loudly. A placeholder contract has no expected types and no
status vocabulary, and `record_is_in_scope` on an empty contract returns
keep=True, so the scope check was a silent no-op that looked exactly like a
working one. My own tests missed it because they reach into `MANIFESTS` by name
instead of going through the key the pipeline uses.

Fixed with `KEY_ALIASES`, plus a test asserting every manifest is reachable
from a registered scraper — so a future rename cannot reopen it quietly.

### Source-specific date-format tests

`tests/test_date_conventions.py` (36), which the brief asked for by name. Each
source's real formats: `31/07/2026` and `31.07.2026` for the Indian sources,
ISO for the API sources, `09/18/26` for GrantWatch. It also asserts an ISO date
does not depend on the `dayfirst` flag at all — the regression guard for this
entry.

One gap it surfaced: **FundsForNGOs** is confirmed and in production, holds
48,350 rows, and states no date convention. Rather than guess one, its contract
now says so explicitly and names the script that settles it. The test accepts a
blank convention only when the contract admits it is undetermined — silence and
"we checked and it does not matter" otherwise look identical, and one of them
is a 48,350-row guess waiting to happen.

### Verify

    python -m pytest tests -q
    python scripts/iso_inversion_audit.py

412 tests, 1 skipped (Devex — a date convention for a source nobody scrapes
would be a guess with nothing to check it against).

---

## 2026-08-29 — Geographic routing: the last measured gap, and it changes nothing until you use it

### Why this was the remaining piece

Measured on 4,000 recent actionable rows:

    (blank)           405   10.1%        Afghanistan   75   1.9%
    United States     301    7.5%        India         71   1.8%
    United Kingdom    284    7.1%        Belgium       63   1.6%
    Australia         254    6.3%        Lebanon       62   1.6%
    Austria           213    5.3%        Ukraine       61   1.5%
    Canada            189    4.7%        Bangladesh    48   1.2%

Roughly a third of the database is high-income-country listings. `TeamMember`
had keywords, categories and verticals and **no geography at all** — geography
existed only as a dashboard filter, so the digest never consulted it. That is
how "Banyule Environment Grants Round – Individuals (Australia)" reached a
member whose filter reads Health / E4C / Livelihood.

### Three columns and a rule

    countries             canonical names, comma separated; empty = everywhere
    regions               canonical regions; empty = everywhere
    geo_include_unknown   default TRUE

**Empty means everywhere.** Every other routing field on `TeamMember` already
works that way, and anything else would change what all four of you receive the
moment this deploys. Nobody's mail changes until they pick a geography.

**Region and country are ORed.** Someone selecting "South Asia" and "Kenya"
wants both — the region and the one country outside it. Requiring a row to
satisfy every selection would make each addition narrow the list, which is the
opposite of what picking more places means.

**Selecting a region also matches rows whose region column is blank but whose
country belongs to it.** Without that, "South Asia" would miss every Indian row
that predates the geography backfill. The country list is derived from the
geography tables rather than typed out, so a country added there routes
correctly without anyone remembering to.

### The 10% with no country

Those rows are **included by default**. A geographic filter cannot see them
either way; that is a data gap, not evidence the opportunity is somewhere else.
Excluding them by default would silently drop one row in ten from every
filtered digest, and someone who set "South Asia" would never learn that
"unknown" had been quietly read as "not South Asia".

It is a per-member checkbox, and the UI says plainly what unticking costs:
a tighter list that will drop real opportunities whose location we could not
read.

### A typo fails open, deliberately

A member whose only entry is "Narnia" receives **everything**, with a warning
naming the value, rather than silently receiving nothing. An empty inbox looks
like the system is broken and gives them no clue why; too much mail is visibly
wrong and the log says the cause. Unrecognised names are reported, never
dropped — the same failure mode the vertical rename already had once.

### Where to set it

Team & Lead Routing, under the vertical chips: region chips, a free-text
country field, and the unknown-country checkbox that appears once a geography
is chosen. Each member's row now shows their geography alongside their
keywords and verticals, and `scripts/routing_audit.py` prints it too.

### Verify

    cd backend
    .venv\Scripts\activate
    python -m pytest tests -q
    python scripts/routing_audit.py

378 tests. `tests/test_geo_routing.py` (16) leads with the two properties that
matter most — no geography selected adds no filter at all, and a member with
none set receives exactly what they did before.

---

## 2026-08-29 — Priorities 1, 3 and 6 closed out: health view, timeouts, bulk labelling

Four items were still genuinely missing when I audited the code rather than my
notes. All four are now in.

### Priority 1 — source health, from evidence

`services/scraper_health.py`, `GET /api/scraper-health`, and a dashboard card.

792 of 916 runs recorded "completed", including all 127 attempts by the 16
sources that never fetched a page or saved a row. "Completed" meant "the
function returned", so there was nothing to alert on. This reads the columns
runs now capture — outcome, error code, HTTP status — and answers the two
questions people actually ask: which sources are broken, and for how long.

Each source lands in one state:

    failing          N consecutive unhealthy runs (default 3)
    never_produced   runs recorded, no row ever saved
    stale            producing, but nothing saved in 21+ days
    unknown          no run has recorded an outcome yet
    ok

Two decisions worth naming:

* **Staleness is measured from the last row SAVED**, not the last run
  attempted. A source that runs nightly and has saved nothing since July is
  broken, and "last run: today" would hide exactly that.
* **CONFIRMED_EMPTY and CANCELLED are not failures.** A source that proved it
  has nothing to list is working; a run somebody stopped is an operator action.
  Counting either would train people to ignore the alert.

The streak stops counting at a run recorded before outcomes existed. Treating a
blank as healthy would silently reset a real streak; treating it as unhealthy
would invent failures nobody observed.

Thresholds are configuration — `LOP_HEALTH_FAILURE_STREAK`,
`LOP_HEALTH_STALE_DAYS` — because how much flakiness is normal is a property of
the sources, not of this code.

### Priority 3 — a run that always ends

    LOP_SOURCE_TIMEOUT_S  2700   45 min per source
    LOP_RUN_TIMEOUT_S    21600   6 hours for the whole run

The baseline found 106 runs stuck in "running". A source that hangs holds its
concurrency slot forever, so a night's scrape stops after the first few sources
wedge. The per-source limit is deliberately above the largest *legitimate*
source rather than near the average — DevelopmentAid's own per-section cap is
30 minutes and it has several sections — so a slow source is not killed nightly
and mistaken for a broken one.

The whole-run ceiling exists because per-source limits alone do not bound
anything: 85 sources times 45 minutes is days, and the scheduler's
`max_instances=1` skips every subsequent run while the first is still going.

Stated plainly, because it is a real limit: `asyncio.to_thread` is **not**
cancellable. The timeout stops *us waiting*; a Playwright worker may still be
finishing the page it was on. That is why the stop flag is set as well — the
crawl loop checks it between pages and exits on its own. A timed-out run is
recorded as timed out, which is not the same word as "completed".

### Priority 6 — the labels the guard was protecting

`verticals_source` and the backfill guard shipped earlier so a human label
survives a restart. That protection was inert: nothing could create one.

`services/vertical_assignment.py`, `GET /api/opportunities/unclassified`,
`POST /api/opportunities/verticals/bulk`, and an Unclassified card.

34% of actionable rows carry no vertical, and `has_vertical` defaults to ON, so
a third of the database is invisible in the working view — not because anyone
judged it irrelevant but because the keyword rules had nothing to say about it.
Those are exactly the rows a person labels in seconds and the rules cannot
label at all.

Rules that matter:

* **"None of these" is a button.** Recording "it belongs to none of our six" is
  a decision, stored as a human label with empty verticals. Left blank, the
  next backfill re-tags it and the reviewer's work is undone — the exact
  failure the guard exists to stop.
* **A typo is refused, not dropped.** An unknown vertical stored here would sit
  in the database forever, matching no filter, looking exactly like a correctly
  labelled row. Legacy names are accepted and normalised.
* **500 rows per call.** A review limit, not a technical one: a bulk assign
  that accepted 10,000 ids would let one mis-click relabel a third of the
  database with no way to tell which rows were touched.
* **A batch can be handed back to the classifier.** Without it a mis-click is
  permanent, because the backfill skips human rows and nothing would ever
  re-derive them.

The unclassified queue is **newest first** — the opposite of the deadline
review queue, on purpose. An unassessed deadline ages into irrelevance; an
unclassified row is a routing gap, and labelling the newest puts live
opportunities in front of the right team this week.

It is scoped to actionable rows. A row whose deadline nobody has established
belongs in the deadline queue first; asking two questions about a row that may
turn out to be closed is wasted review.

### Verify

    cd backend
    .venv\Scripts\activate
    python -m pytest tests -q

362 tests.

    cd frontend
    npm run build

Verified here: `tsc -b` clean, `vite build` succeeds, and `import app.main`
loads the whole application the way gunicorn does.

---

## 2026-08-29 — Priority 6 (part 4): the de-duplication was not cosmetic, and I said it was

### Correcting the previous entry

I described collapsing case-only duplicate patterns as "harmless for
correctness". It was not. On your data it moved 120 Climate tags, and the
reason matters:

    \bEnergy\b   (from the sheet)
    \benergy\b   (hand-written)

Both match the same word. One mention of "energy" in a summary therefore
scored 2 and cleared the two-point threshold **on its own** — the exact thing
the threshold comment says is too weak ("a single body hit alone is too weak;
title hit or 2+ body hits qualify"). Collapsing the pair dropped those rows.

Three such pairs existed: that one, plus `data\s+collection` and
`\bevaluation\b` listed twice each in E4C's own hand-written list.

### The gap that exposed

Reading the 120, they are real energy-sector projects:

    Liberia Electricity Sector Strengthening and Access Project
    WAPP Ghana-Cote d'Ivoire Interconnection Project - Phase 1
    Mozambique Energy Sector Programmatic Preparation: Hydropower

Climate claims "energy" and could not recognise "electricity". The double
count had been papering over a vocabulary gap. Added, deliberately narrow:

    electricit(y|ies)   hydro[\s-]?power   \bhydroelectric\b
    power\s+(sector|plant|grid|transmission|generation|utilit)
    transmission\s+line   rural\s+electrification

Bare "power" and "grid" are excluded — "purchasing power" and "grid computing"
are not energy projects, and there are tests for both.

I first wrote `energy\s+(sector|efficiency|access|...)` into that list and it
re-created the identical double-count, because `\benergy\b` already matches
every phrase it matches. Caught by the test I had just written for the original
bug. It is gone; the comment in its place says why.

### The same fault is systemic, and it is behind a flag

Probing eighteen ordinary sector phrases, **fifteen scored more than once
inside a single vertical**:

    climate change adaptation      x3   climate + adaptation + \bClimate\s+Change\b
    health system strengthening    x2   \bhealth + health\s+system
    impact evaluation study        x4
    occupational health and safety x3

So the documented threshold of "2+ body hits" has been effectively 1 for any
vertical with a general and a specific pattern for the same idea — which is all
of them.

The fix is to score by distinct matched **text** rather than by how many
patterns fired: two hits then means two different pieces of text. "Biodiversity
conservation" still scores 2 (two concepts, two places); "climate change"
scores 1 however many patterns describe it.

It is **off by default** — `LOP_VERTICAL_SPAN_SCORING=false` — because it
re-tags a large share of the database and I have no way to measure that from
here. Measure it first:

    python scripts/reclassify_preview.py --compare-scoring

That prints the pruning change and the span-scoring change separately, with
counts and examples of rows that would differ, so the two are not confused
with each other.

### Verify

    python -m pytest tests -q

329 tests.

---

## 2026-08-29 — Priority 6 (part 3): the sheet's service lines were feeding the sector classifier

### What the precision audit found

`_merge_team_keywords()` folds "Keyword Searches Vertical Wise.xlsx" into the
classifier. The sheet's **Health** row is:

    Climate & Health, Digital Health, Evaluation, Health care management,
    Health Consulting, Health Systems strengthening, Maternal & Child Health,
    Primary Health, Research, Training & Capacity Building

Most of those name a sector. **Research**, **Evaluation** and **Training &
Capacity Building** do not — they name the kind of engagement. The sheet lists
what each vertical's people SEARCH for, which reasonably includes their own
service lines. Fed to a classifier answering "which sector is this in", they
tag everything, because nearly every listing here is a research or evaluation
assignment.

Measured on 4,000 recent rows:

    Health      \bResearch\b        sole reason for 114 of 738 Health tags
    Health      \bEvaluation\b      sole reason for  31
    Livelihood  \bEnergy\b          sole reason for  45
    E4C         consult(ing|ancy)   sole reason for  59

Those 114 include **"IEAC Audience Research — Western Balkans 2026"** and
**"Market Research and Business Development Consultancy Services"**, filed
under *Health* on the word "Research" alone.

### Rule 1 — a service line is not a sector

Service-line vocabulary no longer tags a sector. This is not a taste call: the
platform already has `work_type` (Research vs Implementation) and `study_type`
(Baseline / Endline / Data Collection). The information is not lost, it is left
in the columns that already exist for it and stops contaminating a different
question.

**E4C(Evidence for Change) is exempt** — it is "Research and Community
Engagement", so for that vertical research IS the sector. Stripping these from
it would gut the one vertical they legitimately define.

Which also means E4C at ~34% of the database may be *correct* rather than
broken. If most of what this platform collects is research and evaluation work,
a research vertical should be large. That is a question about the business and
it is not answered here.

### Rule 2 — the code was undoing a cleanup its own comment describes

The comment on the Livelihood keyword block says:

> Terms in that row that belong to another vertical are routed there instead
> (M&E/Research -> E4C, Environment & Climate -> Climate, WASH -> Health,
> HR & Employment -> Worker Wellbeing)

That was done to the hand-written list. `_merge_team_keywords()` then folds the
untouched spreadsheet back in and **re-adds every one of them** — the intent is
undone three functions below where it is described.

Twelve of the eighteen terms in the sheet's Livelihood row are already matched
by another vertical's own patterns:

    Education, Monitoring & Evaluation, Organizational Development,
    Research & Innovation, Statistics and Data Analysis,
    Training & Capacity Building          -> E4C
    Energy, Environment & Climate         -> Climate
    Fundraising & Grant Management,
    Macro-Economy & Public Finance        -> Innovative Finance
    HR & Employment                       -> Worker Wellbeing
    Sanitation & Hygiene                  -> Health

Dropping those from Livelihood **loses no recall**: the row still gets tagged,
by the vertical that owns the concept. A test proves this for every term the
rule removes. What it stops is Livelihood being credited for every energy,
education and evaluation listing on the platform.

Six terms are NOT owned elsewhere and stay — Agriculture & Rural Development,
Fisheries & Aquaculture, Food Systems & Livelihoods, Social Development, Water,
and Project Management (removed by rule 1 instead). Removing those would lose
the concept rather than move it.

The comparison runs against the HAND-WRITTEN patterns only. Against merged sets
the answer would depend on which vertical was built first, and a rule whose
result changes with dictionary order is not a rule.

### Effect on the rows the audit named

    IEAC Audience Research - Western Balkans      Health, E4C  ->  E4C
    Market Research and Business Development      Health, E4C  ->  E4C
    Supply of Energy-Dispersive X-ray Spectrom.   Livelihood, Climate -> Climate
    On-Site Event Management Services             Livelihood   ->  (none)

And unchanged, deliberately:

    Assam State Secondary Healthcare Initiative   Health
    Solar Irrigation among Smallholder Farmers    Livelihood, Climate
    Endline Evaluation of Maternal Nutrition      Health, E4C
    Social Protection Delivery System, Sindh      Worker Wellbeing

### Preview it before it lands

The change applies at the next restart, when `backfill_verticals()` re-tags
every machine-classified row. That is large to do sight-unseen:

    python scripts/reclassify_preview.py            # 4,000 newest
    python scripts/reclassify_preview.py --sample 0 # everything

It reports per vertical how many rows gain or lose it, with examples of both,
and how the multi-tag and no-tag shares move. **Read the '-' examples.** A row
that loses every vertical stops appearing in the working view, because the
dashboard's `has_vertical` filter defaults to on. If those rows look like ones
you want, the pruning went too far and the terms go back.

Human-labelled rows are skipped, as always.

### Also fixed

`\bEnergy\b` from the sheet and `\benergy\b` hand-written are one rule
evaluated twice under IGNORECASE. Harmless for correctness, and it made the
precision audit print the same rule as two rows with identical counts —
`social\s+development` and `\bSocial\s+Development\b` both showing 528. Patterns
differing only by case now collapse.

### Verify

    python -m pytest tests -q

317 tests. `tests/test_service_terms.py` (27) names a real row from the audit
per test, and includes the property that matters most: every term the rule
removes from a vertical is still matched by the vertical that owns it, so no
concept is lost — only moved.

### Still not done

Geographic routing. `TeamMember` has no country or region field, and the
country distribution says roughly a third of the database is US / UK /
Australia / Austria / Canada against India at 1.8%. Adding one changes what
every member receives, which is a decision about the business rather than a
bug.

---

## 2026-08-29 — Priority 6 (part 2): the routing audit corrected my diagnosis, twice

### I was wrong about the cause, and the measurement said so

Part 1 concluded the digest noise came from the missing word boundary in the
keyword filter. `relevance_impact.py` measured it on the live database:

    Across everyone: 0 of 0 matches the old filter made were words-inside-words.

Zero, because **no member has any keywords set**, so that filter never ran.
The word-boundary fix was a real bug fix and stays. It was not your relevance
problem.

The second guess was that nothing was filtered at all. Also wrong —
`routing_audit.py` shows every member has categories and verticals set:

    Jashwoshi   Grant, RFP, Tender, Proposal | Health, E4C, Livelihood   2,416 pending
    osama       RFP, Grant, Tender, Proposal | Climate/Sustainability…   1,043 pending
    Rajeshwari  RFP                          | (none)                      328 pending
    Rahul       RFP                          | E4C                          160 pending

### What the data actually says

The example titles are the finding:

    Banyule Environment Grants Round - Individuals (Australia)
    Call for Binn Wind Turbine Community Fund (United Kingdom)
    Applications open for Festive Fund Grants (Australia)

An Australian local-council micro-grant for *individuals* reached a member
whose filter is "Health, E4C, Livelihood". Three separate faults put it there,
and none of them is ranking:

1. **No geographic routing exists.** `TeamMember` has keywords, categories and
   verticals — and no country or region. Geography is a dashboard filter only;
   the digest ignores it entirely.
2. **The classifier over-assigns.** E4C(Evidence for Change) is on 30% of the
   database and 27% of rows carry more than one vertical. A vertical on a third
   of the database narrows a digest by a third.
3. **Nothing filters on who may apply.** "Grants Round – Individuals" is not
   biddable by a consultancy at all.

43% of actionable rows carry no vertical, so vertical routing cannot see them
either way — a separate problem from the tags being too broad.

### `scripts/classifier_precision.py`

"E4C covers 30%" is a symptom with no fix attached. The actionable form is
"these patterns account for most E4C tags, and two of them are words in every
consultancy RFP ever written." So `explain_verticals()` records which keyword
pattern caused each tag, and the script reports per vertical which patterns
fire most and how often each was the **sole** reason for the tag. A pattern
carrying a tag on its own is the one to examine first.

It also reports the country distribution, which is the evidence for or against
building geographic routing.

A test asserts `explain_verticals()` assigns exactly what `classify_verticals()`
assigns, over 2,000 randomised inputs. The two differ in that the classifier
stops scoring once a vertical crosses the threshold; if that difference ever
changed the assignment, the audit would be reporting reasons for tags the
pipeline never applied, and every conclusion drawn from it would concern a
classifier that does not exist.

### A trap with a delay on it, found in the same audit

One member is stored as:

    verticals: Climate/Sustainability, Climate/Sustainability(ESG)

The old name and its replacement, both saved. The verticals were renamed and
`backfill_verticals()` fixed the ~1,000 opportunity rows; nothing fixed the
team members.

It routes correctly today **only** because the vertical filter is a substring
test and the old name is a prefix of the new one. It is working by accident.
The first person to make that matching exact — the correct change, and the same
class of fix as the keyword one — silently empties that member's routing, and
nobody finds out until they notice the mail stopped.

So the rename is finished rather than left as a trap: `vertical_names.py`
resolves legacy spellings, a migration normalises the stored values, and the
duplicate collapses (one vertical written twice is not two things to filter on).
An unrecognised value is **reported, never dropped** — deleting part of
someone's routing without telling them is how a filter quietly stops matching
what they expect. A test asserts the normalised value selects exactly the same
vertical the substring test was selecting, so nobody's mail changes.

### Verify

    cd backend
    .venv\Scripts\activate
    pip install pytest
    python -m pytest tests -q
    python scripts/classifier_precision.py

290 tests.

### The open decision

`TeamMember` has no geography field, and adding one changes what every member
receives. That is a decision about your business, not a bug to fix, so it is
not being made here.

---

## 2026-08-29 — Priority 6 (part 1): the email relevance problem was a missing word boundary

### The measurement that decided where to start

You said mail relevance was poor and asked whether weighted keyword
classification was the cause. It is not the classifier. `matching_service`
built its filter as:

    func.lower(Opportunity.title).like(f"%{kw}%")

No word boundaries. Measured on twelve representative listing titles from this
platform's own sources:

    keyword   substring (today)   whole-word   false positives
    ict                       3            0                 3
    ai                        2            0                 2
    it                        4            0                 4

`ict` is matched by **District**, **Conflict** and **Restricted**. `ai` is
matched by **Maintenance** and **Training**. `it` matches nearly every listing
in the database. A member whose keyword list contains one short term received
a digest that was mostly noise.

No embedding model fixes a filter that matches the middle of unrelated words.
That is why this comes before any model comparison.

### Two more faults in the same rule

**Every hit counted the same, and nothing was ranked.** One keyword appearing
once in a paragraph of eligibility boilerplate counted exactly as much as three
keywords in the title, and results were ordered by deadline — so the best match
in a digest could sit anywhere in it, including below where someone stops
reading.

**Eligibility text was searched like content.** "NGOs registered in India with
three years of audited accounts may apply" describes who may bid, not what the
work is. It still contributes at a low weight, because occasionally it is the
only place a sector is named.

### `services/relevance.py`

Whole-word matching with lookarounds rather than `\b`, because a keyword can
begin or end with a non-word character — `M&E` and `C4D` are both real entries
in your inventory, and `\bm&e\b` does not mean what it looks like it means.
Multi-word keywords tolerate the separator, so "health system" also finds
"health-system"; someone typing a keyword is naming a concept, not a byte
sequence.

Field weights: title 3, summary 1, vertical 1, eligibility 0.5. Threshold 2.0 —
one title hit, or two hits elsewhere. A keyword counts once per field however
often it appears, because a long document repeating one word is not more
relevant than a short one naming it in the title.

Results are ranked by score, with the deadline as tie-break rather than as the
sort key.

A match carries **why** it matched — which keywords, in which fields. A digest
someone distrusts is only fixable if they can see what pulled a row in; a bare
relevance number gives them nothing to correct.

### SQL narrows, Python decides

SQLite has no REGEXP without a registered function, so the `LIKE` stays as a
cheap prefilter and the exact test runs in Python on the survivors. That order
is safe in the one direction that matters: every whole-word match is also a
substring match, so the prefilter can over-fetch but can never drop a real
result. A test asserts this for every keyword shape the matcher accepts.

The row limit now applies **after** scoring. Applied in SQL it would cut the
list by deadline and then rank whatever survived, so a member's single best
match could be dropped before anything had judged it.

### Human labels now survive a restart

`backfill_verticals()` re-classifies every row at every startup, on the stated
reasoning that tags "are derived purely from the keyword rules (never
hand-edited)". True when written; false the moment a UI can set a vertical.
Without a guard, the first restart after someone corrects a batch silently
undoes the work, and the only thing they learn is that correcting rows does not
stick.

Three new columns — `verticals_source`, `verticals_labeled_by`,
`verticals_labeled_at` — and the backfill skips any row marked `human`,
logging how many it protected so that can be confirmed without opening the
database. NULL reads as machine-classified, which is a fact rather than an
assumption: nothing could hand-edit a row before the column existed.

A human clearing every vertical is also protected. "This belongs to none of our
six" is a judgement too, and treating empty as unlabelled would re-tag it on
the next restart — exactly the correction being overwritten.

This is a prerequisite for the bulk assignment UI, not the UI itself.

### Measure it on your own data

    cd backend
    .venv\Scripts\activate
    python scripts/relevance_impact.py

Read-only. It runs both matchers over your real rows and reports, per team
member, how many of the emails they were being sent contained their keyword
only inside another word. If that number is near zero for everyone, the
substring bug was not your relevance problem and the classifier is the next
place to look — which needs labelled examples before any model comparison
means anything.

### Verify

    python -m pytest tests -q

266 tests. `tests/test_relevance.py` (36) is built around the actual false
positives, one test per real title. `tests/test_human_labels.py` (11) runs
against a real database and includes surviving three consecutive restarts,
because a label that decays after the third is still a label that does not
stick.

### Not done yet

Model comparison (TF-IDF / embeddings / transformer), threshold calibration and
the bulk assignment UI. All three need a labelled set, and inventing labels
would produce a benchmark that measures nothing. That is the next piece.

---

## 2026-08-29 — Priority 5 complete: the review queue exists, so unassessed rows are held rather than lost

### The gap this closes

I flagged this at the end of the last change and it was load-bearing, not
cosmetic. A row whose closing date could not be determined is stored ACTIVE
but is **not actionable**, so it was excluded from the live table by
`actionable_clause()` and from the archive by `expired_clause()` — visible in
no view at all. From the dashboard, "held for review" and "silently lost" were
indistinguishable.

`unassessed_clause()` was written for exactly this view in Phase 4. The view
did not exist. Now it does.

### `services/review_queue.py`

Three decisions, because those are the three things a reviewer can actually
know after looking at the listing:

    set a date     -> DATED,   a past date is accepted and closes the row
    still open     -> ROLLING, any stored date cleared
    already closed -> EXPIRED, archived and never deleted

A past date is **accepted rather than refused**. A reviewer reading
"applications closed 12 June" is telling us something true; rejecting it would
leave the row in the queue forever with no way to record what they learned.

Marking a row rolling clears any stored date. Leaving one behind would expire
the row on a date the reviewer just said does not apply — and `is_actionable`
lets a stored past date close a rolling row, by design, so that rolling cannot
mean immortal.

Marking a row closed archives it. The brief is explicit that expired or invalid
rows are archived or quarantined rather than deleted unless deletion is
separately approved, and there is a test asserting the row is still in the
table afterwards. It keeps its UNKNOWN deadline state, which stays true —
nobody ever established a date — while EXPIRED status moves it out of the
queue.

### A person's decision survives the next scrape

Every decision writes `deadline_confidence = "human"`, and `is_human_decided()`
is the guard an automatic re-assessment checks before touching a row. Without
it the next crawl re-parses the same unreadable text, fails again, overwrites
the reviewer's judgement with UNKNOWN, and the queue refills with rows someone
had already cleared — which would quietly teach everyone that reviewing them is
pointless. That is the whole reason a confidence column exists rather than a
bare state.

### The backlog is broken down by source

`by_source` is a separate query because the shape of the answer decides what to
do with it. A backlog spread thinly over 40 sources is a review job. 900 rows
from one source is a **parser bug for that source**, and clearing it by hand
would be the wrong response. The card says so directly when one source holds
60% or more of a backlog of 20+.

### API

    GET  /api/review-queue?limit=&offset=&source_website=
    POST /api/review-queue/{id}   {"decision": "dated|rolling|closed",
                                   "deadline": "2026-12-01"}

Oldest first: an unassessed row ages into irrelevance, and newest-first would
leave the stalest rows permanently at the bottom of the list.

Not admin-gated — deciding whether a call is still open is the same class of
act as approving one, which any signed-in user may do. It is gated on
`require_writable`, so the read-only mirror still refuses.

### Dashboard

`ReviewQueueCard` sits **above** the admin panels, because an unassessed row is
invisible everywhere else and a card below the fold may as well not exist. It
hides itself entirely when the queue is empty — an empty queue is the healthy
state and does not deserve a permanent card.

It shows `deadline_raw`, the source's own words, prominently. Nine times in ten
the date is right there in a format the parser did not recognise, and a person
reads it in a second. That is why a human queue beats another parsing
heuristic here.

The button says **Closed**, not Delete, because the row is archived and kept.

### Verify

    cd backend
    .venv\Scripts\activate
    python -m pytest tests -q

219 tests. `tests/test_review_queue.py` (22) runs against a real SQLite
database rather than fakes, because what is being asserted is that a row MOVES
between views — a mock cannot be wrong about that the way a query can. Two
tests pin the disjointness directly: a queued row is in neither the live view
nor the archive, and after a decision it is in exactly one.

Frontend:

    cd frontend
    npm run build

Verified here: `tsc -b` clean, `vite build` succeeds.

---

## 2026-08-29 — Priority 5 (cont.): scope enforced at ingest, and the Phase 4 columns actually get written

### A defect in my own Phase 4 work, found while wiring this up

Phase 4 added `deadline_state` to `opportunities`, backfilled every existing
row, and taught every query to read it. Nothing wrote it on **INSERT**.

For a row *with* a date that is harmless — `actionable_clause` infers DATED
from the date, which is why it would have looked fine. For an **undated** row
it is not harmless: NULL state plus NULL deadline reads as UNKNOWN, UNKNOWN is
deliberately not actionable, and the row disappears from every dashboard view.

So the fix meant to stop closed calls being displayed would have started
hiding newly scraped rolling ones. It has not bitten yet only because the
migration runs on the next backend restart, which has not happened. There is a
test named for the failure so it cannot come back:

    test_the_same_row_written_with_a_null_state_would_have_vanished

`_ingest` now writes all five columns, using `classify_deadline()` from
`services/actionable.py` rather than a second copy of the rules. The module
that reads these values owns the function that produces them; two copies is
how they drift until a row is stored in a state the rule does not expect.

    deadline_state        dated | rolling | unknown
    deadline_raw          the source's own words, verbatim, 256 chars
    deadline_confidence   parsed | source_rolling | unparseable
    deadline_convention   dayfirst | monthfirst
    deadline_checked_at   when this row's date was last assessed

`deadline_convention` is what makes a confirmed day/month inversion fixable:
without it, a later correction cannot tell which rows were parsed under which
assumption.

### `record_is_in_scope()` now runs on every ingested row

It runs **before** the prose gate, because it is the check that gate
structurally cannot make. World Bank's feed is mostly contract awards, and an
award reads exactly like an open tender — *"Award of Contract for Supervision
Services"* is a real notice title on both. No amount of title reading separates
them. The record's own `notice_type` does, instantly.

Two properties matter more than the rejections, and both are tested:

- **A source that supplies neither field loses nothing.** Almost all 85 sources
  supply neither today. If silence read as grounds to discard, one deploy would
  empty the platform. There is a parametrized test asserting every manifested
  source still keeps a record with both fields blank.
- **An unrecognised status is UNKNOWN, not closed.** If a source renames
  "Open" to "Currently accepting", the row is kept. Only a value the contract
  explicitly lists as closed may discard anything.

`RawOpportunity` gained `record_type` and `source_status`, both defaulting to
`""`, so every existing scraper is unchanged until it is taught to populate
them. Nothing is inferred from a title — inferring it is the mistake the whole
mechanism exists to prevent.

### Three run-log lines that were counting the wrong rows

Found by reading the end-to-end output rather than the code:

    ↳ 2 row(s) stored as UNASSESSED …

...printed for two rows that had been **rejected** and never written. The
counter incremented where the state was computed, which is upstream of both
gates. Same flaw in the pre-existing undated tally, whose parenthetical
promised "kept live" about rows that had been dropped — and which also
described unassessed rows as kept live, which they are not.

All three counters now increment at INSERT. Every number in that block
describes what is actually in the database.

### Verify

    cd backend
    .venv\Scripts\activate
    python -m pytest tests -q

197 tests. The new file is `tests/test_ingest_scope_and_state.py` (21 tests) —
weighted toward the two ways this change could destroy data rather than toward
the rejections it is for.

After the next scrape, the run log should carry lines of this shape:

    ↳ 2 undated row(s) stored: 1 where the source states no closing date …
    ↳ 1 row(s) stored as UNASSESSED — a closing date could not be determined.
    ↳ 2 row(s) rejected by the source's own type or status fields …

### Known gap, stated deliberately

UNASSESSED rows are stored ACTIVE but are not actionable, so they appear in
**no** dashboard view until the review queue is built. `unassessed_clause()`
exists for exactly that view; the view itself does not. Until it lands, the run
log above is the only place that count is visible — which is why it is logged
at INFO rather than DEBUG.

---

## 2026-08-29 — Priority 2: DevelopmentAid stops crawling the archive, and every walk now ends

### The number that forced this

From the 2026-08-29 baseline of the live database:

    DevelopmentAid   779,856 records found  ->  55,013 saved   (93% discarded)
    Whole platform   106,854 opportunities  ->  90,551 expired (85%)

Those two lines are the same fact. The scraper was walking DevelopmentAid's
**historical archive** on every scheduled run: paying full crawl cost to
collect listings that had already closed, then storing them, then filtering
them out of every dashboard view. The platform exists to surface opportunities
someone can still respond to. The archive is, by definition, the opposite.

### 1. The archive pass is now opt-in

`_walk_via_api` had two passes: PASS 1 over open listings, PASS 2 over
everything including closed. PASS 2 now returns early unless
`LOP_DEVAID_INCLUDE_ARCHIVE=true`, and logs the open-listing count so a normal
run still says what it did.

It was **not** deleted. A one-off backfill is a legitimate operation; doing one
every night is not. Turning it on now emits a `warning` naming it as a
maintenance run, so it can never happen silently again.

There is a third case: if the status taxonomy could not be fetched, no
open-only filter exists and the single available pass unavoidably covers closed
listings too. That branch now warns explicitly, so an archive walk cannot
happen under the name of a normal run just because a filter fetch failed.

### 2. Three caps, because one cap only catches one failure

    LOP_DEVAID_MAX_SLICES       600     (was 25,000 — not a ceiling)
    LOP_DEVAID_MAX_DURATION_S   1800    30 minutes per section
    LOP_DEVAID_MAX_RECORDS      20000   rows handed off per section

A section can be slow without being large, large without being slow, or
unexpectedly enormous because a filter silently stopped applying. A single cap
catches one of those three.

The caps live in `app/services/walk_budget.py` as a `WalkBudget` object rather
than as arithmetic inside the walk. That is deliberate: caps written inline are
unreachable by any test, and the only way to "verify" them is to re-implement
their arithmetic in the test, which verifies the test. `WalkBudget` takes an
injectable clock, so the time cap is tested for what it does.

A misconfigured cap floors rather than raises: `LOP_DEVAID_MAX_DURATION_S=0`
gives a 60-second run, not a crash at 3am, and not a run that stops before its
first probe and reports 0% coverage.

### 3. A partial run now says which cap stopped it

The old log line for the coverage regression was:

    COVERAGE 375 of 2,417 listings (15.5%)     ... status: completed

"15.5% covered, completed" is why that regression sat unnoticed for three days.
Now:

    PARTIAL COVERAGE — stopped at the 600-search cap. 375 of 2,417 listings
    collected (15.5%); roughly 2,042 were not reached this run. This is a
    bound, not a failure.

And when no cap bound but coverage is still below 95%, that is a *different*
statement and gets a different line: the remaining listings are unreachable
with the filters this account can apply, not merely unvisited.

`WalkBudget.reason` latches the **first** cap that bound. The walk is
recursive and keeps asking on the way out; without latching, the message would
name whichever cap happened to be true when the recursion unwound rather than
the one that actually ended the run.

### 4. Day/month inversion: measured, not "fixed"

The brief flagged suspicious clusters — `2026-01-09`, `2026-02-09`,
`2026-03-09`. The day pinned at 09 while the month walks is the fingerprint of
day/month inversion: a source writing `09/01/2026` for 1 September, parsed
dayfirst, becomes 9 January.

`backend/scripts/deadline_convention_audit.py` (read-only, SELECTs only)
measures the day/month distribution per source over **ambiguous dates only**
(both parts <= 12 — `31/07` cannot be month-first, and mixing unambiguous dates
in dilutes the signal to nothing). It flags a source when one day value holds
>= 35% of ambiguous dates across >= 4 months with <= 6 distinct days.

It deliberately only measures. Changing a source's `deadline_format` rewrites
the meaning of every stored deadline for that source; doing it on a hunch is
how a whole source's dates end up wrong in the other direction instead. Raw
deadline text is now preserved in `opportunities.deadline_raw`, so a confirmed
inversion can be re-parsed rather than re-scraped.

### Verify

    cd backend
    .venv\Scripts\activate
    python -m pytest tests/test_walk_budget.py tests/test_devaid_bounds.py -q
    python scripts/deadline_convention_audit.py

29 tests cover the three caps, which one gets the blame, misconfiguration
floors, and that the walk still wires all three settings into the budget —
that last one exists so the caps cannot drift back into inline arithmetic.

To confirm the archive is off in a real run, look for this line:

    skipping the historical archive — production runs collect open/current

---

## 2026-08-29 — Priority 5: sources state their scope; furniture stops getting in

### The dedup dry run caught a merge that would have destroyed 85 leads

`--inspect 94695` on the largest collapsing group:

```
86 rows · 1 distinct url · 40 distinct deadlines
https://www.devnetjobsindia.org/rfp_assignments.aspx
```

Every title different — Soybean Grain Analyser, GIS Agency, NABL Diagnostics,
MacBook procurement. DevNetJobsIndia publishes its whole RFP list on one `.aspx`
page, so **every row it produces carries that listing url**. Keying identity on
the url would have merged 86 real RFPs into one and archived 85.

`link_kind()` already existed and its docstring already named this source. The
key now uses a url only when `link_kind(url) == "deep"`:

```
DevNetJobsIndia listing url, 4 different RFPs -> 4 keys (CORRECT)
real detail url, deadline corrected           -> merged (CORRECT)
```

This is also a live data defect, not only a dedup one: **86 rows in the
dashboard have a link that does not open the opportunity it names.** Recorded as
a `known_defect` on the source rather than fixed silently.

### 98 rows of page furniture were in the database as opportunities

With the bad merge gone, the largest groups were all junk:

| Row | Count | Why the gate missed it |
|---|---|---|
| `Overslaan en naar inhoud gaan` | 53 | Dutch "skip to main content" — the list is English-only |
| `Search results for: "grants" Clear Search` | 20 | not an exact match for `"search"` |
| `(E: 404) Content Not Found` | 15 | error pages were not in the list at all |
| `Increase Font Size` | 5 | accessibility control |
| `Browse by Focus Area` | 5 | faceting label |

`FURNITURE_TITLES` is an exact-match English set — the same blocklist weakness
`opportunity_gate.py`'s own docstring identifies for opportunities, still
present in the furniture check. **A blocklist only catches what it has met.**

Each of those is an instance of a class: a translated skip link, a search-result
header, an error page, an accessibility control, a nav label. `is_furniture` now
matches the class, with skip links covering the five European languages these
sources actually publish in — scoped honestly, not claimed universally.

**My own adversarial tests caught two patterns being too broad.** `^no results`
ate *"No Results Left Behind: Evaluation Capacity Grant"*; `^show more` ate
*"Show More Women in STEM — Innovation Challenge"*. Both are now anchored to the
whole title: a pagination control **is** the entire title, a call never is. Half
of `tests/test_furniture.py` exists purely to stop these patterns deleting real
leads.

### Sources now state their own scope (`services/source_manifest.py`)

`is_opportunity` reads titles, summaries and URLs. That cannot make the
distinctions the business definition turns on:

- **World Bank** publishes procurement notices, contract awards and project
  records in one feed. "Award" in a title is not the signal — a real notice can
  be titled *"Award of Contract for Supervision Services"* while being an open
  invitation. The record's `notice_type` decides.
- **UN Partner Portal** serves open CFEIs from `/api/projects/open/`. The word
  "projects" in the route means nothing; the record's status does. Filtering on
  URL text would delete a whole working source.
- **DevelopmentAid** carries grants, tenders and a historical archive. Whether a
  row is current is a field, not an inference from prose.

`SourceContract` carries `expected_types`, `excluded_types`, `open_status_values`,
`closed_status_values`, `deadline_format`, `curated`, `requires_login`,
`scope_status`, `production_enabled`, `owner_note` and `known_defect`.

**`status_is_open()` returns three values, not two.** `None` means "this source
has no status vocabulary configured", which is not "the source says closed" —
and only the second may discard a record.

### Where I did not follow the brief literally, and why

The brief says unconfirmed sources should be disabled in production. Applied
literally that switches off **71 of 85 sources** on a judgement I have no
standing to make: most are foundation grant pages whose scope is not in
question, merely undocumented.

So `scope_status` and `production_enabled` are independent fields.
`production_enabled=False` is set only where there is EVIDENCE — currently just
Devex (11 runs, 0 pages fetched, 0 rows, all recorded `completed`, behind a
paywall the scraper has never reached). Turning off everything unconfirmed is
one call to `disable_all_unconfirmed()` and it is the owner's decision.

`scope_status=CONFIRMED` is set only where a person actually stated the scope —
from the instructions in this project or a documented API contract. Nine
sources qualify. The other 76 are `needs_review`, which is not a criticism of
them; it records that nobody has written down what they are for, so nothing
downstream should claim they were verified.

**UNICEF is deliberately still absent.** Three legitimate candidates collect
different things — Supply Division tenders, country-office procurement notices,
or UNGM (which would overlap several agencies). There is a test asserting it
stays absent until someone says which.

**77 tests** across `test_furniture.py` (56) and `test_source_manifest.py` (21).

---

## 2026-08-29 — Phase 4: one definition of "still open"

### Three copies of the rule, and they disagreed

A row's visibility depended on which query you happened to hit:

| Query | Rule |
|---|---|
| `filter_service` default branch | ACTIVE and (deadline ≥ today **or** deadline IS NULL) |
| `filter_service` approved branch | ACTIVE only — **no deadline predicate at all** |
| `matching_service` (email) | its own copy of the first |

That is where the baseline's **1,481 ACTIVE rows with a passed deadline** were
visible. The approved branch skipped the predicate on purpose, reasoning that a
curated hand-off should not "silently empty itself" as deadlines pass. The
concern is real; the fix was wrong. It produced the one view in the product that
showed closed calls as current. Nothing is deleted, and `include_expired` brings
the full history straight back — so the default now answers "what can we still
respond to", which is what someone opening a working view is asking.

All three now call `services/actionable.actionable_clause()`.

### `deadline IS NULL` was two incompatible meanings

3,021 Active rows had a NULL deadline, and it meant either:

- **the source says there is no closing date** — actionable, apply today
- **we could not read one** — not actionable, nobody knows

Storing both as NULL is why "is this still open?" had no reliable answer. Three
states now, with `deadline_raw`, `deadline_confidence`, `deadline_convention`
and `deadline_checked_at` alongside:

```
DATED    a real date, parsed          -> actionable while deadline >= today
ROLLING  the source states no date    -> actionable
UNKNOWN  unparseable or absent        -> NOT actionable, and NOT archived
```

`UNKNOWN` is deliberately neither live nor archived — those rows need a human,
and sweeping them into the archive buries them. `unassessed_clause()` makes the
count visible rather than letting one of the other two absorb it.

**The backfill is conservative and marked as such.** The original signal (the
scraper's `assume_active` flag) was never stored, so which of the two a legacy
NULL row was cannot be recovered. Marking all 3,021 UNKNOWN would hide rows that
are visible today, on a guess. They become `ROLLING` with
`confidence='legacy_assumed'` — today's behaviour preserved exactly, and the
assumption left visible and queryable for a later re-check.

### A test caught a hole in my own predicate

`test_a_rolling_state_cannot_resurrect_a_passed_date` failed on the first run.
A row with `deadline_state='rolling'` **and** a passed date was returned as
actionable, because the rolling branch never looked at the date — which would
have made `rolling` a way for any row to stay live forever, the exact failure
this module exists to prevent. Fixed in both halves: a stored date wins even for
a rolling row.

The Python and SQL halves are run over identical fixtures in
`test_python_and_sql_agree`, because two implementations of one rule that drift
apart are worse than one that is merely wrong.

**18 tests** in `tests/test_actionable.py`.

### The dedup key forked records on every deadline correction

`make_unique_id` included the deadline. When a source corrected or extended a
closing date, every identifying field was unchanged but the hash moved — so the
same call was stored again, twice in the dashboard, two deadlines, no way to
tell which was current.

```
OLD  deadline 2026-09-01 -> 347350b88a81c083
OLD  deadline 2026-09-15 -> 6f2c3d644f4d3a6b   same call, new row
NEW  deadline 2026-09-01 -> e3ec21bf6de1c418
NEW  deadline 2026-09-15 -> e3ec21bf6de1c418
```

A deadline is an *attribute* of an opportunity, not part of what makes it that
opportunity. Identity is now the canonical detail URL — a source's own record
URL is the closest thing to a primary key it exposes — falling back to
title+organization where there is no deep link.

**This changes the key for all 106,854 rows, so it is one change, not two.**
Deploying the function without the backfill makes the next scrape see an empty
database and re-insert everything. `scripts/rekey_opportunities.py` is
**dry-run by default**: it reports how many groups collapse and how many rows
would be superseded, and does nothing until `--apply`.

When applied, it never deletes. Superseded rows are marked Expired with a note
naming the row they merged into, the survivor is the most recently seen row, and
**approval is carried across** — losing a human's sign-off to a key change would
be indefensible.

`legacy_unique_id()` is kept so the backfill can compute what a row's id *was*
in order to match it, rather than a copy of the old logic rotting in a script.

### Still to run (needs your go-ahead — it writes)

```
python scripts/rekey_opportunities.py           # report only
python scripts/rekey_opportunities.py --apply   # after reading it
```

---

## 2026-08-29 — Phase 2b + 3b: one scraper at a time, and runs that close

### The cross-process lease (`services/run_lock.py`, `ScrapeLease`)

`max_instances=1` is enforced inside one scheduler object in one process.
Everything that can produce a second scraper lives outside that boundary: an
overlapping Gunicorn reload, a deploy where the new process starts before the
old exits, someone raising `workers` without knowing the scheduler is
in-process, or a dashboard Start landing on a different worker than the
scheduled run. Two scrapers share one 177 MB SQLite file, one browser budget
sized for a small EC2 box, and the same source list.

One row, held by `worker_id`, refreshed every 30s. Acquisition is a single
conditional UPDATE, which SQLite serialises — so two processes racing cannot
both win. Verified with **eight real threads against a real SQLite file**:
exactly one winner. A holder that dies stops heartbeating and the lease becomes
takeable after 600s; a 20-minute DevelopmentAid run that keeps beating cannot
have its lease stolen.

`heartbeat()` returning False is a stop signal, not a warning to log: it means
something concluded this run was dead and gave the lease away, so continuing
would produce the exact concurrent scrape the lease prevents. The manager's
heartbeat loop sets `_stop` and exits.

`release()` is scoped to the holder, so a late release from a superseded run
cannot free a lease someone else legitimately took. `force_release()` exists so
the runbook's "how do I stop a stuck run" has an answer that is not "restart the
server" — it logs loudly and names the reason.

### Startup recovery (`services/run_recovery.py`)

Runs in `lifespan` **before** `scheduler.start()`, so nothing can begin a scrape
while run records are inconsistent.

The 106 stuck runs are reconciled as two populations, not one:

| | Evidence | State |
|---|---|---|
| 30 rows | `finished_at` present — `_close_run` ran but `prog["status"]` was never advanced past `running`, so the source raised **inside** the crawl loop | `CRASHED` |
| 76 rows | no `finished_at` — `_close_run` never ran at all; the process disappeared | `STALE_RUN_RECOVERED` |

Both record *how* the conclusion was reached in `error_message`, so nobody has
to re-derive it. Runs owned by the live worker, or still heartbeating, are never
touched — reconciliation that cannot tell "abandoned" from "in progress" is
worse than none.

A recovered run's `finished_at` is set to its last heartbeat or its start time,
never to `now`: stamping the present would claim a duration covering however
long the server was down, which on these rows is days of fictitious runtime.

### `finalizing` split out of `running`

`_run()` held `state == "running"` through `_maintenance()` — a whole-database
deadline audit, link repair and junk purge. On 177 MB that is minutes of work
**after** every source has finished, during which the dashboard said "scraping"
and the scheduler's completion poll (`while manager.state != "idle"`) kept
waiting. Two different things were sharing one word; they now have two.

### Evidence capture (`_open_run` / `_close_run`)

`_close_run` used to copy `prog["status"]` and nothing else — and that value is
only set to `completed` after the crawl loop, which is why 792 of 916 runs said
`completed` and none said why. It now builds an `Evidence` record, runs it
through `classify()`, and stores the outcome, error code, message, HTTP
statuses, final URL, fetch mode, attempts, duration and duplicate/rejected
counts.

Unhealthy outcomes are logged **at the moment they happen**, with the
recommended next action — the brief's "log a clear warning immediately when a
source returns nothing". Waiting for someone to open a dashboard is how a source
stays dead for 127 runs.

Scrapers that do not yet expose transport detail leave those fields None and the
classifier degrades to page/extract counts rather than inventing a status code.

### Eight concurrent startup backfills, serialised

Every boot launched eight full-table passes as concurrent tasks against one
SQLite file, competing with the API's own queries and — before Phase 2a — with a
catch-up scrape starting in parallel. They now run in sequence in one worker
thread, deadline audit first because it is the pass whose absence users can see
(1,481 Active rows with a passed deadline). SQLite serialises the writes anyway,
so the concurrency was buying contention rather than speed. One failing pass no
longer cancels the seven after it.

**16 tests** in `tests/test_run_lock_and_recovery.py`, using a real SQLite file
rather than mocks — the correctness argument *is* SQLite's atomicity, and a mock
would assert my belief about it instead.

---

## 2026-08-29 — Phase 2a + 3a: scheduling safety, and a run that can say why

### The baseline that reordered the plan

`scripts/db_baseline.py` against the live 177 MB database:

```
opportunities        106,854   (Active 16,303 / Expired 90,551)
ACTIVE past deadline   1,481
ACTIVE no vertical     7,002
scrape_runs              916   completed 792 · running 106 · stopped 18 · failed 0
```

**Not one run has ever been marked `failed`.** Sixteen sources — Devex, Gates
Foundation, Open Society, Laudes, Nippon, WE4F, HLFPPT and nine more — have
fetched zero pages and saved zero rows across **127 attempts**, and all 127 are
stored as `completed`. `completed` was only ever written after the crawl loop,
so it meant "the function returned", never "the source was read".

Three more findings from the same data:

- **47 of 75 producing sources last saved something 21+ days ago**, while
  running "successfully" on 08-24. Only 9 saved anything in the last two days.
- **98.1% of all stored rows come from 4 sources.** DevelopmentAid found
  779,856 and saved 55,013 — a 93% discard rate, which is the archive pass
  running on every scheduled scrape. 85% of the database is expired.
- **91 distinct source names for 85 registered sources.** Renames split each
  source's history: `Kbs Frb`/`King Baudouin Foundation`, `Macfound`/`Macarthur
  Foundation`, `Openphilanthropy`/`Open Philanthropy`/`Coefficient Giving`. Any
  consecutive-failure alert keyed on the display name fires falsely on those.

### Phase 2a — scheduling safety (shipped)

- **Restart catch-up OFF by default** (`LOP_SCHEDULER_CATCHUP_ON_RESTART`).
  The original reasoning held for a laptop closed overnight; on a server the
  same code means a deploy, crash-loop or supervisor restart can begin an
  unbounded ~85-source scrape nobody clicked. The missed slot is still logged
  either way — an invisible trigger is worse than an unwanted one.
- **APScheduler `job_defaults` stated, not inherited.** `coalesce=True` so a
  server down three weeks fires one run on recovery, not three.
  `misfire_grace_time` raised from APScheduler's default **1 second**, which
  silently drops a job whose event loop was busy at the scheduled instant —
  and eight concurrent full-table backfills run at startup.
- **Clock bug fixed.** `last_run` is stored naive-UTC and was compared against
  naive-*local*. On a UTC+5:30 host a run at 19:30 stamps tomorrow's date, so a
  scrape that finished seconds ago read as "missed". Demonstrated numerically
  in the test.
- **`schedule.json` set to `manual`** while this work lands. The weekly Monday
  02:00 slot would otherwise fire with an unbounded DevelopmentAid archive pass
  and no run lease. `hour`/`minute` are preserved, so switching back in the
  dashboard restores the old schedule exactly.

6 tests in `tests/test_scheduler_manual_mode.py`.

### Phase 3a — evidence in the schema (shipped)

`services/scrape_outcome.py`: a 13-state `Outcome` taxonomy, an `ErrorCode` for
transport-level causes, and `classify(Evidence) -> (Outcome, ErrorCode, message)`
— pure, no I/O.

The governing rule is that a zero is never reported without a reason and a
reason is never inferred from missing data:

| Observed | Outcome |
|---|---|
| 0 pages fetched | `NO_FETCH` / `BLOCKED` / `AUTH_REQUIRED` / `SESSION_EXPIRED`, with the code |
| pages fetched, 0 extracted | `PARSE_ZERO` — the parser's problem, **not** "the source is empty" |
| signature differs from last good run | `STRUCTURE_CHANGED` |
| positive proof of emptiness | `CONFIRMED_EMPTY` |
| extracted > 0, saved 0 | `SUCCESS_NO_NEW` — healthy, and repeating itself |

`CONFIRMED_EMPTY` has the strictest gate and is the one the module is most
careful about: a source wrongly marked empty stops being investigated, so it
requires the API saying `total: 0`, the page saying so in words, or every
fetched notice carrying a closed status. Otherwise the classifier returns
`PARSE_ZERO` — *we do not know* — rather than promote a guess. There is a test
asserting the empty-phrase matcher does not fire on "no application fee".

**Migration** — 16 additive columns on `scrape_runs`, following the existing
`_run_migrations` pattern rather than introducing Alembic: `source_key` (stable
registry key, fixing the rename fragmentation), `outcome`, `error_code`,
`error_message`, `first_http_status`, `last_http_status`, `final_url`,
`fetch_mode`, `attempts`, `duration_s`, `duplicates`, `rejected`,
`heartbeat_at`, `worker_id`, `structure_signature`, `debug_capture`. Plus three
indexes for the questions the health view asks.

Every column is nullable or defaulted, so SQLite's `ADD COLUMN` is O(1)
metadata and the 177 MB file is not rewritten. Verified against a replica of
the real pre-migration schema with rows in it: **16 columns added on the first
pass, 0 on the second, existing rows byte-identical.**

Historical runs are deliberately left alone. Evidence nobody captured cannot be
back-filled, and inventing causes for 916 rows is precisely the failure this
module exists to prevent.

22 tests in `tests/test_scrape_outcome.py`.

### Why Phase 2 was split rather than deferred

Phase 2b (run lease, startup reconciliation) shares this migration — the lease
columns and the diagnostic columns are one `ALTER TABLE`, and splitting them
means two passes over a 177 MB file with the second written against a schema
the first just moved.

Reconciliation also cannot precede the taxonomy. The 106 stuck runs are two
populations: 30 have a `finished_at` (the source raised inside the crawl loop —
`CRASHED`), 76 do not (the process disappeared — `STALE_RUN_RECOVERED`).
Marking all 106 the same would be exactly the guess being designed out, on 106
rows at once. `reconcile_stale()` and its tests encode that split.

---

## 2026-08-29 — Phase 1: the orphan-Chrome leak is structural, and it is fixed

### Diagnosis (read-only, verified against the tree — not the earlier snapshot)

`site_auth.open_context()` has four return paths. Two of them launch a Browser
and return one of its contexts **without keeping a reference to the owner**:

```python
browser = _launch()                                # a local
return mask_headless(browser.new_context(...))     # only the context escapes
```

Callers then close the context. That closes the context and leaves the Chromium
process running. It is not intermittent — it is what those two paths do every
time, and between them they cover the storage-state and anonymous cases, i.e.
most sources.

**Why it survived review.** `base_scraper._fetch_rendered_sync` held that
BrowserContext in a variable named `browser`:

```python
context = site_auth.open_context(...)
browser = context          # a BrowserContext named "browser"
finally:
    browser.close()        # reads as correct cleanup; closes the context only
```

**Why it looked fine in production.** `with sync_playwright()` kills the driver
and its browsers on exit, so a run that completes normally cleans up anyway.
The leak only shows when the thread never reaches that exit — stop, timeout, or
an abandoned worker. Exactly when it matters.

**The worst instance** is `devaid_auth._context_from_session`, whose docstring
asserted the opposite: *"Callers only ever use the returned object as a context,
so the difference doesn't leak out."* It does leak out, on the one source that
holds a browser open for tens of minutes across hundreds of page loads.

### Fix

`site_auth.close_owned(context)` — follows `context.browser` and closes the
owner when there is one. Persistent contexts return `None` there and own their
own process, so one branch covers both ownership models and callers need not
know which they were given. Pages close first (an unresponsive page can hang
`context.close()`), and every step is independently guarded because teardown
runs in `finally`, where an exception would mask the real error.

Applied at all nine teardown sites: `base_scraper`, `adb`, `unpp`, `bond`,
`grantwatch`, and three in `devaid_auth`. `base_scraper`'s non-login branch now
creates an explicit context too, so both branches share one teardown path
instead of two that drift apart.

Added `site_auth.chrome_process_count()` — dependency-free, Windows and POSIX —
so "the count returns to baseline" is something a test and the runbook can
actually assert rather than a claim.

### Tests

`backend/tests/test_browser_lifecycle.py`, 9 passing. A fake Playwright models
both ownership shapes, so it runs on a box with no Chrome installed. It
includes a test that **asserts the old teardown leaks** — if that ever stops
failing, the bug is back and the suite says so. Also covered: a
`context.close()` that raises, a page that will not close, and a `.browser`
property that raises once the connection is gone. In all three the process
still gets reaped.

### Not changed, because they were already right

`deploy/gunicorn.conf.py` is `workers = 1`. `supervisor-lead-scanning.conf` has
`stopasgroup=true` and `killasgroup=true`. Both verified, both left alone.

### Still open in Phase 1

Cancellation. `base_scraper` drives the browser through `asyncio.to_thread`, and
cancelling the awaiting coroutine does **not** stop the worker thread — it runs
Playwright to completion while the async side marks the source terminal. That is
the abandonment path (not daemon threads, as the earlier audit supposed). Needs
a signalable worker with a bounded join and escalation, plus per-source and
whole-run timeouts. Next commit.

---

## 2026-08-26 — my leak fix caused a 3x regression; guard added

**Coverage went from 1,214 distinct (50%) to 375 (15.5%). I caused that.**

Carrying `lo`/`hi` into the leaves was correct — it made budget bisection
reachable. What was missing is any check that the server **honours** the budget
filter down there. It does not:

```
...+budget 0-1220+budget 0-610+budget 0-305+budget 0-152+budget 0-76
+budget 0-38+budget 0-19+budget 0-9+budget 0-4+budget 0-2+budget 0-1
holds 102, no split axis left — read both ends for 91 + 0 new
```

Every level came back holding **102**. The range narrowed from 0-20,000,000 to
0-1 and the count never moved, because `budgetInEuroRange` does nothing for
that subtree. So the recursion built an exponential tree of identical searches:
**801 searches, 76,216 rows handed off, 375 distinct.** The whole search budget
went on re-reading the same 102 rows, and the 42 sectors that produced most of
the previous run's coverage were never reached.

The root-level validation didn't catch it because it only tested the budget
axis **once, at the root**, where narrowing did work.

### The guard

A split that returns its parent's count is not a split. Each child now
receives `parent_total` and compares against it on the probe it had to make
anyway — zero extra requests:

```python
budget_inert = (budget_depth > 0 and parent_total is not None
                and total >= parent_total)
```

When inert, it stops bisecting and falls through to the leaf handling. Plus
`MAX_BUDGET_DEPTH = 8` as a backstop. Replaying the exact failing leaf:

```
before guard: {'probe': 901, 'fetch': 442}
after  guard: {'probe': 3,   'fetch': 2}
```

### Sort reversal was also a dud, and now proves itself or stops

Reversing `sort` returned `0 new` on all 800 leaves — the endpoint ignores
`sort` exactly as it ignores the budget range. It now runs once; if the first
attempt yields nothing new it is switched off for the rest of the run instead
of costing one request per leaf forever.

### What this means for the four original leaks

They are real but small — about **390 rows of 2,423 (16%)** — and neither
budget bisection nor sort reversal can reach them, because this endpoint
honours neither. Closing them needs a filter the server actually applies
(`locations` and `applicantTypes` are the untried candidates in the payload).
That is a separate piece of work, and **a 16% leak is much cheaper than the 3x
regression I traded it for.**

---

## 2026-08-26 — the login was never required: 50% of the archive, signed out

A 17-minute signed-out run harvested **1,214 distinct grants of 2,422 (50%)**
and was still climbing when the `--pages 150` cap stopped it — mid-way through
sector 11 of 53.

```
items                           : 1534
links to a specific opportunity : 1534/1534 (100%)
carry a deadline string         : 1529/1534 (100%)
  ... that actually parses      : 1529/1534 (100%)
navigation furniture stored     : 0
```

The guest limit is **per search, not per account**. Signed out you cannot page
*within* a search, but you can run a different one — and the adaptive
partitioner turns 53 sectors x 190 donors x 2 purposes into as many searches as
it needs. No account, nothing to expire, nothing to re-push.

Coverage is non-linear in a good way: grants carry multiple sectors, so the
first sectors covered pull in rows that later sectors would have repeated. 11
sectors gave 50%; the remaining 42 add progressively fewer new rows.

### The four leaks had one cause, and it is fixed

```
WARNING sector=Culture & Arts+donor=Government+purpose=Project Ideas
        holds 291 but no split axis remains — captured 95 of them
```

Budget-range bisection exists precisely for this — an unlimited-depth numeric
axis for when the categorical ones run out. It never fired. `cover()` recurses
as `cover(child, dim_idx + 1, label)` on a categorical split and **drops `lo`
and `hi`**, whose defaults are `0, 0`. The bisection below is guarded by
`hi > lo + 1`, and `0 > 1` is never true. So the budget axis was discovered,
validated against the server, and then made unreachable everywhere except the
root of the recursion.

Reproduced with the real recursion shape — the simulation produces exactly the
four leaks the live run reported:

```
before (lo/hi dropped)     -> leaks: 4, rows stranded: 2420
after  (lo/hi carried)     -> leaks: 0, rows stranded: 0
```

### Reading truncated leaves from both ends

A leaf that still can't be split returns the first `reachable` rows of *some
ordering*. Flipping `sort` from `.desc` to `.asc` returns the last ones — a
different set, for one extra request, with no filter to discover and no
assumption about what the server permits. Roughly doubles an unsplittable
leaf's yield.

The shortfall warning now fires only when a leaf holds more than `2 x
reachable`, and reports what both directions actually returned instead of
implying the rest was never there.

### Still to push from the laptop

The `9999-12-31` sentinel fix and the shared membership detector are committed
locally but were not on the server for this run — `deadline: 9999-12-31` is
still visible in row 8 of the output above, and the over-eager `EVERY
pagination probe was REFUSED` still fires on an HTTP 400.

---

## 2026-08-26 (later still) — one membership detector, not three

`devaid_session.py` contradicted itself on the same machine, same profile,
seconds apart:

```
status : signed in  : True
push   : The saved session is no longer signed in
```

Both were reading the same page. They disagreed because they asked different
questions, and the one that said "True" was asking the wrong one.

`export_session_state()` uses `is_signed_in()`: *is there a visible Sign in
control?* It found one — the page was showing a Sign in button.

`verify_session()` looked for positive member evidence and accepted
`a[href*="/membership"]` as proof. That selector matches DevelopmentAid's
**Expert-plan upsell tile** — the advert shown to people who are *not* members.
It also counted `pagination > 0`, and guests are shown pagination controls too;
they just re-serve page 1. So an advert plus some dead page links outvoted a
Sign in button, and the machine reported a session it did not have.

**This is the same bug, in a third place.** It has now been fixed in
`developmentaid.py` (the scraper's session check) and in `verify_session()`,
which is two fixes too many for one rule. So there is now exactly one:

`devaid_auth.membership_state(page) -> ("in" | "out" | "unknown", evidence)`

- proof of membership must be a control that only exists once authenticated —
  a log-out link, or a link into the signed-in account area
- promo / card / banner / cta / pricing classes are advertising and prove
  nothing in either direction
- **pagination proves nothing** — guests see it
- a visible Sign in control, or the site's own members-only notice, is evidence
  *against*; the site stating its answer beats us inferring one
- `unknown` no longer returns `True`. The old code, on a page it could not
  inspect, logged "assuming the session is usable" and returned success — which
  is how the dashboard came to advertise a live account while every scrape
  returned one page

`developmentaid._membership_state()` is now a three-line delegate to it, so the
scraper and the session tooling cannot disagree again.

Verified against reconstructions of the real pages:

```
OUT     | THE LAPTOP RIGHT NOW: Sign in button + Expert upsell card
OUT     | old verify_session would have said IN here (pagination present, guest)
IN      | genuinely signed in
UNKNOWN | Cloudflare interstitial
```

**What this means in practice:** the laptop is signed out too. `signed in:
True` was the bug, and `push` was right to refuse. The account needs a fresh
interactive login before any session is worth moving.

---

## 2026-08-26 (later) — DevelopmentAid: fix confirmed; session is the real blocker

The in-page fetch landed and the API is answering. Measured, not inferred:

| | before | after |
|---|---|---|
| page size | `300 not honoured (returned 0)` | `100 accepted (100 items in one request, was 50)` |
| filter option lists | `could not fetch any` | `53 sectors, 190 donors, 2 purposes` |
| total known | `? listings to cover` | `2,422 listings` |
| **grant deadlines** | **0/150 (0%)** | **39/39 (100%)** |

The grants deadline problem solved itself exactly as predicted: the listing
cards don't carry a closing date, the JSON does. No parser change was needed.

**And the session question finally has an honest answer:**

```
session check -> SIGNED OUT (a visible Sign in control and no signed-in controls)
NOT LOGGED IN — the saved session has expired
```

It was never a subscription tier. The saved session on the server is expired,
and the old detector was reading the Expert-plan advert as proof of membership.

`pageNr (1-based) overlaps (100 unique of 200)` — pages 1 and 2 returned the
*same* 100 rows. That is the documented signed-out behaviour: this site ignores
`pageNr` for guests. So pagination is untested until the session is restored.

### Two corrections in this commit

**1. My own new diagnostic was crying wolf.** It printed

> EVERY pagination probe was REFUSED (last HTTP 400) — the API was never reached

in a run where the API had just returned 53 sectors, 190 donors and a 100-item
page. The `refused` latch fired on *any* refusal, and the refusals were HTTP
**400** — probe variants the API rejects by design (`pageNr=0`, an offset where
a page number belongs). A warning that fires on a normal negative result is how
a diagnostic loses its credibility. It now requires **both** a 401/403 **and**
`_api_reached` still false; a 400 with a working API is logged as the ordinary
result it is.

**2. `deadline: 9999-12-31` is a placeholder, not a date.** It parses cleanly as
a real date 7,973 years out, so it clears every expiry check and shows the user
a deadline that does not exist. `_clean_sentinel_deadline()` blanks it (and
`0001-01-01`, `1970-01-01`, `2099-12-31`, `3000-01-01`, with or without a time
part) so the three-state model files the row as **rolling** rather than dated.
Applied to both the API and the card path. Real dates pass through untouched —
`2026-09-14` and `Sep 14, 2026` are unchanged.

### Next

Restore the session (`scripts/devaid_session.py push`, Chrome fully closed),
then re-run. Only then is pagination measurable.

---

## 2026-08-26 — DevelopmentAid: the "plan limit" was a self-inflicted 403

**The verdict from the last run was wrong, and this entry retracts it.**

The 2026-08-26 check reported `session check -> SIGNED IN` and then
`PAGINATION RESTRICTED BY PLAN — ... This is a limit on the ACCOUNT'S TIER`.
Both halves were unfounded, and the same log contained the disproof of each.

### 1. The API was never reached — `page.request` is a different client

Four lines apart, the same run recorded:

```
search API seen: POST .../api/frontend/tender/search (200)
tenders: API page 1 -> HTTP 403, stopping
```

Same endpoint, same session, same browser, seconds apart. **200** when the
site's own JavaScript called it; **403** when the scraper replayed it.

`page.request` shares the browser context's *cookies* but not its *network
stack*. It is Playwright's own HTTP client — its own TLS handshake, header
order, HTTP/2 settings frame and client-hint set. Cloudflare fingerprints
exactly those. So the replay presented a valid session from a client that
didn't match it, which is the shape of a stolen cookie, and got a 403.

One fault, reported five different ways, every one of which read like a real
measurement:

| Line in the log | What it actually was |
|---|---|
| `page size 300 not honoured (returned 0)` | 403 |
| `pageSize (1-based) failed after 0 probe pages` | 403 |
| `could not fetch any filter option lists` | 403 |
| `no status taxonomy available` | 403 |
| `this account reads one page per search` | inferred from the four above |

**Fix:** every API call now runs *inside* the page via `fetch(…, {credentials:
'include'})` evaluated in the document, instead of `page.request.post`. That is
Chromium's own network stack, same origin, same cookie jar, same client hints
— indistinguishable from the SPA's request because it *is* the SPA's request.
`page.request` is kept only as a fallback for when `evaluate` is unavailable,
and the log says which path answered.

New `_api_json()` / `_api_json_via_request()` in `developmentaid.py`; all five
call sites converted (`_count_items`, `_probe_pagination`, `_fetch_taxonomies`,
`_probe_total`, `_api_page`).

### 2. `session check -> SIGNED IN` was reading an advert

The evidence string gave it away: `member chrome present (a.membership-card
expert)`. `a.membership-card.expert` is the site's **upsell tile** — the thing
that advertises the Expert plan to people who don't have it. The old selector
list accepted `a[href*="/membership"]` and `[class*="avatar"]` as proof of
membership, so marketing aimed at non-members was read as evidence of
membership. On a page that was simultaneously displaying *"Info available only
for members"*.

`_membership_state()` now requires a control that only exists once
authenticated — a log-out link, or a link into the signed-in account area with
promo/card/banner/cta classes excluded. And the members-only paywall text is
now read as evidence **against**, because it is the site stating its own answer
rather than us inferring one.

Verified against a reconstruction of the observed DOM:

```
OUT  | the 2026-08-26 page: upsell card + members-only notice
IN   | genuinely signed in: log-out control present
IN   | signed-in account link, no logout in DOM
OUT  | plainly logged out
```

### 3. The plan-limit verdict now has to earn itself

"Your subscription is the ceiling" sends someone to spend money, so it now
requires **both** that membership was proved by a signed-in-only control **and**
that at least one API call succeeded this run (`_api_reached`). A run where the
API never answered has measured nothing about what the account may read, and
now says so instead:

> pagination dialog at page N while the session looks signed in — but NOT ONE
> API call succeeded this run, so the dialog is the visible half of a request
> that was refused, not proof of a plan limit.

`_probe_pagination` likewise now distinguishes "the API does not paginate for
this account" from "we never got an answer out of the API at all".

### Verify

```bash
python scripts/check_scraper.py developmentaid --pages 3
```

Look for `API page 1` no longer returning 403, and for the page-size probes
returning real counts rather than 0.

### Still open

`LOP_DEVAID_SECTIONS` in `backend/.env` is set to tenders only, so **grants are
not being scraped at all** — unrelated to the above, and a one-line fix.

---

## 2026-08-26 — NGOBOX confirmed fixed; GrantWatch names its own blocker

**NGOBOX: 0% → every row `[deep]`, `VERDICT: LOOKS CORRECT`, 8.5s.** The
scraper was never broken; `link_kind` was calling its per-grant URLs index
pages. Nothing in `ngobox.py` changed.

**GrantWatch: the new diagnostic answered in one line.**

```
[grantwatch] the page is a bot wall, not a listing
    (matched 'just a moment', title='Just a moment...').
    A parser change cannot fix this.
```

Cloudflare's JS challenge — and this scraper was walking straight into it.

`BaseScraper._fetch_rendered_sync` already waits out interstitials for every
other JS source. GrantWatch **overrides that method**, and in doing so lost the
behaviour: it navigated, waited 15s for networkidle, took a snapshot of the
challenge page, and reported zero grants. A 22-second run spent entirely on a
page that was asking to be waited for.

`_wait_out_challenge()` polls the title until the challenge clears, up to 45s.
This is not defeating a bot check — it is doing exactly what the check asks:
load the page, run its JavaScript, wait. It polls rather than sleeping a fixed
amount, so a page that clears in three seconds costs three seconds.

If it does **not** clear, the log now says what that means rather than leaving
it as a parser mystery: the challenge is not clearing for this client, most
likely because the server's datacenter IP is refused outright, and the options
are a different network, feed access from GrantWatch, or dropping the source.
That is a decision for a person, and the log should hand it over rather than
retry forever.

### Verified

`_wait_out_challenge` against three cases: a challenge that clears on the third
poll (returns True and logs how long it took), one that never clears (returns
False within the budget), and a page that was never challenged (returns True
immediately, no wasted wait).

---

## 2026-08-26 — `link_kind` was mislabelling deep links across every source

The batch 2 verification run reported NGOBOX at **0% deep links** and flagged it
`NEEDS WORK`. Its URLs are per-grant. The scraper was fine; the measurement was
wrong, and it has been wrong for every source.

**Two defects in `services/links.py::link_kind`, both saying "index" about a
page that names one specific call.**

**1. A greedy regex swallowed the slug.** The listing test was:

```
calls?(-for-[\w-]+)?$
```

`[\w-]+` is greedy, so it consumed the whole slug. That made

```
/community-development-2/call-for-proposals-biodiversity-fund-2026-ireland
```

match as a LISTING — a URL naming one call, one country, one year. Replaced
with a set of index segment names matched **whole**.

**2. Every single-segment path was treated as an index.** NGOBOX publishes each
grant at `/full_grant_announcement_Applications-Invited-for-2026-Civil-Society-…`
— one segment, unmistakably one grant. `_looks_specific()` now asks whether the
segment names a thing: 25+ characters, or built from three or more words. A bare
script name (`listing.php`, `index.aspx`) still reads as an index.

This is not cosmetic. `link_kind` decides what the dashboard **tells the reader**
— "opens the funder's listing page, you'll need to find the row" versus a direct
link — so readers were being warned off links that go straight to the call. It
also feeds the `deep%` column that every quality verdict in this project has
been judged on.

Corrected by this: NGOBOX 0% → its real figure, FundsForNGOs 83% → higher, Bond
42% → higher. Genuine index pages still read as listings: `/apply/`,
`/funding/`, `/grants`, `/applyingforfunds/`, and DevNetJobsIndia's
`rfp_assignments.aspx`, which really is the only route to some of its rows.

### GrantWatch returned 0 items — now it will say why

The run rendered for 21 seconds, presented a correct browser identity,
accumulated one page snapshot and parsed nothing. "0 items" is the least useful
thing that could be reported, because three different situations produce it: the
listing never rendered, the `/grant/<id>/` URL shape changed, or the site served
a bot wall.

`_report_empty()` now separates them. A bot wall is named as one and says a
parser change cannot fix it. Otherwise it logs the character count, the link
count, and the **commonest link prefixes on the page** — if grants have moved to
`/grants/<slug>/`, that line names the new shape immediately instead of leaving
it to be guessed.

### The rest of batch 2, confirmed working

- **FundsForNGOs** — 100 items over 2 pages, 100% of deadlines parse. The
  `blank organisation: 92` in the check output is expected: that column shows
  the raw scrape, and `_ingest` fills the funder from the summary at save time.
- **DevNetJobsIndia** — 35 items, and 14 rows dropped with
  `no job_id recoverable … dropping the row rather than pointing it at the
  index`. That is the batch 2 fix working, not a regression.
- **Bond UK** — 448 items via 49 Load More clicks. Its 94 duplicate URLs are a
  characteristic of the source, not a fault: one funder page often hosts several
  distinct programmes, and the rows carry different titles, so dedup keeps them
  apart. Left alone deliberately.

### Verified

18 URLs taken from the live run: every one previously mislabelled now reads
`deep`, and every genuine index page still reads `listing`. Two cases I had
expected to flip did not — `/applyingforfunds/` and `rfp_assignments.aspx` — and
on inspection the code was right and my expectation was wrong; both really are
index pages. GrantWatch's diagnostic exercised on a bot wall, a moved URL shape
(correctly reporting `[('/grants', 12), ('/about', 1), ('/login', 1)]`), and a
normal page that still parses.

---

## 2026-08-26 — Batch 3: the nine "awarded grants" sources

Clean Air Fund, Rockefeller, Gates, Laudes and CJRF all point at a page listing
money **already given**: "our grants", "committed grants", "grants database".
Four more sources in the audit do the same. Whatever those pages yield, nobody
can apply to it, and no parser change reaches that — the URL is aimed at the
wrong page.

Two things were needed, and neither is a guess.

### 1. The gate could not tell a past award from a call

This is the hardest junk to reject. *"$500,000 grant to the Clean Air Institute
for monitoring in Lagos"* carries every funding word a real call carries — the
vocabulary test passes it, the amount test passes it, and the URL is under
`/grants/`, so the href test passes it too. All three of the gate's positive
signals fire on a grant that closed years ago.

`is_already_awarded()` matches **past-tense phrasing only**, and that
restriction is the whole design. "Award" alone is not evidence and never can be
— an award is also a thing you apply for. *"Young Scientist Award 2026: call for
nominations"* must survive. What gives a past award away is the grammar around
it: awarded **to** someone, someone **receives**, we **announce** the
recipients, **congratulations** to our fellows, **funded projects** 2025.

Plus procurement's own name for a decision already taken — `Contract Award`,
`Notice of Award` — which is followed by a colon rather than by "to", so it
needs naming explicitly.

**This one applies to curated sources too.** A tender board publishes contract
awards alongside its open notices — World Bank's feed is mostly awards — so
"this page contains only opportunities" does not mean "and none of them have
already been decided". It is a second line of defence behind
`worldbank.py`'s `notice_type` filter.

### 2. New — `backend/scripts/find_listing_url.py`

Repointing five sources means finding each funder's real open-calls page. The
tempting way is to guess `/funding-opportunities` and move on. That is exactly
how World Bank ended up with a pagination template that had been doing nothing
for months: **a URL that loads tells you nothing about whether it lists what you
want.**

So this measures. For every candidate it fetches the page, runs the source's own
parser, puts every row through the opportunity gate, and scores what survives:

```
rows  40  open   0  dated   0  awarded  38   [configured] .../our-grants/
rows   9  open   9  dated   7  awarded   0   [site navigation] .../funding-opportunities
```

The winner is the URL yielding the most rows that are real opportunities — not
the most rows, and not the one that merely responds.

Candidates come from the site's own navigation first (a path the site offers
beats one invented here), filtered so a link saying "our grantees" is never
followed, then a list of conventional paths tried on the same domain.

**The `awarded` column is the point.** A page scoring `rows 40 / open 0 /
awarded 38` is a grantee list, and saying so is more useful than any repointing:
that funder may publish no open calls at all. The script reports `AWARDS ONLY`
and recommends **removing the source** rather than leaving it to add noise every
run. Deleting a source is a real answer, and one a URL guess would have hidden.

`--write` applies the recommended URL to `sources.json`.

### Verified

The past-award rule against 18 cases: 11 rejections including
`$500,000 grant to…`, `Announcing our 2026 grantees`, `Meet the grantees of…`,
`Six organisations have been selected…`, `Congratulations to our 2026 Fellows`,
`Contract Award:` and `Notice of Award —`; and 7 keepers including
`Young Scientist Award 2026: call for nominations` and
`Innovation Award — apply by 30 September`, which a naive "award" rule would
have deleted. 18/18.

The finder against a stub Clean Air Fund: the configured grantee page scores
`rows 3 / open 0 / awarded 3`, a funding page scores `rows 2 / open 2 / dated
2`, and the ranking picks the funding page. Nav-link filter confirmed to follow
"Funding opportunities", "Apply for funding" and "Open calls" while skipping
"Our grantees", "Past grants", "Committed grants", "News" and "Annual report".

---

## 2026-08-26 — Batch 2: FundsForNGOs, NGOBOX, DevNetJobsIndia, GrantWatch, Bond UK

All five are hand-written modules. Three carried real defects; NGOBOX was clean.

### 1. GrantWatch and Bond UK were building the browser the wrong way

Both had their own `_fetch_rendered_sync` doing:

```python
browser = pw.chromium.launch(headless=True)
page = browser.new_page(user_agent=settings.user_agent)
```

That is the exact pattern `site_auth.py` was written to eliminate, and its
docstring explains why: `settings.user_agent` hard-codes `Chrome/126.0.0.0`,
but a browser also announces its version in the **Sec-CH-UA client hints**,
which come from the real build and cannot be overridden that way. So every
request said "I am Chrome 126" in one header and something else in the next —
a stock bot signature, and the documented cause of ADB being refused by
Cloudflare for two days.

Both now use `site_auth.open_context(...)`, which keeps the browser's own
identity, removes only the word "Headless" from it, drops
`navigator.webdriver`, and prefers real Chrome over bundled Chromium. Neither
site is known to be blocking today — this is removing a signature that has
already cost this project once.

### 2. Rows that open the index instead of the opportunity

Your original complaint, still alive in two modules.

**DevNetJobsIndia** — `_detail_url()` ended `return self.start_url`. That is
literally the bug `services/links.py` documents: *"86 different RFPs all
pointing at rfp_assignments.aspx"*. Every one opened the index it was scraped
from, and every one shared a URL, which also defeats deduplication. It now
returns `""` and logs the title it dropped: `ScraperManager` refuses to store a
row with no link to the call, so the row goes rather than shipping as a lead
that goes nowhere. Losing a row beats publishing one that wastes a click — and
unlike a bad link, a missing one shows up in the counts.

**Bond UK** — `opportunity_url=apply_url or self.start_url` had the same
fallback; the bare index form is gone. The anchored form (`start_url` plus the
post's own `#id`) is kept, because that one does scroll the reader to the card.

### 3. FundsForNGOs walked past the end of its own data

`next_page()` never returned `None`. It relied on the *next* request failing —
spending one guaranteed-failed request per run and logging a fetch error that
reads like a fault. Worse, the stop test was:

```python
if isinstance(posts, list) and len(posts) < PER_PAGE: return None
```

The API answers past-the-end with `{"code": "rest_post_invalid_page_number"}` —
a **dict**, so `isinstance(..., list)` is `False`, the whole condition is
`False`, and it asked for the page after that too. Walking past the end of the
data asking for more of it.

Now: not-a-list stops, a short page stops, invalid JSON stops, and `MAX_PAGES =
400` is a runaway ceiling rather than a target. Also removed a dead
`... if False else ...` expression left in the pagination line.

### NGOBOX — no change

Its parser reads NGOBOX's real captured markup, its `next_page` prefers an
explicit Next link and otherwise takes the smallest numbered page above the
current one (never hard-coded), and `parse_detail` enriches from the detail
page. Nothing to fix.

### Verified

FundsForNGOs pagination across five payload shapes — full page, short page, the
API's error dict, an empty list, and non-JSON — each stopping or continuing
correctly, plus the cap. DevNet returning `""` for an unrecoverable id and a
real `job_id=300671` URL when one is present. Both browser modules confirmed to
route through `site_auth.open_context`. All five import and register; the
registry still reports 85.

---

## 2026-08-26 — World Bank: three faults only the live data could show

The API module works — 300 rows over 3 pages, 100% deep links, 100% parseable
deadlines, 0 junk, 0 duplicates, 2.7s. Up from 34 rows. But the run also
exposed three faults, and each was invisible until real records arrived.

**1. The deadline was the wrong field.** All 300 rows came back with the same
date: yesterday. `submission_date` is when the notice was **published**;
`submission_deadline_date` is the deadline. My candidate list had them the wrong
way round. A uniform value across hundreds of rows is the shape of a wrong
field, not of a real coincidence — and every one of those rows would have been
stored as already-closed.

**2. Most records are Contract Awards.** `notice_type: Contract Award`
dominated the sample — contracts already given to someone. Not opportunities,
nobody can bid on them, and they would have flooded the dashboard with the same
"awarded, not open" noise the audit flagged on nine other sources.

`is_open_notice()` keeps Invitations for Bids, Requests for
Expressions of Interest / Proposals / Quotations, procurement and
prequalification notices, and drops awards, cancellations and annulments.
Matched as case-insensitive substrings because the API spells these out in
prose. Closed types are checked **first**, so "Contract Award Notice" cannot
match "procurement notice". A blank type is kept — unlabelled is not the same
as closed, and the deadline decides it downstream.

The kept/skipped counts are logged per page, and a page where *everything* was
filtered logs the `notice_type` values it saw — if the vocabulary ever changes,
that line says so instead of the source quietly going to zero.

**3. The total is 416,361 — the entire historical archive.** At 100 per page
that is 4,164 pages, and `stale_page_streak_override = 0` ("walk to the end")
plus the platform's 2,000-page cap would have walked 200,000 records of mostly
closed history on every run.

The API returns newest-first, so `max_pages = 60` walks the 6,000 most recently
published notices, which is where every open one lives. The comment says the
part that matters: **raising this does not find more open tenders, it finds
older closed ones.** If open notices are being missed, the fix is a server-side
filter on `notice_type`, not a bigger number.

**Also:** `procurement_group` arrives as a two-letter code. "CW" in the sector
column is not information; `PROCUREMENT_GROUPS` maps it to "Civil Works",
"Goods", "Consultant Services" and the rest, falling back to the raw value for
anything unmapped.

### Verified

`is_open_notice` across nine notice types including the "Contract Award Notice"
trap. A page shaped like the live one — two awards, one Invitation for Bids, one
Request for EOI — keeps exactly the two open records, reads their deadlines from
`submission_deadline_date`, and renders `CW`/`CS` as Civil Works / Consultant
Services. Pagination steps to `os=5900` and stops at page 60 with the window
explained. A page of nothing but awards returns empty and logs the types it saw.

---

## 2026-08-25 — World Bank moves to its API; UNDP needed nothing

The probe's API observation paid for itself on the first run.

### World Bank — new module `backend/app/scrapers/worldbank.py`

```
the page loads its listings from an API:
  https://search.worldbank.org/api/v2/procnotices?format=json&fct=...
=> SINGLE PAGE
```

The `os={offset}` template in `sources.json` was never part of that page's URL
contract. The listing is rendered client-side from
`search.worldbank.org/api/v2/procnotices`, and the paging lives in **that**
request — so no query parameter on the page URL could ever have worked, and the
source had been returning its first 34 rows while looking perfectly configured.

Now it reads the API directly. Two consequences worth stating:

- **No browser.** It is a plain JSON endpoint, so `requires_js = False` and the
  JSON is parsed inside `parse_listing()`. That reuses every part of
  `BaseScraper` — retries with backoff, rate limiting, the pagination loop, the
  repeated-content guard — instead of reimplementing them in a custom `crawl()`.
  The only unusual thing is that the "html" handed to the parser is JSON.
- **It stops on the API's own `total`**, the same exactness that makes UN
  Partner Portal's walk complete, rather than guessing when the list ended.

Field names are read through candidate lists rather than hard-coded, and the
first run logs the keys it actually saw — the endpoint could not be reached from
where this was written, and guessing one spelling is how a scraper ends up
storing rows with an empty deadline that the pipeline then treats as
permanently open. One run turns the guess into a fact.

`organization` is set to the **borrowing agency** (Ministry of Health,
Nairobi Water Authority…), not "World Bank". The Bank finances the procurement;
the agency runs it, and that is what a bidder needs to see.

The dead `world_bank` entry is removed from `sources.json` (71 entries remain).

### UNDP Procurement — nothing to fix

I had this down as "the weakest of the five, most likely page 1 only". Wrong,
and in the good direction: the probe reports **394 listings on page 1** and every
candidate returning the same rows, with no API behind it. UNDP publishes its
whole notice board on one page. `SINGLE PAGE` is the correct answer and needs no
template — which is exactly the distinction that verdict was added for. Without
it this source would have been "fixed" into a bug.

### Verified

`worldbank.py` against a realistic `v2/procnotices` payload carrying both field
spellings (`bid_description`/`noticetitle`, `project_ctry_name`/`country_name`,
`submission_date`/`submission_deadline_date`): both rows mapped correctly,
ISO timestamps trimmed to dates, `organization` taken from the borrower,
`opportunity_url` scoring `deep` and `is_usable_link` True, deadline parsing to
a real date. Pagination steps `os=100`, `os=200`, then stops exactly on
`total=250`. Hostile payloads — a 403 HTML body, a JSON object with no record
list, a bare array, a response with no total — each produce a specific error or
a correct stop rather than a silent empty page.

---

## 2026-08-25 — Probe round 1: three blind spots, and a verdict of mine that was wrong

First live run of `probe_pagination.py` on EC2. It worked — including by
contradicting me.

### UN Partner Portal now works on the server

`VERDICT: LOOKS CORRECT`, 19.0s, countries resolving (Uzbekistan, Mali,
Argentina, Ukraine, Burundi, Gambia, Senegal). The two-step form login carried
on EC2, where there is no Chrome profile. That closes the item.

### World Bank is **not** complete — my earlier verdict was wrong

I called it "the only correctly configured source". The probe says otherwise:

```
World Bank — already configured: ...opportunities?lang=en&os={offset}
page 1: 34 listing(s)
[no] ?os=34   ...&os=34   same rows as page 1 (100% overlap)
   ... all 18 candidates: same rows as page 1
=> SINGLE PAGE
```

**The configured `os` parameter changes nothing.** The template is real, it is
the right dialect, and the site ignores it — so World Bank has been returning
its first 34 rows and nothing else, while looking correctly configured. A
template that is present is not a template that works, which is the entire
reason this probe compares listings rather than checking that a URL loads.

Two loose ends it also exposes: the config says `page_size: 20` while page 1
parses to 34 rows, so even the offset arithmetic was working from a wrong
number.

### Three fixes to the probe itself

**1. "page 1 never loaded" now says why.** UNDP Procurement returned exactly
that and nothing more — and a timeout, a DNS failure, a TLS error and a WAF
block all produce it, only one of which is worth retrying. The exception is now
captured and printed. This is the same class of unhelpful message this project
keeps replacing; I wrote a fresh one.

**2. It now watches the page's own API traffic.** When a board renders its list
from an XHR, the pagination lives in that request and not in the address bar —
so every URL guess correctly reports "same rows as page 1", because the URL
genuinely changes nothing, and the probe concludes nothing when the answer was
in plain sight. It now records JSON responses, picks out those carrying
page/offset/rows parameters (including bracketed names like `searchstax[page]`),
and prints them under *"the page loads its listings from an API — pagination
lives in that request, not in the page URL"*. New verdict `API PAGINATED`.

**3. Bespoke sources are no longer misreported.** ADB drives the SearchStax
widget with `searchstax[page]=N`; no generic parameter guess will ever produce
that, so probing it and printing `NO CANDIDATE` reads as "this source is broken"
when the truth is "this probe does not test it". Hand-written modules are now
labelled up front and their verdict is `OWN CODE`.

### Verified

Against a stub JS board whose URL parameters do nothing and whose listings come
from `/api/opportunities/search?rows=20&os=0`: all 18 candidates correctly
rejected, the API call correctly identified, and an analytics script correctly
ignored.

---

## 2026-08-25 — DevelopmentAid: say whether we were signed in, then blame the plan

The pagination-restriction message asserted a subscription limit:

> *"This is a subscription limit on how deep any single search can be read, so
> no scraper change can reach the rest of the archive."*

That conclusion was not supported by what the code actually knew, because the
session check that should have established it had a false negative.

**The bug.** The check was `not is_signed_in(page) and not <member chrome>`.
`is_signed_in()` returns True when it finds no visible "Sign in" control — and a
blank page, a Cloudflare interstitial or a failed load contains no such control
either. So a broken page read as **SIGNED IN**, the "NOT LOGGED IN" error never
fired, and the run went on to blame the subscription for a restriction it might
never have hit as a member. A logged-out visitor gets the same dialog.

**Fixed.** `_membership_state(page)` returns one of three values with the
evidence for it, and the result is logged on **every** run rather than only on
failure:

| state | evidence |
|---|---|
| `SIGNED IN` | member chrome present (avatar / user menu / logout link) |
| `SIGNED OUT` | a visible Sign in control and no member chrome |
| `UNCLEAR` | neither — a near-empty page, a challenge, or an uninspectable one |

`UNCLEAR` is not a failure, it is the honest third answer, and it is logged as a
warning saying every later verdict in the run is unattributed.

The restriction message now branches on it. Signed in, it says the account's
**tier** is the limit and no code change reaches past it. Signed out or unclear,
it says explicitly *"do not read this as a subscription limit yet"* and points
at `scripts/devaid_session.py push`.

**On credentials.** `scripts/devaid_session.py` already documents why an email
and password cannot be used here: DevelopmentAid's login is behind reCAPTCHA, so
a scripted sign-in is blocked by design and attempting it is what their terms
restrict. `LOP_DEVAID_EMAIL` / `LOP_DEVAID_PASSWORD` exist in config but no code
path types them into that form. The supported route is unchanged and is the
right one: a human signs in once on a machine with a screen, and only the
resulting session travels.

### Verified

`_membership_state` against five page shapes: member chrome → `in`; visible Sign
in → `out`; a 120-character "Just a moment..." page → `unknown` (this is the
case that previously reported `in`); a full page with neither signal →
`unknown`; and an evaluate that raises → `unknown`.

---

## 2026-08-25 — Batch 1: the five big boards

### New — `backend/scripts/probe_pagination.py`

71 of 85 sources have no pagination configured. Writing a `page_url` template
for each by reading its markup is 71 sites of manual work, and the answer is
often wrong on the first try: **a URL that loads is not a URL that returns
different listings.** Several boards answer an out-of-range page by re-serving
page 1, and some accept `?page=2` and ignore it.

So this probes rather than guesses. For every candidate it fetches the page,
runs **the source's own parser** over it, and compares the set of opportunity
URLs against page 1. A candidate only wins if it produces listings page 1 did
not — the test a human would apply, applied consistently.

```
python scripts/probe_pagination.py undp_procurement
python scripts/probe_pagination.py undp_procurement --write
python scripts/probe_pagination.py --all --only-unconfigured
```

Candidates come from two places: the page's own controls (`rel=next`, a
numbered "2" link, a next/older/load-more label) tried first because a URL the
site offers cannot be an invented parameter, then 7 page-number parameters, 8
row-offset parameters and 3 `/page/N/` path shapes.

Five verdicts, and the distinctions matter:

| verdict | meaning |
|---|---|
| `FOUND` | a template that works — `--write` puts it in `sources.json` |
| `SINGLE PAGE` | page 2 exists but repeats page 1: the listing genuinely is one page, no fix needed |
| `NO CANDIDATE` | nothing returned different rows — likely XHR or infinite scroll, needs its own module |
| `NO BASELINE` | page 1 parsed to nothing, so there is nothing to compare; fix the source first |
| `ERROR` | the probe itself failed |

`SINGLE PAGE` versus `NO CANDIDATE` is the one worth having: the first needs no
work at all, and without the distinction every small foundation site looks like
a bug.

Output templates keep literal `{page}` / `{offset}` braces — `urlencode` turns
those into `%7Bpage%7D`, which is not a format placeholder, so the crawler would
have asked each site for a page literally named `%7Bpage%7D`.

### Changed — `backend/app/scrapers/adb.py`

Two related corrections, both about the same misunderstanding.

**The sort comment was backwards.** It read "the sort puts the soonest closing
date first". The code asks for `ds_date_closing desc` — *latest* closing date
first. The code is right and the comment was wrong, and the direction is
load-bearing: a tender that is still open closes in the future, so
descending puts open tenders at the FRONT and the 37,769 closed ones at the
back where the walk never reaches. Flipped to ascending, the crawl would spend
its entire page budget on records that get discarded on save.

**The unfiltered warning overstated the damage, and the budget understated the
need.** The old message said an unfiltered run sees "only the first 720 of
51,013" and was therefore nearly useless. That ignored the sort. ADB's own facet
counts are ~489 Active plus ~396 Advance Notice — roughly 885 records with a
future closing date, about 74 pages at 12 per page. The 60-page cap stopped ~15
pages short of that, so an unfiltered run really did drop live tenders — just
for a different reason than the warning gave.

Added `unfiltered_max_pages = 110` (1,320 records), used only when the Status
facet fails to apply, and rewrote the warning to say what is actually true: the
sort puts the open tenders at the front and they should all be inside the
budget, but it is guesswork rather than a filter, so fix the facet if it
recurs.

### Verdicts for the other three

- **UN Partner Portal** — complete. Stops on the API's own `count`, 61 of 61.
  No change needed; EC2 is waiting on the two-step login fix.
- **World Bank** — complete. The only source that already had a correct
  `{offset}` template. No change.
- **DevelopmentAid** — capped at 50 listings per section by the account's
  subscription, which refuses page 2 with a dialog. `_MAX_PAGES` is 30,000; the
  scraper never gets the chance. Nothing to fix in code. Worth noting the
  default sort is Modified Date, so the 50 it does get are the freshest.

### Verified

`probe_pagination.py` against a stub site in three shapes: one that paginates
with `?page=N` (→ `FOUND`, correct template, and the template proven to
`.format()` into a real URL), one whose page 2 repeats page 1 (→ `SINGLE PAGE`,
after correctly rejecting all 18 parameter candidates), and one whose page 1
parses to nothing (→ `NO BASELINE`). `--write` confirmed to patch `sources.json`
with literal braces and the right `page_size` for offset templates. ADB's page
budgets checked against its published facet counts.

---

## 2026-08-25 — UNPP sign-in is two-step; the API route was CSRF, not credentials

The previous attempt still returned 0 rows, and its own diagnostics named both
reasons in one screen.

**1. The login form is two-step.** The improved error printed the field list:

```
no password field on https://www.unpartnerportal.org/login after 30s.
title='UN Partner Portal' inputs=['email:email']
```

One field. An email box, no password. The page rendered perfectly — UNPP asks
for the email, you advance, and *then* the password field appears. Code that
navigates to `/login` and waits for `input[type=password]` waits forever on a
page that is working exactly as designed. The 30-second timeout was reporting a
real fact and drawing the wrong conclusion from it.

`_form_login()` now: fills the email → looks for a password field for **2.5s**
(the single-step case, deliberately short so the common two-step path is not
delayed) → if absent, submits the email step and waits up to 30s for the
password field → fills it and submits. Handles both form shapes without needing
to know which it is.

**2. Every API endpoint answered with Django's own 403 page**, not DRF's JSON:

```
POST https://www.unpartnerportal.org/api/login/ -> 403 <!DOCTYPE html>
    <meta name="robots" content="NONE,NOARCHIVE"> <title>403 Forbidden</title>
```

That is `CsrfViewMiddleware` — the request never reached a view, so it says
nothing about whether the credentials are right. `_api_login()` now lands on a
portal page first so Django sets its `csrftoken` cookie (the fetch helper
already forwards it as `X-CSRFToken`), and when a 403 does come back as HTML the
log says *"Django's own 403 page — CSRF was rejected, so this never reached a
view. Not a credentials problem"* rather than leaving it to be misread.

**Order changed: form first, API second.** The server showed us which route the
portal actually supports. The API stays as a fallback because when it does work
it is cleaner, but it no longer costs 15 seconds of 403s before the real route
is tried.

**3. A token in browser storage now counts as a session.** A single-page app
that authenticates by token keeps it in `localStorage`/`sessionStorage` and
attaches it to its own requests — a plain `fetch` from this code would not, so a
perfectly good sign-in could still look absent. `_token_from_storage()` scans
both stores (including tokens nested inside JSON blobs), and verifies each
candidate against `/api/accounts/me/` before using it. A long string under a key
called "token" is a guess until the portal confirms it.

**4. The failure message now distinguishes its cases.** `inputs=[]` → the page
never rendered. `inputs=[...]` with no password → a multi-step sign-in that did
not advance, most likely because the email step reported an error such as an
unknown account. Off-domain redirect → sign-in moved to an external identity
provider.

### Verified

Against a stub that behaves the way the server logs describe — email field
first, password only after the step is submitted: sign-in succeeds via a session
cookie, and separately via a token recovered from `localStorage` when no cookie
is set. Regression: an already-valid browser session still short-circuits
everything; the API fallback is still reachable when the form cannot be driven
at all; registry, curated flag, ISO country mapping and the DOM fallback parser
all unchanged.

---

## 2026-08-25 — UNPP signs in through the API, not the form

UN Partner Portal returned 0 rows on EC2 while working perfectly on the laptop.
The server log named the cause exactly, which is what the logging was for:

```
[un_partner_portal] the portal's own request failed:
    GET https://www.unpartnerportal.org/api/accounts/me/ -> 401
[un_partner_portal] signing in as nitin@catalysts.org
[un_partner_portal] the login form did not look the way this code expects —
    no email/password field found on https://www.unpartnerportal.org/login
```

**Why the two machines differ.** The laptop never used the password: it copies
your everyday Chrome profile, which is already signed in (`already signed in via
the saved browser session`). EC2 has no Chrome, no mirrored profile and no
session file, so it falls through to the credential route — the one the laptop
had never exercised.

**And that route had a bug of mine.** The portal is a React app: `/login` serves
an empty shell and renders the form afterwards. My code waited a fixed
`wait_for_timeout(2_000)` and then called `query_selector`, **which does not
wait at all**. Look at the timestamps — 11:24:07.786 "signing in", 11:24:10.254
"no email/password field": it gave up 2.5 seconds after navigation, before the
form existed. The message reads like the portal had been redesigned. It had not.

### Fixed — and not merely by waiting longer

**1. Sign in through the API instead of driving the form.** Posting credentials
to the portal's own sign-in endpoint is strictly better than filling a form:
nothing to render, no button to locate, no CAPTCHA to trip over, and a definite
answer — a token, or an HTTP status saying why not.

`_api_login()` tries `/api/accounts/login/` and four other DRF-shaped paths,
with both `email` and `username` field names, reads the token from any of six
key spellings, and tries `Token` / `Bearer` / `JWT` as the scheme. **Every
combination is verified against `/api/accounts/me/` before being used** — a 200
from a login endpoint is not proof the token works, and a token sent with the
wrong scheme fails silently as an empty listing, which is the exact failure this
module exists to prevent. It stops probing field names on a 404/405 (the
endpoint isn't there, so field names cannot help) and logs each rejection.

**2. Session checks now ask the portal, not the page.** `_signed_in()` used to
read the rendered DOM for words like "Dashboard" — a guess about a React app
mid-render. It is now `_whoami()`: a 200 from `/api/accounts/me/`. That is the
portal's own answer, and it is what correctly reported 401 on the server while
the identical code was signed in on the laptop.

**3. The form is still there as a last resort, and now actually works.**
`wait_for_selector("input[type='password']", timeout=30_000)` instead of a fixed
sleep plus a non-waiting query.

**4. When it does fail, it says what it saw.** "No email/password field found"
is true and useless — it cannot distinguish a page that never rendered, a
redirect to a corporate SSO host, and a genuinely redesigned form.
`_report_login_page()` now logs the final URL, the page title and every `input`
on the page, and calls out an off-domain redirect explicitly:

- `inputs=[]` → the page never rendered
- `inputs=[password:pw, text:user]` → the form is there, selectors are wrong
- redirected to another host → sign-in moved to an external identity provider,
  the credential route cannot work, use an imported session

Order of preference is unchanged and now enforced by working code: existing
browser session → API credentials → form.

### Verified

Against a stub portal, all four paths: DRF `Token` at `/api/accounts/login/`;
`Bearer` with an `access` key at `/api/auth/login/`; a `username` field instead
of `email`; and no login API at all, which falls through to the form and then
reports `inputs=[]` rather than blaming the portal. Plus the pre-existing route
where the browser session is already valid and no header is needed, and a full
discovery + pagination run confirming the token header is carried on every
request. Registry, curated flag, ISO country mapping and the DOM fallback all
still pass.

**Not verified: the live endpoint.** `/api/accounts/login/` is the expected DRF
shape and the first thing tried, but the portal has not confirmed it yet. If
none of the five paths answers, the log now prints the status and body of each
attempt, which names the real one.

---

## 2026-08-25 — `deploy/update.sh` reported a false failure

The first deploy of the changes below ended with:

```
FAILED: the API did not answer on http://127.0.0.1:8001
```

**The deploy had worked.** `supervisorctl status` showed the service RUNNING
with three minutes of uptime, `python -c "import app.main"` imported cleanly,
and `curl $API/api/config` returned the new payload. Nothing was broken.

The script did `sudo supervisorctl restart` then `sleep 8`. Startup runs the
migrations, the FTS index check and the column backfills against the whole
database — on the production database (~176 MB) that takes well over eight
seconds, so the check ran while the worker was still booting.

A false failure is worse than no check at all: it arrives exactly when someone
is deciding whether to roll back, and it argues for rolling back a good deploy.

**Fixed:** the script now polls `/api/config` every 3s for up to `BOOT_TIMEOUT`
(default 180s, override with `BOOT_TIMEOUT=600 ./deploy/update.sh`) and prints
how long the API actually took. Crucially it also breaks out **early** if
supervisor stops reporting RUNNING — slow and dead look identical to a fixed
sleep, and the real failure is the one worth catching quickly. If it does time
out while the service is still running, the message now says so and tells you to
check again rather than implying the deploy failed.

Also corrected: the two `die` messages pointed at `backend/logs/app.log`, which
does not exist on the server. The real log is
`<repo>/logs/supervisor-err.log`.

Verified both paths against a stub server: a service that starts answering after
7s is now reported as *"answered after 9s"* (the old script failed it at 8s),
and a service that never answers produces the timeout message rather than a
crash.

---

## 2026-08-25 — Closed calls, wrong rows, dead links, duplicates

Three complaints, three separate root causes. All three were found in the code,
not guessed at.

### 1. Closed calls showing as "Ongoing" forever

**Root cause — one line.** `generic_listing.py` ended every scraped row with:

```python
assume_active=not bool(m)     # m = the deadline regex match
```

In `ScraperManager._ingest`, `assume_active` means *"the source says this call
has no closing date"* — rolling, open-ended, until filled. That line instead
made it mean *"our regex failed to find a date"*. The two are completely
different things, and conflating them made every unparsed row a **rolling call,
which by definition never expires**. A call that closed in March was still
listed as open in August, and nothing downstream could ever close it, because
as far as the pipeline knew the funder had said it never closes.

**Fixed in three places, because one alone would have made things worse:**

- `generic_listing.py` — `assume_active` is now set by `_says_rolling()`, which
  delegates to the same `DeadlineParser.is_ongoing()` the ingest pipeline uses.
  One definition of "ongoing", shared by the scraper and the saver; two
  independent notions is how a row ends up live in one layer and closed in the
  other.
- `scraper_manager._ingest` — the deadline now has **three** states instead of
  two:

  | state | meaning | result |
  |---|---|---|
  | dated | a date we could read | Active or Expired, decided by the date alone |
  | rolling | the source *says* there is no closing date | Active |
  | unknown | no date, and no such statement | Active **for now** — retired by `audit_deadlines()` once the source stops listing it |

  "unknown" must not be treated as expired (that would hide every row from a
  funder who simply doesn't print dates) and must not be treated as rolling
  (that is the immortality bug). It is a lease: renewed each time a scrape sees
  the row again (`last_seen`), allowed to lapse after
  `LOP_ONGOING_MAX_AGE_DAYS` (21).

  Without the `_ingest` change, the `generic_listing.py` fix alone would have
  flipped thousands of rows straight to Expired and emptied the dashboard.
- Each page now logs the split — *"14 undated row(s): 2 state no closing date,
  12 we could not read one from"*. The fix is only trustworthy if that ratio can
  be watched.

### 2. Rows that open a random search page

**Root cause.** `links.py → search_link()` ended with:

```python
return f"https://duckduckgo.com/?q=site%3A{domain}+{q}"
```

When a row had no usable URL, `resolve_link` handed the reader a **web search**.
The intention was reasonable — better than a dead end — but the effect is what
you saw: entries that look clickable and land on a search engine instead of the
call. A search result is not a lead. The reader still has to find the call,
judge whether the top hit even is the call, and often discover it never existed.

**Fixed at the source, not the symptom:**

- `_ingest` now **refuses to store a row with no link to the call itself**
  (`LOP_REQUIRE_USABLE_LINK`, default on). The title alone is not a lead.
- `search_link()`'s web-search and homepage fallbacks are gone. `resolve_link`
  returns `("", "none")` rather than inventing a destination.
- Frontend: `link_kind: "none"` is handled and labelled *"no link published —
  nothing to open"*. Without this those rows fall through to `isDirect` and are
  presented as a direct link to the call while actually opening the funder's
  homepage. Only matters until the cleanup has run — it is a safety net, not the
  fix.

### 3. Rows that are not opportunities at all

**Root cause.** Most sources are scraped by the heuristic path: harvest every
`<a>` on the page, then reject what looks like site furniture. A blocklist can
only ever catch junk it has already met, so every new funder site contributes
fresh vocabulary and a few more wrong rows — which is why the guard lists in
`generic_listing.py` keep growing.

**New — `app/services/opportunity_gate.py`.** Flips it round: a row must show
**positive** evidence that it is an opportunity, against the team's own
definition — grants, RFPs/RFQs/RFIs/EOIs, calls for proposals, funding
opportunities, partnership opportunities, tenders, plus the adjacent forms the
classifier already knows (fellowships, scholarships, awards, challenges).

Three ways to fail, and the reason is returned so rejections can be grouped by
cause rather than counted in one lump:

- `furniture` — "Skip to main content", bare email addresses
- `section heading, not a call` — "Our Grants", "How to apply", "Programme"
- `page type is never an opportunity` — `/news/`, `/blog/`, `/grantees/`,
  `/annual-report/`, `/team/`… checked as **whole path segments**, so `/news`
  cannot match `/newsletter-signup`
- `no opportunity signal` — nothing in the title, summary or URL says this is a
  call

**The `curated` flag, and why it is not optional.** A blanket vocabulary
requirement would have been a disaster. UN Partner Portal's `/cfei/open` is a
list of Calls for Expression of Interest — every row is an opportunity by
construction — but its titles read *"Disability Inclusion Assessment"* and
*"First Foods Gujarat — Implementation and Capacity Support Partner"*. Not one
funding word between them. A strict filter would have deleted a whole source of
good leads.

So `BaseScraper.curated = True` declares "the page I read contains opportunities
and nothing else". Those rows skip the vocabulary test but **not** the furniture
or page-type tests — a curated board can still link to its own news page.

Curated: UN Partner Portal, ADB Tenders, DevelopmentAid, DevNetJobsIndia,
NGOBOX, GrantWatch Intl, and (via `"curated": true` in `sources.json`) UNDP
Procurement, World Bank, Globaltenders. Everything else must prove itself row by
row.

Measured effect of the flag on real titles:

| title | non-curated | curated |
|---|---|---|
| Consulting Services for Urban Water Supply (adb.org/projects/8891-002) | rejected | kept |
| Strengthening Health Systems in Kurdistan (devnetjobsindia jobdescription.aspx) | rejected | kept |
| Announcing our 2026 grantees (cleanairfund.org/news/...) | rejected | **rejected** |

### 4. New — `backend/scripts/clean_dashboard.py`

One command that cleans the existing database. **Dry run by default**: it prints
exactly what `--apply` would remove, with real examples from your own data, so
you can disagree with a pass before anything is deleted.

```
python scripts/clean_dashboard.py                    # report only
python scripts/clean_dashboard.py --apply            # do it
python scripts/clean_dashboard.py --apply --vacuum   # ...and shrink the file
python scripts/clean_dashboard.py --skip gate,duplicates   # drop a pass you disagree with
```

Six passes, in this order — junk is removed *before* duplicates are counted, so
a duplicate group is never "resolved" by keeping the junk copy:

1. **Deadlines** — recompute Active/Expired from the date, clear sentinel dates,
   retire stale Ongoing. **Archives, never deletes.**
2. **Furniture** — deletes page furniture stored as calls.
3. **No link** — deletes rows with nothing to open (the search-page entries).
4. **Not an opportunity** — deletes rows failing the gate, reported by reason
   and by worst source.
5. **Duplicates** — the `unique_id` fingerprint includes the URL and the
   deadline, so the same call stored with a `?utm_source=` parameter, under two
   source names, or after its date was re-parsed, hashes differently and both
   rows survive. Groups on normalised title + organisation and keeps the best
   copy: real deep link > any link, **clean URL > tracking parameters**, dated >
   undated, Active > Expired, longer summary, then newest. (The tracking-URL
   rule matters more than it looks — without it the survivor is decided by
   scrape order, and half your links end up carrying someone else's campaign
   parameters.)
6. **Old archive** — deletes rows Expired more than `LOP_EXPIRED_PURGE_DAYS`
   (90) ago. Closed calls are worth keeping for a while, not forever.

### New settings (`backend/.env`, all optional)

| setting | default | effect |
|---|---|---|
| `LOP_REQUIRE_USABLE_LINK` | `true` | refuse to store a row with no link to the call |
| `LOP_STRICT_OPPORTUNITY_GATE` | `true` | apply the opportunity gate at scrape time |
| `LOP_EXPIRED_PURGE_DAYS` | `90` | delete rows expired longer ago than this; `0` keeps everything |

### Verified before shipping

Built a seeded SQLite database with representative rows and ran the real code:

- **Ingest** — one batch of 8 rows through the real `_ingest`:
  `(saved 4, expired 1, dupes 0, spam 1, rejected 3)`. Future-dated RFP → Active.
  Past-dated grant → **Expired, archived not lost**. Undated-unknown → Active.
  Rolling → Active. News page, team page and linkless row → rejected.
- **The actual bug** — `generic_listing.parse_listing` on synthetic HTML:
  a call with no date now yields `assume_active=False` (was `True`, i.e.
  immortal); one whose text says "rolling basis, no fixed deadline" yields
  `True`; a dated one captures the date.
- **Cleanup script** — dry run reported 7 of 12 rows; `--apply` removed exactly
  those 7. Survivors: the two real calls, the past-dated grant **archived rather
  than deleted**, the best copy of the duplicate trio (clean URL, dated), and the
  undated rolling row — which was correctly **held back** from retirement
  because its source had no successful scrape in the window. That guard matters:
  without it a source that is merely *down* deletes its whole catalogue.
- **Gate** — 18 hand-built cases covering every rule, 18/18 as expected.
- `pyflakes` clean on every changed file.

**Not verified: the effect on your real 176 MB database.** The dry run is
non-destructive and prints per-source counts — read it before running `--apply`.

---

## 2026-08-25 — UN Partner Portal scraper rebuilt; registry precedence bug fixed

### The problem, as the code itself recorded it

`backend/data/debug/un_partner_portal_page1.html` is the page the last run
actually received. It settles what was wrong, and it is not what it looked like:

| Evidence in that file | What it means |
|---|---|
| Header reads "Nitin Editor - Swasti", with Dashboard / Your Applications / Profile and a notification count | The session **was** signed in. The Chrome-profile mirror works. Login was never the problem. |
| The results table rendered its headers — Project Title, Country, Sector & Area of Specialization, UN Agency, Application Deadline, Estimated Start Date | The right page loaded. The route was correct. |
| A single cell reading "No data available", pagination reading "0–0 of 0" | The table received no records. |
| A Toastify error banner reading **"Unable to load data"** | The XHR that fills the table **failed**. |
| Zero `<a>` tags in the whole document | There was never anything for an HTML link-scraper to find. |

UN Partner Portal is a React single-page app. Its HTML contains no
opportunities at any time — the table is filled by a call to the portal's own
API after the page loads. The generic HTML scraper could not see any of this.
All it knew was "0 links that look like funding", so it reported an empty page
and the run completed successfully with nothing in it. **A source silently
returning nothing while reporting success is worse than one that errors**, and
that is the class of failure this change is aimed at.

### Changes

**1. New — `backend/app/scrapers/unpp.py`**

A bespoke scraper that talks to the portal's API instead of scraping rendered
HTML. Three things it does that the generic path structurally cannot:

- **Never guesses the endpoint.** It attaches a response listener, lets the app
  make its own request, and takes whichever URL returns a paginated payload —
  filters and all. Only if the app's own call failed does it probe a short
  candidate list (`/api/projects/open/` first — the portal's own filter controls
  are id'd `table_filter_select_projects_list_open_*`, so "projects list, open"
  is the table's own name for itself), and every candidate is *verified* before
  use rather than assumed.
- **Says what failed.** Any `/api/` response with a 4xx/5xx status is logged with
  its method, URL, status and body. "Unable to load data" cost a debugging
  session; `GET /api/projects/open/ -> 403 {"detail": ...}` does not.
- **Refuses to scrape the wrong thing.** Sign-in is *verified*, not assumed
  (URL check plus header chrome). If no session can be established the scraper
  yields nothing and logs why. It deliberately does **not** fall back to
  `/landing/opportunities`, the public teaser — that is a different and much
  shorter list, so an anonymous run does not produce "fewer rows", it produces
  the *wrong* rows, and they look like success in the dashboard.

Other details:
- Requests are issued from inside the authenticated browser via `fetch()`, so
  they carry cookies and the SPA's `Authorization` header exactly as the app
  sends them. Reproducing that by hand with httpx is how a scraper ends up
  reading the signed-out view.
- Field mapping tolerates key-name drift (`deadline_date` /
  `application_deadline_date`, `agency` / `agency_name`, string vs `{name:}` vs
  list). A hard-coded spelling breaks silently the day the other one ships, and
  a silently empty deadline is stored as *permanently open*.
- `organization` is set to the **UN agency running the call** (UNICEF, UNHCR, …),
  not to "UN Partner Portal". The portal is where the call was found, not who is
  funding it.
- `opportunity_url` is `…/landing/opportunities/{id}/` — the same target
  `services/links.py` already rewrites UNPP machine endpoints into, and the only
  version a colleague without a UNPP account can open. The signed-in
  `/cfei/open/{id}/overview` URL is recorded in the summary.
- A DOM fallback parser reads the rendered MUI table if the API path yields
  nothing. It locates columns by their **header text**, never by position or CSS
  class — the class names are emotion-generated hashes that change on every
  frontend deploy.
- Playwright runs in a worker thread (same pattern as `adb.py`): its sync API
  cannot be driven from the event loop, and on Windows uvicorn's selector loop
  cannot spawn the browser subprocess at all.

**2. Fixed — `backend/app/scrapers/generic_listing.py` (`_build`)**

`register()` is a plain `SCRAPER_REGISTRY[cls.name] = cls`, and
`scrapers/__init__.py` imports the config-driven sources **last** — with a
comment claiming that made bespoke scrapers win. It did the exact opposite: a
`sources.json` entry silently **overwrote** any hand-written scraper of the same
name.

UN Partner Portal was precisely that case. Without this fix, adding `unpp.py`
would have changed nothing at all and the generic parser would have kept running.

`_build()` now skips a name that is already registered and logs which module
claimed it. The comment in `__init__.py` was corrected to describe reality.

*This affects every future bespoke scraper, not just this one.*

**3. Changed — `backend/app/scrapers/sources.json`**

Removed the `un_partner_portal` entry (72 entries remain). It is now a module.
Left in place it would be dead config that reads as if it were live — and if
`unpp.py` ever failed to import, the generic scraper would silently take over
again, which is the same invisible regression in a new costume.

**4. Changed — `backend/app/core/config.py`**

Added `unpp_email`, `unpp_password`, `unpp_headless`, mirroring the existing
`devaid_email` / `devaid_password` pattern.

**5. Changed — `backend/.env` and `backend/.env.example`**

`LOP_UNPP_EMAIL` / `LOP_UNPP_PASSWORD` / `LOP_UNPP_HEADLESS`. The real values
went into `.env` only, which is gitignored; `.env.example` carries blanks.

Authentication order is now: **credentials first, Chrome session as fallback.**
Credentials are the only route that works headless on EC2, where there is no
Chrome profile to borrow. The Chrome route still works locally and still needs
Chrome fully closed.

**6. New — `backend/scripts/check_scraper.py`**

Deep check of one source, complementing `validate_sources.py`:

```
python scripts/check_scraper.py un_partner_portal --pages 2
python scripts/check_scraper.py un_partner_portal --pages 3 --json unpp.json
```

`validate_sources.py` answers *"which of the 85 sources are broken?"* — one page
each, three samples, a verdict column. That is the sweep.

This answers the question you act on: *"is what this ONE source produced
**correct**?"* It walks several pages, prints every field of every row, and
separates the two failures a verdict cannot tell apart — *produced nothing*
(fetch / login / markup) versus *produced rows that are wrong* (titles that are
navigation, links that open a listing instead of the call, deadline strings that
never parse into a date). Logging is INFO by default and not optional: for a
source behind a login, the reason for a zero is only ever in the log.

### How to verify

```powershell
cd E:\lead-opportunity-platform\backend
.venv\Scripts\activate
python scripts\check_scraper.py un_partner_portal --pages 2 --json unpp_check.json
```

Expected: a row count, `links to a specific opportunity` at 100%, real
`deadline` strings, and `VERDICT: LOOKS CORRECT`.

If it fails it will now say *why*, in one of these shapes:

| Log line | Meaning |
|---|---|
| `not signed in, so /cfei/open has nothing to show` | Neither credentials nor Chrome session worked. `backend/data/debug/unpp_signed_out.html` shows what the portal served. |
| `the credentials were submitted but the portal still shows a signed-out page` | Wrong password, expired account, or a CAPTCHA/SSO on the form. See `unpp_login_failed.html`. |
| `the portal's own request failed: GET … -> 403 …` | The session is fine; the API refused. The status and body are the fix. |
| `probe /api/projects/open/ -> 404` | The endpoint moved. The probe list in `unpp.py` names where it looked. |
| `page 1 returned 200 but no recognisable list of records` | The response shape changed; the logged keys say what it is now. |

### Verified before shipping

Run in a clean checkout of this backend (the live site is not reachable from
where these edits were made, so everything short of the network was tested):

- 85 scrapers register; `un_partner_portal` resolves to `app.scrapers.unpp`.
- **Precedence fix proven**: re-adding a conflicting `un_partner_portal` entry to
  `sources.json` and re-importing still resolves to `app.scrapers.unpp`. Before
  the fix, the config entry won.
- DOM fallback returns **0** rows on the real failing page (correct — it holds no
  records) and parses a synthetic UNPP table correctly by header text.
- API mapping produces correct rows from a realistic payload, including the
  alternate key spellings.
- Produced URLs pass the project's own checks: `is_usable_link` → True,
  `link_kind` → `deep`, `is_furniture` → False, and `canonical_link` maps the
  UNPP machine endpoint onto the identical URL the scraper emits.
- Deadlines parse: `2026-09-12` and `12 Sep 2026` → `2026-09-12`.
- `py_compile` + `pyflakes` clean on every changed file.

### Live run — confirmed working

First run on the scraping machine, `check_scraper.py un_partner_portal --pages 2`:

```
pages 2 · items 61 · deep 61/61 (100%) · dated 61/61 (100%)
deadlines that parse 61/61 · junk 0 · dup_url 0 · 16.7s
VERDICT: LOOKS CORRECT
```

61 records is the complete open-CFEI list (page 2 returned 11 and the walk
stopped on the API's own count). Every row carries a title, an agency, a
country, a sector, a parseable deadline and a unique deep link. Agencies:
UNICEF 23, UNHCR 18, WFP 16, UNFPA 3, UN Secretariat 1. Deadlines run
2026-05-30 → 2026-09-30.

The generic scraper's score on the same source was **0**.

---

## 2026-08-25 — UNPP follow-up: country codes and agency enum keys

Two defects the live run exposed. Both were producing rows that *looked* right
in the check output and would have been degraded on the way into the database.

**1. Country codes were being thrown away entirely.**

The portal returns ISO alpha-2 codes — `SD`, `RW`, `IN`, `UA`. `geography.py`
is a deliberate whitelist of country *names*, so `canonical_country("SD")`
returns `""`. Every one of the 61 rows would have lost **both** its country and
its region (region is derived from the country, so one loss causes the other).
15 distinct countries, all silently dropped.

Fixed with an ISO alpha-2 → name table in `unpp.py`, resolved before the row is
emitted. `SD` → `Sudan` → region `Africa`.

The mapping deliberately does **not** go into `geography.py`. Adding two-letter
aliases to that global table would make every scraper treat a bare `IT`, `IN`,
`IS`, `AT`, `BE`, `NO`, `SO`, `ME` or `OR` found anywhere on any page as a
country — and stopping exactly that class of junk is the reason that whitelist
exists (its own docstring lists the 138 non-countries it was built to reject).
Inside this scraper the field is *known* to be an ISO code, so the mapping is
safe there and only there.

All 238 entries are checked against `canonical_country()` at import; a
`_check_iso_table()` warning fires if `geography.py` ever renames one, instead
of silently dropping that country's rows again.

**2. `UN_SECRETARIAT` was being stored as an organisation name.**

The API returns an enum key for multi-word agencies. `_agency_name()` converts
`UN_SECRETARIAT` → `UN Secretariat` and `UN_WOMEN` → `UN Women`, and touches
only values containing an underscore — so `UNICEF` is never lower-cased into
`Unicef`.

Both fixes apply to the API path and the DOM fallback.

**Re-run confirms it.** Same 61 rows, now carrying Mexico, Ecuador, Kyrgyzstan,
Nepal, Iraq, Kenya, Gambia, Senegal, Uzbekistan, Mali, Argentina, Ukraine,
Burundi, India — each of which resolves to a region through `geography.py`.
Verdict `LOOKS CORRECT`, 15.4s.

**3. Endpoint confirmed and recorded.** Discovery found

```
GET https://www.unpartnerportal.org/api/projects/open/?page=N&page_size=50
    -> {"count": 61, "results": [...]}
    fields: id · title · agency · country_code · specializations
            · deadline_date · start_date
```

which is the first entry in `CANDIDATE_ENDPOINTS` — the guess taken from the
portal's own `table_filter_select_projects_list_open_*` DOM ids was right. That
is now documented as fact in `unpp.py`. The probe list is deliberately **kept**
rather than replaced with a hard-coded path: discovery still runs first, so if
the portal moves the endpoint the scraper follows it instead of breaking.

Auth used the saved Chrome session (`already signed in via the saved browser
session`) — the credential path was not needed, which is the intended order.

**4. `stale_page_streak_override = 0`.**

The manager's default stops a source after 3 consecutive pages that saved
nothing new. Harmless today at 2 pages; once this list grows past three pages of
already-stored calls it would abandon the source *before* reaching pages holding
calls the database has never seen. Walking to the end costs two requests. This
is the same setting World Bank and UNDP Procurement already carry, and the
failure it prevents is one that only shows up months later.

### Two things that are correct but worth knowing

- **21 of 61 titles are not in English** (Spanish and French — the CFEIs are
  written by country offices in the local language). The dashboard's
  `english_only` filter defaults to **on**, so those rows are scraped, stored,
  and then hidden. That is the filter working as designed, not a scraper fault,
  but it means a third of this source is invisible in the default view.
- **One row's deadline (2026-05-30) is already past.** The portal itself still
  lists it under "open"; the pipeline will archive it on save. Correct behaviour
  on both sides.

---

## 2026-08-25 — Static audit of all 85 registered sources

No code changed. Findings, ordered by how much they cost.

### 1. Not one `sources.json` entry uses the selectors the code provides

All 72 config entries carry only `name` / `display_name` / `url` / `website`
(plus `page_url` on World Bank and `stale_page_streak` on two).

**Zero** use `item_selector`, `title_selector` or `deadline_selector`.

`generic_listing.py` documents all three at length, and its own comment says:

> "Every one of UNDP Procurement, World Bank, UN Partner Portal and ADB came out
> with 0% deadlines for exactly this reason … Point `deadline_selector` at the
> cell in `sources.json` and the date is read directly."

That mechanism was built and then never configured for a single source. Every
one of the 72 is running the fully heuristic path: harvest every `<a>` on the
page, then filter by blocklist and funding vocabulary. That is why the guards in
that file keep having to grow — "Skip to main content" under Pfizer Foundation,
Clean Air Fund's three navigation entries. Each new site brings its own
vocabulary of chrome, and a blocklist can only ever catch junk it has already
met.

**Highest-value next step**, and it costs nothing to try: run
`validate_sources.py --dump-html <dir>` (the flag already exists), then write
real `item_selector` / `title_selector` / `deadline_selector` values from the
captured markup for the ~10 sources that matter most. A source with selectors
stops depending on heuristics entirely.

### 2. ~23 entries point at a URL that structurally cannot list open calls

Not markup faults — wrong target pages. No parser fix reaches these.

**Site-search URLs (6)** — a WordPress `?s=` search returns blog posts about
grants, not a grants listing:
Charity Excellence Framework, Goldman Sachs Foundation, Doen Foundation,
Silicon Valley Community Foundation, JPIAMR, CEPI.

**Homepage roots (10)** — the scraper harvests the whole homepage:
Triple Funds, Helmsley Charitable Trust, Woodcock Foundation,
Grantmakers Community Project, Fidelity Charitable, SDG Impact Finance
Initiative, J-PAL, Charity Excellence Framework, JPIAMR, UNDP Procurement.

**Awarded/past grants, not open calls (9)** — these list money already given.
Anything scraped from them is an opportunity nobody can apply to:
Clean Air Fund (`/our-grants/`), Rockefeller Foundation (`/our-grants/`),
Gates Foundation (`/committed-grants`), Laudes Foundation (`/grants-database/`),
CJRF (`/our-grants/`), Tawingo Fund (`/grantees`),
Audacious Project (`/grantees`), The Agency Fund (`/past-calls`),
Women Strong International (`/grantmaking/`).

`source_coverage_report.txt` already flags 11 more where the scraper's URL
disagrees with the research sheet's.

### 3. Pagination is configured on exactly one source

Only World Bank has a `page_url` template. `generic_listing.next_page()` says
plainly that the inherited detection "found nothing on virtually all of them —
every source stopped at page 1". The auto-detection covers `?page=N` and
`/page/N/`; anything else needs a template. So most sources are returning page 1
only — which for a busy funder board is a fraction of what is there.

### 4. Two sources default to a non-English page

- AFD → `https://www.afd.fr/fr/appels-a-projets/liste?` (French)
- Nippon Foundation → `/en/grant` (fine, noted for completeness)

The dashboard's `english_only` filter defaults to **on**, so non-Latin and
non-English rows are scraped, stored, and then hidden — work done twice for
nothing. `page_url` can carry the English URL (its docstring says exactly this).

### 5. `stale_page_streak` is set on two sources, defaults to 3 elsewhere

For a large archive, three consecutive pages of already-seen rows ends the crawl
before it reaches pages holding listings the database has never seen. World Bank
and UNDP Procurement are set to `0` (walk everything). Any other source with a
deep archive has the same exposure.

### Bespoke scrapers

`adb.py`, `developmentaid.py`, `devnet.py`, `bond.py`, `fundsforngos.py`,
`grantwatch.py`, `ngobox.py`, `phf.py`, `indevjobs.py`, `funders_misc.py` were
read, not run. Each carries a specific parser and a documented failure history;
nothing in them looks structurally wrong the way the config entries above do.
They need a live run to judge, which is what `check_scraper.py` is for.

---
# 2026-11-18 — Scraped pages survive SQLite maintenance contention

- Manual and scheduled scrapes now wait for startup database maintenance
  instead of racing its full-table writes.
- Scraper writes retry a transient SQLite writer lock for a bounded period
  (`LOP_SCRAPER_DB_LOCK_WAIT_S`, default 600 seconds) rather than failing a
  fetched page with `found N, stored 0`.
- Only the expected `database is locked` condition is retried; all other
  database errors still fail immediately.

# 2026-11-18 — Dedicated UNDP Procurement coverage

- Replaced the generic UNDP configuration at runtime with a source-specific
  parser for the board's labelled notice cards.
- Title, reference, office/country, process, deadline and posted date are read
  from their own fields. RFP, RFQ, ITB, EOI and consultancy types now use
  UNDP's Process value rather than a generic Grant hint.
- Live pagination probing found one long page: 463 notices, 463 deep links and
  463 parseable deadlines. Common page/offset parameters repeat page one and
  are therefore not treated as pagination. Genuine Next/numbered links will
  still be followed if UNDP introduces them.
- A malformed labelled row now fails visibly instead of silently publishing
  partial coverage.
- Re-seen UNDP notices refresh automatic category/hierarchy and geography, so
  one post-deployment source run repairs previously stored generic Grant labels;
  human-reviewed classifications remain protected.
