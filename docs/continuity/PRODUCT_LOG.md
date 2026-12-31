# DGA Capital — product log (feature encyclopedia)

**Audience:** the next human or model on a new computer.  
**Purpose:** do not drop features, versions, or constraints.  
**Companion:** `CONTINUITY.md` is the **uiNNN version log**. This file is **what the product is**.

**New session:** Alec copies Settings → **Copy briefing for next agent** and
pastes it here. **You** clone or pull `https://github.com/alecmazo/DGA-research-analyst`
(`main`). If GitHub is locked, ask him to log in in this tool — then you
continue. Do not send him to Terminal to clone. Then read
`GET /api/support/tickets` (Settings → Support tickets & fix trail) so you
know what we already fixed, one problem at a time.

**Phone speed:** Settings → **Copy mobile speed prompt** (same Handoff card).
That paste works in Grok Build or Claude. It still requires the continuity
files in this log plus `docs/mobile-speed/CHECKLIST.md` and `RUNS.md`.

Live probe: `GET https://portfolio.dgacapital.com/api/build`  
GP UI: `https://portfolio.dgacapital.com/gp`  
Repo: `https://github.com/alecmazo/DGA-research-analyst` (`main`)  
Railway: project `upbeat-ambition` · service `web` (GP+API) · service `sliw` · Postgres

If this file and `/api/build` disagree, **live `/api/build` wins** for the current N; then pull `main`.

---

## 0. What this software is

DGA Capital is a **single-GP family office / 3(c)(1) fund desk**:

- Research terminal (watchlist, filings, Analyze, Saved Reports, valuation)
- Fund administration (managed SMAs/IRAs, LP funds, planning, SnapTrade)
- LP portal + native iOS app
- Support-ticket inbox so Alec can file a bug and a coding agent can close it

Canonical GP is **React + TypeScript** at `web/gp-app/` served at `/gp`.  
Legacy HTML at `/gp-legacy` (`web/gp/`) is **not** the source of truth.

Settings → Accounts lists every login. Changing one email or password does not delete the others. For an LP, Edit checks the managed accounts already assigned, including an older nickname or capitalization of the same account, and that check is still there after Save books.

---

## 1. Versioning (do not go backwards)

| Item | Rule |
|------|------|
| Source of truth | `WEB_BUILD_VERSION` in `api/server.py` |
| Also bump | `BUILD_VERSION` (one-line file) **and** a row in `CONTINUITY.md` |
| Format | `ui{N}-{YYYYMMDD}-{short-slug}` |
| N | **Never decrease.** Next = `max(live /api/build, CONTINUITY.md, BUILD_VERSION, git) + 1` |
| UI deploys | `cd web/gp-app && npm run build` then **commit `dist/`** (Nixpacks has no Node) |
| After push | Poll `/api/build` until the new string is live. Do not claim shipped until then. |

Clients poll `/api/build` and hard-reload stale PWAs.

---

## 2. Standing constraints (never regress)

Copy these into every new agent session:

