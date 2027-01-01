# LLM Coordination — DGA Capital monorepo

**Purpose:** Keep Grok, Fable, Claude/Opus, and any other agents working **in concert**, not on top of each other.  
**Owner of this file:** whoever last edited the **Active claims** section (update when you start or finish work).

## Ship path (2026-10-02)

This is the path. Do not invent a second one.

1. Edit `/Users/dplvideo/.grok/worktrees/DGA-Research-Portal/2026-07-13-3a2bb445` on this Mac. Terminal’s prompt says `dga-research-portal`. That is the checkout with `scripts/ollama_desk.py`. Do not rename the GitHub repo.
2. When desk pages change, `npm run build --prefix web/gp-app` and commit `web/gp-app/dist`. Railway does not run Node.
3. Commit everything the next model needs, including `ticket_*.jpg`, `mobile/logo-options/`, and `stocks/AAPL_user_msg.txt`. Do not commit `.env` or generated `stocks/*` reports.
4. Push `main` on `https://github.com/alecmazo/DGA-research-analyst`. That push deploys Railway service **web** (`6aac66bc-eea5-45a1-b808-ff4275886491`) in project `upbeat-ambition`. The service is set to Nixpacks, a `/health` check, and the memory-capped start command in `railway.toml`.
5. Poll `https://portfolio.dgacapital.com/api/build` until it matches `BUILD_VERSION`. A push does not deploy `sliw` unless the commit touches `apps/sliw-agent/**`, `railway.toml`, `nixpacks.toml`, `Procfile`, or `requirements.txt`. Never deploy Postgres unless Alec asks. If the push does not start a web deployment, redeploy service `web` from the commit already on `main`.
6. After a change Alec asked for, commit and push unless he said not to push, not to deploy, or to keep it local. Do not wait for a separate "push it".
7. Credit (`/gp/credit`) and the GPT-oss desk button are already part of this tree. The button calls `gpt-oss-20b-finance` on this Mac and does not call xAI.

**Hosting (2026-10-22):** The Railway workspace is Pro, upgraded from Hobby. Pro still bills for CPU and RAM. One office per database, on the existing Postgres. The web service stays one uvicorn process with the malloc trim in `railway.toml`.

---

## Sync snapshot (2026-07-13)

| Item | Value |
|------|--------|
| Repo | `https://github.com/alecmazo/DGA-research-analyst` |
| Default branch | `main` |
| Last coordination note | 2026-07-13 — Grok high-ROI UX package (Desk/Today/report reader/LP narrative) |
| Do not commit | `.env`, `.claude/`, `.grok/`, generated `stocks/*` reports, runtime CRM under most of `apps/sliw-agent/data/*` (see `.gitignore`) |

If your clone’s `main` is not at this tip (or newer `origin/main`), **pull/rebase first**. Do not force-push `main`.

---

## Surfaces map (who edits what)

| Surface | Paths | Notes |
|---------|--------|--------|
| **Auth gateway** | `web/portfolio.html` | Login at portfolio.dgacapital.com |
| **GP terminal** | `web/gp-app/` (React+TS, `/gp`) | Canonical desk. Legacy HTML at `web/gp/` (`/gp-legacy`). |
| **LP portal** | `web/portfolio-lp.html` | Investor performance / docs / reports |
| **Research PWA** | `web/index.html`, `web/app.js`, `web/style.css` | Mobile tabs: Research / Ideas / Tracker / Fund / Settings |
| **API** | `api/server.py`, `auth_v2.py`, root Python pipeline | Shared backend — coordinate before large changes |
| **Fund domain** | `apps/fund/` | Schema, waterfall, double-entry docs |
| **Sliw Agent** | `apps/sliw-agent/` | Edyta corporate desk (separate product surface) |
| **Mobile app** | `mobile/` | RN design tokens in `mobile/src/design/` |
| **Mockups** | `mockups/` | HTML design explorations (safe to extend) |

Brand tokens (shared spirit): navy `#0A1628`, brand blue `#5BB8D4`.

---

## Protocol (mandatory)