- **No auto-send email.** Share / quarterly letter / memo mail **prompts** for a recipient.
- **Sliw:** Alec and Edyta only. CRM in shared Postgres. Do not resurrect Contacted history unless asked.
- **Demo sandbox:** `demo@dgacapital.com` / `demo123`. Three synthetic books (`DEMO%` short names). Never clone live LPs. Kill switch `_DEMO_DISABLED`.
- **Grok Analyze:** never persist `web_search` tool dumps as `report_md`.
- **Financials `@media print`:** scoped to `.shell`, never `body *` (that blanked Saved Report print).
- **Watchlist day-%:** session prior close, not Yahoo `previousClose`.
- **Index tape:** cash index levels (`^GSPC`, `^DJI`, `^IXIC`, …). Never paint SPY/DIA/QQQ/IWM/GLD as those labels. Store older than 90s refreshes from Yahoo.
- **Watchlist load:** independent of Daily Pulse.
- **Watchlist YTD:** calendar Jan 1; this-year IPOs = % since first print + IPO tag.
- **Accounts rebalance target:** Grok 12m PT vs **live last** (not frozen report %).
- **Saved Reports TGT:** when Grok and Claude both exist, each target has its own live upside.
- **Portfolio Strategist:** receives **both** Grok and Claude PT/upside.
- **Claude Analyst/Strategist:** thinking **off**, medium effort (Opus 5 thinking was $4–$6/run).
- **IC snapshot table required** on Strategist, quarterly letters, memos: Ticker | Δ YTD | Contribution | $ P&L (Modified Dietz).
- **Cash / money-markets:** always $1 par. Never Yahoo-price CASH.
- **Support:** GP sees the inbox; LPs can **file** only. Desk ticket **dot** is GP-only.
- **iOS:** do not App Store-submit without explicit confirmation. TestFlight is OK when asked.
- **Desk bot:** GPT-oss, stacked above Support on the main desk (`GrokBot.tsx`, `FabDock.tsx`). The browser calls `gpt-oss-20b-finance` on this Mac. It does not call xAI. Demo cannot use it.
- **Keep in the repo:** `ticket_*.jpg` and `mobile/logo-options/`. The next model needs the screenshots and the logo studies. Do not delete them.

---

## 3. People, roles, auth

| Role | Who | Sees |
|------|-----|------|
| `gp` / `admin` | Alec (`gp_alec`) | Full terminal `/gp` |
| `lp` | Anatoly, Eugene, Edyta (and others in `auth_v2`) | LP portal + mobile LP tabs only |
| `demo` | Public prospect login | Synthetic books only |

- Login: `POST /api/auth/v2/login` · header `x-auth-v2-token`
- Gateway: `web/portfolio.html` (`/`)
- A GP or admin account can open every fund and managed account. An LP account sees only its assigned books (`/api/v2/lp/*`, fund display settings, balance history).
- There is no shared desk password and no shared fund password. `FUND_DELETE_PASSWORD` is only the extra confirmation on `DELETE /api/fund/admin/delete`, and that route still requires a GP session.
- Settings → Accounts changes any login's email, sets a password, or removes the password without deleting the account. A temporary password stops the GP desk until that person chooses their own. Your own password, which still requires the current one, is under Security.
- GP change-password: Settings → Security
- MFA endpoints exist under `/api/auth/v2/mfa/*`
- Fail-closed if `TOKEN_SECRET` is missing or the public default

---

## 4. Surfaces map (code)

| Surface | Path | URL |
|---------|------|-----|
| GP React (canonical) | `web/gp-app/` | `/gp` |
| GP routes | `web/gp-app/src/App.tsx` | see §5 |
| Legacy GP HTML | `web/gp/` | `/gp-legacy` |
| Login | `web/portfolio.html` | `/` |
| LP portal | `web/portfolio-lp.html` | `/lp` |
| API | `api/server.py` + `api/domains/` | `/api/*` |
| Analyze pipeline | `DGA_analyst.py` | jobs under `/api/research/*` |
| Excel models | `excel_model.py` | Saved Report Excel + valuation pack |
| Quotes / earnings | `market_data.py` | watchlist, pulse, 8-K actuals |
| SnapTrade | `snaptrade_link.py` | holdings, tax lots, YTD |
| Auth | `auth_v2.py` | users, tokens, demo |
| Mobile | `mobile/` (Expo SDK 54) | TestFlight **DGA Capital** |
| Fund schema docs | `apps/fund/docs/` | waterfall, 3(c)(1), double-entry |
| Sliw | `apps/sliw-agent/` | `sliw.edytasliwinska.com` |
| Support | `api/domains/support_tickets.py` | inbox + Desk light |

---

## 5. GP terminal — every tab

Nav (do not reshuffle casually):

**Work:** Desk · Financials · Local · Watchlists · Gurus · Podcasts  
**Lab:** Credit · Transcripts · Munger · Merger Arb · Ship  
**Accounts:** Accounts · Positions · Options · Memos  

Settings stays in the account menu. Sliw stays a gated link.

Chrome-less windows: `/gp/report`, `/gp/research`, `/gp/valuation`.

### 5.1 Desk (`/` · `DeskPage.tsx`)

Free-form board (`DeskBoard`) with reset / collapse / expand. **Ticket status dot** sits after Reset layout (green = 0 open tickets, red = ≥1, hover = count). Polls `GET /api/support/open-count`. The black index row shows each print and its signed day percent, green when up and red when down. The tape does not scroll.

| Card | What it does |
|------|----------------|
| Watchlist | Tickers, last, day %, YTD, earnings chips, report pill. Click row → StockPeek. Earnings chip → `EarningsCard`. |
| Daily Pulse | LLM brief of the book; live prices injected; YOUR BOOK format. |
| Saved Reports | Grok/Claude cards, style pills (VALUE/GROWTH/GARP/RICH/CORE), TGT/upside, clickable valuation chips. Last price comes from the quote store, including names that are not on the watchlist. |
| Analyst | Agentic research; answer opens `/gp/research`. |
| Portfolio Strategist | Whole-book review + IC snapshot; EV; both engines’ PTs. Run the review first. Portfolio roundup is on that saved review. It speaks the review, using the book that was reviewed, and opens Podcasts with the script job already running. |
| Live Markets | TradingView. |
| Market Wire | Official + wire RSS (**no Reuters, no AP**). |
| Market Pulse | Per-name headline + **three** chips: DCF, Comps, Street. Top line: day % + mkt cap / Rev / NI / FCF (last FY). DCF/Street → valuation bridge. Comps → last-FY peer window. |
| Top Movers | $1B+ names by \|day %\|. |
| Analyze Ticker | Multi-engine Analyze (Grok / Claude / DeepSeek / Kimi). Overlay while running. |
| Desk health | Quote / report / pulse counts. |
| Load flow | Live call tree, top down from the center. Credit and the other Work, Lab, and Accounts pages are on it. Green loaded, yellow in flight, red failed. Stays under Portfolio Strategist. |
| Repo flow | Same board, directly under Load flow. Nodes are folder names on `main` (`web`, `gp-app`, `api`, `domains`, `credit`, `merger_arb`, `scanner`, and the other folders this desk calls). A branch moves only while a call is in that folder. |

Support FAB files tickets with screenshot. GPT-oss sits above it on the main desk and runs on this Mac.

### 5.2 Financials (`/financials`)

Company dashboard (DGA Score, ranks, snapshots), Value Line sheet, SEC store, series tables, fund charts, history screen. The Balance sheet chart plots assets, liabilities, and equity. Net income stays on the income chart only. The annual Revenue / NI / EBITDA card paints Yahoo analyst estimates for the next three fiscal years as unfilled outline bars (GuruFocus style) and titles the card with the next earnings date when Yahoo has one. Quarterly view stays actuals only. Income statement, balance sheet, cash flow, and comprehensive income follow Annual / Quarterly; quarterly adds a TTM column (sum of the last four quarters for flows, latest quarter-end for the balance sheet). Analyze uses `company_financials` as primary (SEC 10-K/10-Q Excel, 10-Q merge). Nightly/monthly refresh. Print CSS **must stay `.shell`-scoped**.

DGA Score: negative book equity is **not** a free 100 on ROE; no-debt is fortress on Financial Strength.

### 5.3 Watchlists (`/builder`)