1. **Read this file** before non-trivial edits. Update **Active claims** when you start.
2. **One owner per path cluster.** If a path is claimed, do not edit it; work elsewhere or wait / hand off in chat.
3. **Branch for risky work.** Prefer `agent/<name>/<short-topic>` or `fable/<topic>` / `grok/<topic>`. Merge via PR when possible.
4. **Never force-push `main`.** Never `git reset --hard` on shared branches without explicit human approval.
5. **Do not “fix” broken auth, fund math, or production env** with speculative rewrites. Prefer smallest reversible diffs.
6. **When you finish:** clear your claim, note outcome in **Handoff log**, push if the human asked for remote sync.
7. **Working order first.** If local dirty state looks accidental (mass deletes of tracked files), restore from `origin/main` rather than committing the damage.
8. **Sliw videos are not redeployed.** A video already on the sliw/wedding site (`apps/sliw-agent/` mp4, webm, mov, m4v) stays on the web volume `/data/sliw-media`. Do not put it back in `railway up`, and do not overwrite the stored file, unless Alec specifically asks to replace that video.

### Conflict rule

If two agents need the same file:

- Prefer **split ownership** (e.g. Fable owns GP HTML structure; Grok owns mockups + design doc).
- Or **serialize**: second agent only starts after the first’s claim is cleared and `main` is pulled.

---

## Active claims

> Edit this table when you start/stop work. Empty claim = free for others.

| Agent | Claimed paths / scope | Status | Started | Notes |
|-------|----------------------|--------|---------|--------|
| **Grok** | — | free | 2026-07-13 | Shipped Option 4 volume LLM harness + Desk feeds. Paths released. |
| **Fable** | — | free | — | Safe to take next assigned work; pull `main` first. |
| **Claude/Opus** | — | free | — | Historical builder of much of GP/LP/app; treat large existing surfaces as shared heritage. |
| **Cursor** | — | free | 2026-12-10 | Saved Local Reports list price fix, ui863. Claims released. |

---

## Open product thread (Grok, 2026-07-13) — **partially shipped**

Human greenlit high-ROI package: **GP → mobile research → LP**, light terminal default.

### Shipped in this package

| Surface | Change |
|---------|--------|
| **GP** `web/portfolio-gp.html` | **Desk** = former Research shell (pulse, analyst, movers, reports). **Book Snapshot** card on right rail. Nav: Desk · Positions · Ideas · Fund; labs secondary. **Light theme default**. Report modal: hero + TOC + freshness + Compare. (Standalone Desk tab removed 2026-07-13 — duplicated Research.) |
| **Mobile research** `web/index.html`, `app.js`, `style.css` | Home retitled **Today** with desk snapshot (reports / stale / brief), needs-attention list, report **hero + TOC + freshness**. Cache-bust `?v=ui68-today`. |
| **LP** `web/portfolio-lp.html` | **Portfolio narrative** strip under hero (plain-English total, blended YTD, strongest/softest sleeve, as-of chips). |

### Still open (good next steps for Fable / Grok)

1. True shared design-token CSS module (still three parallel stylesheets).
2. Expand ⌘K search into full command palette (actions, not just tickers).
3. Modularize `portfolio-gp.html` after IA settles.
4. Wire Desk book snapshot to richer chart/YTD if positions payload thin.
5. LP documents tab still placeholder.

**Hot paths — coordinate before editing:**

- `web/portfolio-gp.html`, `web/portfolio-lp.html`, `web/app.js`, `api/server.py`, auth, fund NAV/YTD math

---

## Handoff log