The menu and the page title say Watchlists. The route stays `/builder` (the Builder page). On Local, Research → Run opens a menu. GuruFocus watchlist runs the selected local models on one watchlist, or on the companies checked in that list. Track boards does the same for one tracking board. Compare opens in its own window. Ask sits at the bottom of the local page. The menu item is Local. A saved local note that is missing from Desk saved reports is flagged for a frontier run. The DGA Value card adds a Local target from that note, beside Grok and Claude. Open models on the local page score the installed models and name Qwen3.6 35B-A3B as the one worth a trial. A saved report, local or frontier, ends with the annual Company Dashboard from Financials: the same score, value bars, and charts. Gemma 12B is no longer a local model choice. GPT-oss and Gemma 26B remain. Saved Local Reports shows the latest market price. The cover Price cell wins over a later sentence that says "current price". Sector / GuruFocus boards. Auto boards **Value**, **Growth**, and **Rich** collect tickers when a Local or Saved Report is stamped VALUE / GROWTH / GARP / RICH (GARP → Value and Growth; CORE stays off these three). Date first added, cost, split-adjusted since-add %, notes/FV. Hover snapshot. New-tab financials. Watchlist dropdown, compact rows, add/delete lists. Board switch must stay fast (cache + `_batch_quotes_fast`, no force DCF). GET `/api/v2/builder/lists` does not score the universe.

### 5.3b Gurus (`/gurus`)

SEC EDGAR 13F-HR (stored) + Form 4 / SC 13D/G index. Roster: Ackman, Buffett, Icahn, Druckenmiller (Duquesne), Loeb (Third Point), Einhorn (Greenlight / DME), Tepper (Appaloosa), Marks (Oaktree), Burry (Scion), Paulson, Klarman (Baupost). Summary KPI tiles expand on click. Time-flow lines labeled with tickers. **No GuruFocus API** — GF is the workflow template only. Refresh pulls EDGAR.

### 5.4 Podcasts (`/podcasts`)

Work menu: generate / play / upload roundups. A Portfolio Strategist handoff opens this page with `?roundup=` and the script job keeps running until the script is on screen. The review walks weights from heaviest down and leaves out anything under 1%. It states the rebalance, the rate stance, the political stance, and the next 12 months in plain sentences. Internal tab id remains `lab`. The behind-the-scenes graphic closes when script or audio generation finishes.

### 5.5 Transcripts (`/transcripts`)

Earnings-call / transcript tools. Local Ask reads the open transcript in packets the on-Mac model can handle, saves each section note, and stitches those notes. The reader joins caption lines into paragraphs. Refresh reloads the stored library and the call-coverage table. Enter on a ticker in the library pulls that ticker's calls and shows the pull while it runs.

### 5.6 Positions (`/positions`)

Live lots across managed accounts + LP stakes (`GET /api/v2/lp/me/positions`). Demo-lane SQL must **not** use `LIKE 'DEMO%'` inside parameterized queries (that 500’d Eugene’s mobile Portfolio). The last price is the newest print on hand: today's stored quote, including a brokerage alias such as BRKB → BRK-B. When that quote is older than the SnapTrade sync, the row uses the Fidelity price from the sync. A day move from an earlier session stays blank. The response is not cached.

### 5.7 Options (`/options`)

Covered-call / cash-secured-put wheel. **Held = live Positions book**, not watchlist/demo lots. Rank: uncovered held → covered held → not held, then GS/MS risk/reward.

### 5.8 Accounts (`/fund`)

Managed SMAs/IRAs first, LP funds second, Planning third.

**Account detail (ui604):**

- Back to Accounts **plus** a pulldown of every managed book and LP fund
- **Download** pulldown (Excel / PDF). No Word — there is no fund Word export
- Monthly Performance YTD: Chart/Table + Monthly/Quarterly/Annual pulldowns (YTD grain rolls months)
- All-Time: Chart/Table + Monthly/Quarterly/Annual; Period and Return are pulldowns too
- SnapTrade is the live path; Manual Data Uploads stay hidden
- Rebalance Run is gold; upside = Grok 12m PT vs live last
- Planning: shared GP/LP snapshot; Tax info YTD from SnapTrade activity

### 5.9 Memos (`/memos`)

IC memos / PDF. Snapshot table required when assigned to a book. Publish to LP asks before it emails. The message goes to the investors assigned to that account, with the section in the body. When the account has no investor login, the letter goes to the GP who confirmed. Demo logins are not recipients.

### 5.10 Settings (`/settings`)

Handoff (Copy briefing for next agent, and Copy mobile speed prompt) · Support tickets & trail · Models/routing/schedule · Connections (SnapTrade, Dropbox, …) · Publishing · Security · Users & Funds · System.

### 5.11 Sliw

Gated. Wedding / corporate desk. Alec/Edyta only.

### 5.12 Saved Report window (`/report`)

Print + Excel (Dropbox `/Apps/DGA Research/Excel/`, replace in place) + email prompt. Cover DCF Target on Rating row. Engine aliases on print (Grok→Rock, Claude→Laudia).

### 5.13 Research answer (`/research`)

Analyst / Strategist output window + PDF (masthead, Inter, content-sized tables).

### 5.14 Valuation bridge (`/valuation?ticker=`)

Opened from GARP/VALUE/GROWTH/RICH/CORE pills and Market Pulse chips.

- Approaches table is **not blended** except 12m PT
- Gordon / model DCF vs **DCF User** (FCF × yellow multiple − net debt ÷ **SEC diluted shares**)
- Report leftover share counts (BSX 7.1m) must yield to SEC (~1.48bn). `normalize_shares_millions`
- Insane stored DCF User $/share (60× last) must not overlay Market Pulse
- Market Pulse chips are **only** DCF / Comps / Street (not DCF base, EV/EBITDA Comps, P/E Comps, FY26E, street-anchored, 12m PT)
- Support FAB on the window. Download pulldown: **Print PDF** (`window.print`), **Excel** (`/valuation.xlsx`), **Email** (prompt for recipient — never auto-send)
- Stats line under the ticker: last, day %, market cap, P/E, EV/EBITDA, FCF yield, 52w

### 5.15 Comps window (`/comps?ticker=`)

Opened from the Market Pulse **Comps** chip.

- `GET /api/financials/{ticker}/comps` → `research_comps.load()` (company_financials last FY + live last)
- Columns: EV/EBITDA, P/E, P/S, FCF yield, rev growth, EBITDA margin
- Missing cells render **n/a** — never NTM / (E)
- Same Support FAB + Download pulldown (Excel = `/comps.xlsx`) + ticker stats line as the valuation window

### 5.16 Credit (`/credit`)

Lab menu. High-yield book. About 80 public issuers, keyed by SEC CIK, plus the Paramount Skydance structure. Filter by name, sector, and a minimum yield that starts at 6%. A priced bond under that floor drops off. Coupons and clean prices are typed on the issuer blotter. The call is code. Investment-grade 3–4% coupons are not the book. A clean price typed on the Paramount pricing card stays on that card. The Treasury curve and ICE BofA spread benchmarks load daily. Yield settlement is the next business day. WBD exchange notes keep the year from the filing and do not store a January 1 maturity. Opening any other name loads the annual-report borrowings, cash, interest, and contractual maturity schedule from SEC companyfacts. A filing that tags only long-term debt and capital lease obligations uses that line, and the separate finance lease is not added again. A missing maturity schedule stays missing. A named coupon, rating, or TRACE price stays not found. Paramount remains the only note-by-note deal structure.

### 5.17 Merger arb (`/merger-arb`)

One table per deal with a 0–100 scorecard, filters, and a deal-terms drawer. Old `/merger-arb/analysis/:dealId` links redirect to `?deal=`. Deep dive, local refresh, Ask, confirm, export, sensitivity, notes, and versions run from the drawer. The scanner writes stage `screen` deals. FMP is not a source. Net spread is gross plus target dividends. House probability is rule-based, with a noted override that survives re-scans.

### 5.18 City (`/city`) — offline

The night-city page was taken off the site in `ui722-20261007-city-off`. It did not write portfolio rows. Do not turn the route back on.

### 5.19 City (`/ship`)