| Date | From → To | Summary |
|------|-----------|---------|
| 2026-07-13 | Grok → Fable / all | Verified local worktree ≡ `origin/main` @ `6708074`. Restored accidental local deletions of tracked Sliw data files + `stock-financials/.gitkeep` (not committed as deletes). Added `.grok/` to `.gitignore`. Left design proposals in conversation only; **no portfolio UI code changes**. |
| 2026-07-13 | Grok → Fable / all | **Implemented** high-ROI UX package (no API/fund math changes): GP Desk + light default + report reader; mobile Today + report hero/TOC; LP narrative strip. Claims released. Pull `main` before further web UI work. |
| 2026-10-19 | Cursor → all | **ui745-20261019-desk-nav.** GP bar is Research / Book / More / On this Mac. Settings, theme, and log out are in the avatar. Daily layout is the desk default and a Desk-menu action; saved layouts are left in place until that action. Claims released. |
| 2026-10-20 | Cursor → all | **ui747-20261020-local-model-picks.** Local model choice left the header. Research, transcripts, and the desk bot each remember their own model. A second local model on the same ticker keeps its own target. Claims released. |
| 2026-10-20 | Cursor → all | **ui750-20261020-dcf-fields.** DCF inputs on On this Mac are short boxes beside their labels. Ship by default: commit and push unless Alec says not to. Claims released. |
| 2026-10-21 | Cursor → all | **ui751-20261021-flows.** Load flow and repo flow left the desk for Settings → Flows, with the production path and the fix order. Claims released. |
| 2026-12-01 | Cursor → all | **ui846-20261201-fin-foreign.** A 20-F or 40-F is no longer stored as dollars. Foreign annuals come from the filing, quarters from Yahoo, and the Financials tab shows the currency and the ADS ratio. Committed on `main`, not pushed. Claims released. |
| 2026-12-02 | Cursor → all | **ui847-20261202-foreign-tab.** Financials has a Foreign tab. A pull of TSM uses the 20-F for the year and Yahoo for the quarters, and the page says so. Claims released. |
| 2026-12-03 | Cursor → all | **ui848-20261203-plan-pct.** Book → Planning hides % of total until it is opened. A liability line has no yield box. Ticket SUP_20261203_d0f4d501. Claims released. |
| 2026-12-03 | Cursor → all | **ui849-20261203-alltime-closed.** A managed account opens with All-Time Performance collapsed. Ticket SUP_20261203_6407a1a7. Claims released. |
| 2026-12-03 | Cursor → all | **ui850-20261203-ytd-delta.** Monthly Performance YTD ends with Delta, portfolio minus the benchmark for that period. Ticket SUP_20261203_478dafa1. Claims released. |
| 2026-12-08 | Cursor → all | **ui851-20261208-fin-cards.** Financials quote card shows the day change once. Margin and ROIC labels drop the extra percent. The next revenue forecast bar ticks management's outlook. Tickets SUP_20261208_3a3d8aa7, SUP_20261208_66d2dcbc, SUP_20261208_f2c90190. Claims released. |
| 2026-12-08 | Cursor → all | **ui852-20261208-report-price.** The open report shows today's last on the cover and in the price chip. A store price older than 90 seconds no longer skips the market. Ticket SUP_20261208_d9cd6af8. Claims released. |
| 2026-12-10 | Cursor → all | **ui853-20261210-fresh-report.** A rerun does not receive the prior note. What changed compares rating and target after the note. Claude Opus 5.5 is the default. The Gamma deck is the Claude report. Version badges are per engine. Printed names are DGA-C and DGA-G. Desk cards snap to a 24px grid. Claims released. |
| 2026-12-10 | Cursor → all | **ui854-20261210-model-cards.** Saved Reports lists the book again. Settings model cards link to each provider's usage dashboard. Opus 5.5 is $4 / $20, and an older CLAUDE_MODEL pin does not keep that price. Ticket SUP_20261210_7b287726. Claims released. |
| 2026-12-10 | Cursor → all | **ui855-20261210-thesis-continuity.** Thesis Continuity is added after the new note. The prior report stays out of the Grok and Claude prompt. An open note shows the section from the archived prior. Claims released. |
| 2026-12-10 | Cursor → all | **ui856-20261210-report-body.** The report route returns the note again. Ticket SUP_20261210_2c81a5c0. Claims released. |
| 2026-12-10 | Cursor → all | **ui857-20261210-local-report.** A local note opens on its own database read. The page retries once if the browser drops the request. Ticket SUP_20261210_6965b788. Claims released. |
| 2026-12-10 | Cursor → all | **ui858-20261210-watchlists.** The Boards page is named Watchlists. On this Mac, Run opens a menu and can run a GuruFocus watchlist or the companies checked in it. Compare opens in a wide window. Ask sits at the bottom of the local page. Claims released. |
| 2026-12-10 | Cursor → all | **ui859-20261210-track-boards.** On this Mac, Run can open a track board and run every company in it, or the companies checked in that board. Claims released. |
| 2026-12-10 | Cursor → all | **ui860-20261210-local-target.** DGA Value shows a Local target. A local note with no frontier report is flagged for a paid run. The page is named Local. Held off main while a GPT-oss batch is running. Claims released. |
| 2026-12-10 | Cursor → all | **ui861-20261210-report-financials.** Local and frontier reports end with the annual Company Dashboard. Held off main with ui860. Claims released. |
| 2026-12-10 | Cursor → all | **ui862-20261210-drop-gemma12.** Gemma 12B is no longer a local model choice. GPT-oss and Gemma 26B remain. Shipping ui860–ui862 to main. Claims released. |
| 2026-12-10 | Cursor → all | **ui863-20261210-local-list-price.** Saved Local Reports was reading the number after the words "current price" ($1, $12, $37). The cover price wins, then the latest quote. Claims released. |
| 2026-12-10 | Cursor → all | **ui864-20261210-credit-stress.** Credit has a Stress tab. It ranks the ICE end-of-day settlement against par. Names below par on the 500 coupon lead. No spread is calculated. Claims released. |
| 2026-12-10 | Cursor → all | **ui865-20261210-local-value.** Saved local targets are the peer-multiple value. A rich multiple is below the price. Peak earnings are not marked as a bargain. Claims released. |
| 2026-12-11 | Cursor → all | **ui866-20261211-ms-target.** Saved local targets are the base case, with bull and bear around it. Local reports open on the company dashboard. Claims released. |
| 2026-12-11 | Cursor → all | **ui867-20261211-ms-card.** The local saved-report card shows Morgan Stanley's published 12-month target. Claims released. |
| 2026-12-11 | Cursor → all | **ui868-20261211-report-flow.** Local reports show one financials snapshot beside section 5. Banks are valued on book and ROE. Claims released. |
| 2026-12-11 | Cursor → all | **ui869-20261211-report-rail.** The local report text is plain. The financials dashboard is a scrolling column beside it. Claims released. |
| 2026-12-11 | Cursor → all | **ui870-20261211-report-windows.** Price charts are separate cards. Frontier reports share the column. Analyze opens each report in its own window. Claims released. |
| 2026-12-11 | Cursor → all | **ui871-20261211-report-sections.** Claude notes keep sections 3–7. The analyst does not replay a thinking signature from another turn. Claims released. |
| 2026-12-11 | Cursor → all | **ui872-20261211-us-listed.** Local menu runs stay on US-listed companies. A typed ticker still runs. Claims released. |
| 2026-12-11 | Cursor → all | **ui873-20261211-call-refresh.** Refresh all fills earnings calls from 2023 on for the desk watchlist and saved reports. A check means the latest call is indexed. The same refresh runs once every three months. Claims released. |
| 2026-12-14 | Cursor → all | **ui874-20261214-borrowings-red.** Borrowings on the Cash + STI chart are red on the local report and the Financials page. Claims released. |
| 2026-12-15 | Cursor → all | **ui875-20261215-report-price.** A saved report keeps the price from the day it was written. The live line stays live. The next Analyze names the old report price, and Claude writes the Munger section. Claims released. |
| 2026-12-15 | Cursor → all | **ui876-20261215-investor-letter.** Account pages build a quarterly or full-year investor letter from the desk books, with a cover letter. Claims released. |
| 2026-12-15 | Cursor → all | **ui877-20261215-planning-cards.** The planning snapshot keeps the strategy number and drops the five summary cards. Claims released. |
| 2026-12-15 | Cursor → all | **ui878-20261215-generate-report.** The financial report card generates the PDF, and a semi-annual period covers the first half. Claims released. |
| 2026-12-15 | Cursor → all | **ui879-20261215-letter-thesis.** The letter prints S&amp;P 500, moves tax activity above external cash, and recaps the saved thesis and upside for names of at least 2%. Claims released. |
| 2026-12-15 | Cursor → all | **ui880-20261215-saved-reports.** Generate Report lists the saved letters and writes the editable Word file to Dropbox → Financial Report. Claims released. |
| 2026-12-15 | Cursor → all | **ui881-20261215-thesis-only.** The holding recap is the thesis only. Section 2 stays out. Claims released. |
| 2026-12-17 | Cursor → all | **ui884-20261217-pnl-column.** The planning sheet highlights the P&L columns in gold, and the snapshot PDF matches. Claims released. |
| 2026-12-18 | Cursor → all | **ui885-20261218-pnl-split.** P&L actual is a quiet column, split into long-term gains, short-term gains, and dividends and interest. Claims released. |
| 2026-12-18 | Cursor → all | **ui886-20261218-tax-edit.** Yield and P&L est open on request. Tax info YTD fills dividends and interest. Long-term and short-term gain are typed. Claims released. |
| 2026-12-18 | Cursor → all | **ui887-20261218-hide-lines.** YTD opens on request. Any planning line can be hidden. The tax total is underlined on total assets. Claims released. |
| 2026-12-18 | Cursor → all | **ui888-20261218-row-twist.** Planning lines collapse from a triangle. Yield and unrealized YTD fold in place. Claims released. |
| 2026-12-18 | Cursor → all | **ui889-20261218-pdf-cols.** Planning PDF and email print only the columns open on the sheet. Claims released. |
| 2026-12-18 | Cursor → all | **ui890-20261218-card-order.** Managed account cards: Open Positions beside monthly performance, Rebalance in the old Open Positions spot, Financial report in the old Rebalance spot. Claims released. |
| 2026-12-23 | Cursor → all | **ui891-20261223-accounts-grok.** Accounts list marks from the store and Fidelity, no Yahoo wait. Grok keeps a reasoning pause and a quiet partial. Claude success does not erase a Grok failure log. Claims released. |
| 2026-12-23 | Cursor → all | **ui892-20261223-fund-cards.** Managed account cards: Attribution beside monthly performance, Open Positions and Rebalance full width under that pair, Financial report in the old Attribution spot. Claims released. |
| 2026-12-23 | Cursor → all | **ui893-20261223-week52-range.** Open Positions on managed accounts and funds shows a 52-week range graphic: line, diamond at last, low and high under the line. Fund Open Positions is full width so the range stays on screen. Claims released. |
| 2026-12-23 | Cursor → all | **ui894-20261223-positions-ytd.** Open Positions on managed accounts and funds shows YTD right after Weight. Claims released. |
| 2026-12-23 | Cursor → all | **ui895-20261223-gamma-financial-report.** Financial report imports a Word letter and notes with formatting. Generate Report still builds the Word file. Gamma Presentation builds a deck in the annual review style. Claims released. |
| 2026-12-23 | Cursor → all | **ui896-20261223-session-close.** After the bell, Open Positions Last and the watchlist use the official close. Claims released. |
| 2026-12-24 | Cursor → all | **ui897-20261224-report-pdf-order.** The financial report opens with quarterly Performance. External cash sits above the tax tables. Claims released. |
| 2026-12-24 | Cursor → all | **ui898-20261224-gamma-report.** Gamma Presentation on the financial report sends a server User-Agent, so Cloudflare stops returning 403 error code 1010. Claims released. |
| 2026-12-25 | Cursor → all | **ui899-20261225-research-notes.** The Desk has a Research notes card for Finance Manager Bot reports. Claims released. |
| 2026-12-25 | Cursor → all | **ui900-20261225-research-note-share.** Graphic research notes on the Desk can be printed and emailed. Claims released. |
| 2026-12-25 | Cursor → all | **ui901-20261225-desk-notes-retry.** Research notes and Headlines retry a dropped Desk fetch. Claims released. |
| 2026-12-31 | Cursor → all | **ui908-20261231-opus-56.** Claude Opus 5.6 is the default. Settings shows the live model and $4 / $20 pricing, and Opus 5.5 stays selectable. Claims released. |
| 2026-12-31 | Cursor → all | **ui909-20261231-astra.** Analyze uses GPT-Astra in place of Kimi. Settings shows the Railway Claude pin and a yellow GPT 6.3 Astra card. Claims released. |
| 2026-12-31 | Cursor → all | **ui910-20261231-account-reports.** Desk Account Reports generates the book for a quarter, semi-annual, or annual period, then Gamma. Claims released. |
| 2026-12-31 | Cursor → all | **ui911-20261231-saved-astra.** Saved Reports shows O and the GPT Astra target and upside. Claims released. |
| 2026-12-31 | Cursor → all | **ui912-20261231-grok-timeout.** Analyze Grok passes an httpx2 timeout the OpenAI SDK accepts. Claims released. |
| 2027-01-01 | Cursor → all | **ui913-20270101-analyze-disclaimer.** Analyze Ticker says the run stays on the server if Desk is left for other pages. Claims released. |
| 2027-01-01 | Cursor → all | **ui914-20270101-analyze-note.** The Analyze run note sits behind an asterisk next to Run. Hover or click opens it. Claims released. |
| 2027-01-01 | Cursor → all | **ui915-20270101-dga-score-astra.** Saved Reports shows the DGA score under each price. DGA Value averages the available Grok, Claude, and Astra targets. Claims released. |

---

## Quick verify (any agent, any machine)

```bash
git fetch origin
git status -sb                    # expect: main...origin/main (clean or only your WIP)
git rev-parse --short HEAD origin/main
# spot-check critical blobs match origin:
git diff --stat origin/main -- web/portfolio-gp.html web/portfolio-lp.html web/app.js api/server.py
```

If `git status` shows mass `D` (deletes) you did not intend:

```bash
git restore .
# then re-apply only intentional WIP
```

---

## Contact / priority for humans

When in doubt: **preserve working production surfaces**, small PRs, document claims here, and ask the human before destructive git or multi-surface rewrites.