Lab menu, labeled City. The page is Portfolio City. The route stays `/ship`. One building is one company and one district is one sector. Height and footprint follow public market cap on a log scale, and a missing cap stays the modest building. Drag rotates. Scroll or pinch zooms in. Double-click frames that building. A click on a building shows that company's market cap, balance-sheet structure, profit and loss, and cash flow on the card. A click on the district shows the companies in that sector. Escape clears the card. Company names are labels, not text baked into the pictures. Empty districts stay off. Demo and non-GP logins see weights only. The ground is a coastal plain with water and mountains. The sky is painted. The shadow stays still while the view rotates.

Technology (core) on the bridge is TSLA, META, and AMZN, plus Information Technology names such as MSFT. The stern is each Fannie and Freddie symbol plus IBRX. Aerospace (SpaceX and the GE Aerospace note) is the gantry, separate from Industrials on the crane. Uber is Consumer Discretionary. Nike is the Consumer Staples sleeve. Howard Hughes, the data-center landlords, Iron Mountain, and Simon are Real Estate. Cash is the anchor. Broad index funds are their own sleeve. GP and admin see position dollars. Demo, a non-GP, and weights mode see percents only. The page does not write portfolio rows. GICS in the classifier stays GICS; the ship sleeves above are the story. The city route stays off.

### 5.20 First paint

Desk is the only GP page in the first JavaScript chunk. Other routes, including City, load when opened. Report / valuation / comps / portfolio popups live in `lib/openWindows.ts` so Desk does not download those pages. Inter fonts start print-media and swap to all after load.

Markets home (`GET /api/mobile/home`) reads a lite watchlist on one pooled connection and fills the index ribbon from that same read. Lite skips migrate, Yahoo, YTD, report flags, and earnings. Brief and pulse still wait 12 seconds. Lite matches `market_quotes` with `upper(symbol)` and attaches `security_meta` names on that same connection. Index misses (the store often only has SPY and IWM) run one `_batch_quotes_fast` and persist so the phone board is not two names.

On the GP phone, Markets is the index board (session, two-column index grid, brief, pulse). Watchlist is a separate tab: Koyfin two-line rows (ticker + company, last, signed change, percent pill) plus Idea Generator. Fund admin lives under More. Do not publish a mobile OTA as part of this restyle. Desktop `web/gp-app` is unchanged.

---

## 6. LP portal & mobile

### LP web (`/lp`)

Performance by fund/SMA, documents / planning (shared worksheet), quarterly letter. Support FAB files tickets; LPs cannot list them.

### Native iOS (`mobile/`)

- TestFlight app **DGA Capital**, bundle `com.dgacapital.research`, ASC 6764731342. Alec installs from TestFlight. He does not use Expo and he does not log in at expo.dev.
- Icon: glass Option A; splash navy `#0A1628`
- Production EAS profile (store). `preview` is simulator-only
- GP tabs: Markets, Watchlist, Research, Financials, Positions, More (Fund is under More)
- Markets (home tab): index board, Watchlist CTA, earnings (±14d watchlist), Market Wire (free RSS), Market Pulse (Yahoo/Google RSS, ranked by |day %|, no LLM). Daily Brief is not on Markets.
- Research: Analyze + saved reports. Earnings and Market Wire live on Markets.
- LP tabs: Positions, Performance, Documents, Podcast, Settings
- A phone UI change ships as a new TestFlight build: `npx eas-cli build --platform ios --profile production --auto-submit --non-interactive` from `mobile/` on the Mac that already has the Apple login. Do not send him to expo.dev. Do not use `eas update` or `eas login` as the ship path.
- Do not submit for App Store review unless he asks.
- APP_BUILD in the repo: `mobile-ui37-owned-cos-20261116`. The TestFlight build he has stays on the last uploaded binary until the next TestFlight upload.

---

## 7. Research / Analyze pipeline

Engines: **Grok**, **Claude (Opus 5 default, thinking off for reports)**, **DeepSeek V4 Pro**, **Kimi**.

- Primary financials: `company_financials` store + live SEC Excel
- Thesis continuity from prior Analyze versions (`analyst_report_versions`)
- Compare panes on Desk
- Jobs: heartbeats, poll recovery, never fake-timeout a live run
- Style classification: VALUE / GROWTH / GARP / RICH / CORE (`excel_model.style_from_metrics`)
  - `VALUE_CUT=0.05` (DCF/last − 1), `GROWTH_CUT=0.15` fwd rev/EPS
  - cheap+growth=GARP, cheap=VALUE, growth=GROWTH, rich=RICH, else CORE
  - Stamp also places the ticker on Watchlists named Value / Growth / Rich (`excel_model.style_watchlist_names`)

---

## 8. Data, quotes, SnapTrade

| Feed | Notes |
|------|--------|
| Quotes | Fast path: cache/store; skip yfinance on Railway when it 401s |
| Earnings | Nasdaq surprise + Yahoo calendar; **8-K Item 2.02 ex99** and **6-K earnings exhibits** for actual EPS + revenue (company total, USD/ADR over local currency). Reject actuals 5× off Street |
| Market Pulse | Public RSS per ticker |
| Top Movers | Yahoo screeners, $1B+ |
| SnapTrade | Live holdings → tax_lots. Residual CASH lot. Tax YTD for Planning. Morning sync |
| Dropbox | Reports + Excel models; replace `{TICKER}_DGA_Model.xlsx` |
| Postgres | Users, funds, tax lots, reports, tickets, planning, SnapTrade cache |

---

## 9. Support tickets

| Action | How |
|--------|-----|
| File | Support FAB (GP or LP) — screenshot + description |
| GP light | Desk green/red dot · `GET /api/support/open-count` |
| Inbox | Settings → Support, or `GET /api/support/agent-inbox` |
| Screenshot | `GET /api/support/tickets/{id}/screenshot` |
| Close | `POST /api/support/tickets/{id}/update` `{status:"fixed", fixed_summary}` |
| Open statuses | `open`, `diagnosing`, `diagnosed`, `in_progress` |

Demo GP never sees live tickets.

---

## 10. Deploy & ops

1. Pull `main`.
2. Implement. Tests under `tests/`.
3. If UI: `npm run build` in `web/gp-app/`, commit hashed `dist/assets` + `index.html` (not `.map`).
4. Bump `WEB_BUILD_VERSION`, `BUILD_VERSION`, CONTINUITY.md row.
5. `git push origin main` → Railway `web`.
6. Poll `/api/build` and health `/health`.
7. If ticket: mark fixed + trail.

Sliw deploys separately (`watchPatterns` on `apps/sliw-agent/**`).

---

## 11. Common traps (already paid for)

| Symptom | Cause / fix |
|---------|-------------|
| LP mobile Portfolio 500 | `LIKE 'DEMO%'` inside psycopg2 `%s` query → `LEFT(short_name,4)` |
| Earnings $1.40B vs $21B Street | 8-K parser grabbed Services revenue; rank **total** |
| DCF User $2,577 on BSX | 7.1m leftover shares; use SEC ~1.48bn |
| Watchlist hung | `with ThreadPoolExecutor` after timeout; Daily Pulse blocking list |
| Report print blank | Financials `body *` print CSS |
| Excel “file format” warning | Download URL must end in `.xlsx` |
| Grok “report” is junk | Live-search tool dump persisted as markdown |
| Board switch slow | Don’t force DCF/Yahoo on every click |
| Wheel HELD on names we don’t own | Held must be Positions book, not watchlist |

---

## 12. “Fix ticket” runbook

1. `GET /api/support/agent-inbox` (or query `support_tickets` where status in open set).
2. Download screenshot.
3. Reproduce on the `page_path` / `active_tab`.
4. Minimal fix. Bump uiN. Push. Confirm `/api/build`.
5. Close ticket. Inbox empty → Desk dot green.

---

## 13. Foreign issuer financials (ui846)

A US 10-K still uses companyfacts. A 20-F, 40-F, or non-USD fact is not written as dollars. Foreign annuals come from the filing; quarters come from Yahoo and are converted into the currency of the typed ticker. The Financials tab badge shows the standard, the FX pair, and the ADS ratio. An unconverted row is left in the reporting currency and kept out of comps.

The Financials page has a Foreign tab (ui847). Pulling a name classifies it first. TSM is a 20-F filer: the year comes from the filing, the quarters from Yahoo, and the tab prints that split. A 10-K name is left on the dashboard.

Book → Planning (ui848) starts with the % of total column hidden. Amount’s “% Tot” control opens it. A liability line does not take a yield, because that debt is what the client owes.

A managed account (ui849) opens with All-Time Performance collapsed. The header keeps the month count and CAGR. The chart opens from that header.

Monthly Performance YTD (ui850) ends with a Delta column. Each row is the portfolio return minus the benchmark for that period. The header stays Delta when the benchmark is not SPY.

Financials (ui851) shows the day's price change once, next to the price. Gross margin, operating margin, net margin, ROIC, and WACC labels no longer repeat the percent sign that is already on the number. The next forecast year has a black tick at management's full-year outlook from the latest earnings release. A sales outlook ticks the revenue bar. When the release guides operating income instead, the tick sits on the EBITDA bar and the hover says operating income. Hovering that year shows the figure, or the range when the release gave one.

A saved report (ui852) keeps the price from the day it was written. Opening the current version shows today's last on the cover, in the price chip, and in the implied return. The research date stays. An older version keeps the price it was filed with. The quote route asks the market before it uses a store price older than 90 seconds.

A local note (ui857) opens on its own database read. The report page retries once when the browser drops the request.

Opening a report (ui856) returns the note. The report route had been attached to the prior-target lookup, so the page showed the header and an empty body for DGA-G and DGA-C.

Thesis Continuity (ui855) is written after the new note, for Claude and for Grok. It names the prior rating and the prior 12-month target, marks the thesis UPDATED or CONSISTENT, and uses this run's thesis as the reason. The prior note's price, market cap, and developments stay out of the prompt. Opening a saved note that never had the section shows it from the archived prior.

Claude Opus 5.6 (ui908) is the default for Analyze, the analyst agent, and the portfolio strategist (`claude-opus-5-6`, $4 / $20 per million tokens, adaptive thinking always on). Settings → Models shows the live Claude id and rates, and a Claude model menu keeps Opus 5.5 (`claude-opus-5-5`, same $4 / $20) selectable. A Railway pin on Opus 5.5, Opus 5, or Opus 4 does not keep the desk on that id unless Settings chooses Opus 5.5.

Settings model cards (ui854) each open that provider's usage dashboard. Claude opens platform.claude.com/usage, Grok opens the xAI console, Kimi opens the Moonshot console, and DeepSeek opens platform.deepseek.com/usage. The Claude card prices Opus 5.5 at $4 / $20 per million tokens. A Railway pin on Opus 5 or Opus 4 does not keep the desk on that id. Saved Reports lists the book again.

A new Analyze (ui853) does not receive the prior note. The model writes from this run's filings, headlines, and price. After the note is saved, the desk appends What changed, which compares only the rating and the 12-month target. Claude Opus 5.5 (`claude-opus-5-5`, $4 / $20 per million tokens, adaptive thinking) is the default for Analyze, the analyst agent, and the portfolio strategist. Grok 4.7 stays the second engine. A Gamma deck is built from the Claude report. Saved Reports shows DGA-G v1 and DGA-C v2 as separate counts. Printed reports say DGA-C in orange and DGA-G in black. Desk cards snap to a 24px grid while they are moved or resized. The Morning Note names its source. A Finance Manager Bot briefing appears there when that note is filed.

The Desk has an Index drawdown analysis card (ui882). It counts how many S&P 500, Nasdaq-100, Dow 30 and Russell 2000 names closed in each band from 0–10% through more than 60% below this year's highest close. Refresh starts a background job. The card keeps the last result while the job runs.

---

*Keep this file honest. When you ship a new surface, add a subsection here **and** a CONTINUITY.md row. Last expanded: 2026-12-01 · ui846.*
