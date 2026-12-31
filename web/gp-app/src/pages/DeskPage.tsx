import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { Button } from '@/components/ui/Button'
import { AnalyzeCard } from '@/components/desk/AnalyzeCard'
import { AnalystCard } from '@/components/desk/AnalystCard'
import { StrategistCard } from '@/components/desk/StrategistCard'
import { SavedReports } from '@/components/desk/SavedReports'
import { CompanyBrief } from '@/components/desk/CompanyBrief'
import { DeskBoard } from '@/components/desk/DeskBoard'
import { IndexDrawdownCard } from '@/components/desk/IndexDrawdownCard'
import { ResearchNotesCard } from '@/components/desk/ResearchNotesCard'
import { AccountReportsCard } from '@/components/desk/AccountReportsCard'
import { EarningsCard } from '@/components/desk/EarningsCard'
import { StockPeek } from '@/components/layout/StockPeek'
import { MarketWire } from '@/components/desk/MarketWire'
import { MarketPulse } from '@/components/desk/MarketPulse'
import { TopMovers } from '@/components/desk/TopMovers'
import { SecUpdatePopup } from '@/components/desk/SecUpdatePopup'
import {
  api,
  ApiError,
  type DailyBrief,
  type Quote,
  type WatchlistEarning,
  type WatchlistResponse,
} from '@/lib/api'
import { requestQuoteRefresh, subscribeQuoteRefresh } from '@/lib/quoteRefresh'
import { kickIndexDrawdownRefresh } from '@/lib/indexDrawdowns'
import {
  delayAfterWatchlist,
  markDeskBooted,
  notifyWatchlistSettled,
} from '@/lib/deskBoot'
import { publishQuotes } from '@/lib/quoteBook'
import { fmtPct, fmtPx, pctClass, relativeTime } from '@/lib/format'
import { openReportWindow } from '@/lib/openWindows'
import styles from './DeskPage.module.css'

function earnChipClass(earn: WatchlistEarning): string {
  if (earn.label === 'BEAT') return `${styles.earn} ${styles.earnBeat}`
  if (earn.label === 'MISS') return `${styles.earn} ${styles.earnMiss}`
  const du = earn.days_until
  if (du === 0) return `${styles.earn} ${styles.earnToday}`
  if (du != null && du < 0) return `${styles.earn} ${styles.earnPast}`
  if (du != null && du <= 2) return `${styles.earn} ${styles.earnSoon}`
  return styles.earn
}

function earnLabel(earn: WatchlistEarning): string {
  const du = earn.days_until
  const label =
    earn.label ||
    (du === 0 ? 'TODAY' : du != null ? `${du}d` : '·')
  const sess = earn.session ? ` ${earn.session}` : ''
  // Compact chip — no "EARN" prefix (was eating row width)
  return `${label}${sess}`
}

function earnTitle(tk: string, earn: WatchlistEarning): string {
  const du = earn.days_until
  const reported = earn.label === 'BEAT' || earn.label === 'MISS' || earn.label === 'RPT'
  const when = reported
    ? 'reported'
    : du === 0
      ? 'TODAY'
      : du === -1
        ? 'yesterday'
        : du != null && du > 0
          ? `in ${du}d`
          : du != null && du < 0
            ? `${Math.abs(du)}d ago`
            : ''
  const bits = [
    `Earnings ${when}`,
    earn.date ? `(${earn.date})` : '',
    earn.session || '',
    earn.fiscal_quarter ? `· ${earn.fiscal_quarter}` : '',
    earn.eps_forecast != null ? `· est ${earn.eps_forecast}` : '',
    '· click for results / beat-miss card',
  ]
  return bits.filter(Boolean).join(' ')
}

function quotePct(q?: Quote | null): number | null {
  if (!q) return null
  const v = q.pct ?? q.pct_change
  return v == null || Number.isNaN(Number(v)) ? null : Number(v)
}

type WlSort = 'day' | 'ytd' | 'last' | 'ticker'
type SortDir = 'desc' | 'asc'

function cmpNum(a: number | null, b: number | null, dir: SortDir): number {
  const aN = a == null || Number.isNaN(a)
  const bN = b == null || Number.isNaN(b)
  if (aN && bN) return 0
  if (aN) return 1
  if (bN) return -1
  const d = a - b
  return dir === 'desc' ? -d : d
}

type DeskSortRow = {
  tk: string
  ytd: number | null
  last: number | null
  abs: number
}

function sortDeskRows<T extends DeskSortRow>(rows: T[], col: WlSort, dir: SortDir): T[] {
  return [...rows].sort((a, b) => {
    if (col === 'ticker') {
      const d = String(a.tk).localeCompare(String(b.tk))
      return dir === 'desc' ? -d : d
    }
    if (col === 'ytd') return cmpNum(a.ytd, b.ytd, dir)
    if (col === 'last') return cmpNum(a.last, b.last, dir)
    // Day % default: |move| so the biggest print stays on top.
    return cmpNum(a.abs, b.abs, dir)
  })
}

const WL_CACHE_KEY = 'dga.desk.wl.v2'

function readWlCache(): WatchlistResponse | null {
  try {
    const raw = localStorage.getItem(WL_CACHE_KEY)
    if (!raw) return null
    const p = JSON.parse(raw) as WatchlistResponse
    if (p && Array.isArray(p.tickers)) return p
  } catch {
    /* ignore */
  }
  return null
}

function writeWlCache(w: WatchlistResponse) {
  try {
    localStorage.setItem(
      WL_CACHE_KEY,
      JSON.stringify({
        tickers: w.tickers || [],
        owned_tickers: w.owned_tickers || [],
        quotes: w.quotes || {},
        earnings: w.earnings || {},
        reports: w.reports || {},
      }),
    )
  } catch {
    /* ignore */
  }
}

function cleanWlPx(v: unknown): number | null {
  const n = Number(v)
  if (!Number.isFinite(n) || n <= 0 || n > 1_000_000) return null
  const digits = Math.abs(n) >= 1 ? 2 : 4
  return Number(n.toFixed(digits))
}

function cleanWlPct(v: unknown): number | null {
  if (v == null || v === '') return null
  const n = Number(v)
  if (!Number.isFinite(n) || Math.abs(n) > 80) return null
  return Number(n.toFixed(2))
}

function cleanWlYtd(v: unknown): number | null {
  if (v == null || v === '') return null
  const n = Number(v)
  if (!Number.isFinite(n) || Math.abs(n) > 2000) return null
  return Number(n.toFixed(2))
}

function asOfAgeDays(asOf?: string | null): number | null {
  if (!asOf) return null
  const t = new Date(asOf).getTime()
  if (Number.isNaN(t)) return null
  return (Date.now() - t) / 86_400_000
}

/** A prior-session day-% is not today's move. Missing as_of is not trusted. */
function dayPctIfCurrent(q?: Quote | null): number | null {
  if (!q?.as_of) return null
  const day = new Date(q.as_of)
  if (Number.isNaN(day.getTime())) return null
  const session = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'America/New_York',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(day)
  const today = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'America/New_York',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date())
  if (session < today) return null
  return cleanWlPct(q.pct ?? q.pct_change)
}

function stampYtd(merged: Quote, src?: Quote | null) {
  if (!src || (src.ytd == null && src.ytd_pct == null)) return
  const y = cleanWlYtd(src.ytd ?? src.ytd_pct)
  if (y != null) {
    merged.ytd = y
    merged.ytd_pct = y
  }
  if (src.ytd_status) merged.ytd_status = src.ytd_status
  if (src.ytd_label != null) merged.ytd_label = src.ytd_label
  if (src.ytd_since != null) merged.ytd_since = src.ytd_since
}

/**
 * Server quote wins, including a blank day-%. A cached print is kept only
 * when the feed missed and that print is under five days old.
 */
function mergeWlQuotes(
  prev: WatchlistResponse | null,
  next: WatchlistResponse,
): WatchlistResponse {
  const prevQ = prev?.quotes || {}
  const nextQ = next.quotes || {}
  const quotes: Record<string, Quote> = {}
  for (const tk of next.tickers || []) {
    const incoming = nextQ[tk] || nextQ[String(tk).toUpperCase()]
    const old = prevQ[tk] || prevQ[String(tk).toUpperCase()]
    const merged: Quote = {}
    const serverPx = incoming ? cleanWlPx(incoming.price) : null
    if (serverPx != null && incoming) {
      merged.price = serverPx
      // Server already drops a day-% that is not this session. A null here
      // must clear the cached move — do not keep yesterday's percent.
      const pct = cleanWlPct(incoming.pct ?? incoming.pct_change)
      merged.pct = pct
      merged.pct_change = pct
      if (incoming.as_of) merged.as_of = incoming.as_of
      stampYtd(merged, incoming.ytd != null || incoming.ytd_pct != null ? incoming : old)
    } else {
      const age = asOfAgeDays(old?.as_of)
      const oldPx = old ? cleanWlPx(old.price) : null
      if (old && oldPx != null && age != null && age <= 5) {
        merged.price = oldPx
        merged.as_of = old.as_of
        const pct = dayPctIfCurrent(old)
        merged.pct = pct
        merged.pct_change = pct
      }
      stampYtd(merged, incoming?.ytd != null || incoming?.ytd_pct != null ? incoming : old)
    }
    if (merged.price != null || merged.ytd != null) quotes[tk] = merged
  }
  return { ...next, quotes }
}

export function DeskPage() {
  const cached = readWlCache()
  const [wl, setWl] = useState<WatchlistResponse | null>(cached)
  const [brief, setBrief] = useState<DailyBrief | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [loading, setLoading] = useState(!cached)
  const [tickerIn, setTickerIn] = useState('')
  const [busy, setBusy] = useState(false)
  const [refreshing, setRefreshing] = useState(false)

  const [analyzeTk, setAnalyzeTk] = useState('')
  const [runToken, setRunToken] = useState(0)
  const [reportsKey, setReportsKey] = useState(0)
  const [earningsTk, setEarningsTk] = useState<string | null>(null)
  const [peekTk, setPeekTk] = useState<string | null>(null)
  const [briefTk, setBriefTk] = useState<string | null>(null)
  const [briefShield, setBriefShield] = useState(false)
  const briefGuardUntil = useRef(0)
  const briefShieldTimer = useRef<number | null>(null)
  const [peekFiling, setPeekFiling] = useState<{
    form?: string
    filed?: string
    url?: string
  } | null>(null)
  const [wlSort, setWlSort] = useState<WlSort>('day')
  const [wlDir, setWlDir] = useState<SortDir>('desc')
  const [ownedSort, setOwnedSort] = useState<WlSort>('day')
  const [ownedDir, setOwnedDir] = useState<SortDir>('desc')

  const loadWatchlist = useCallback(async () => {
    const ac = new AbortController()
    // The full quote book can take longer than the old 10s limit. Paint the
    // store list first so Last is on screen, then wait for the live refresh.
    const limit = 20_000
    const timer = window.setTimeout(() => ac.abort(), limit)
    try {
      try {
        const lite = await api<WatchlistResponse>('/api/watchlist?lite=1', {
          signal: ac.signal,
        })
        setWl((prev) => {
          const merged = mergeWlQuotes(prev, lite)
          writeWlCache(merged)
          return merged
        })
        setLoading(false)
      } catch (liteErr) {
        if (liteErr instanceof ApiError && liteErr.status === 401) throw liteErr
      }
      const w = await api<WatchlistResponse>('/api/watchlist', { signal: ac.signal })
      markDeskBooted()
      setWl((prev) => {
        const merged = mergeWlQuotes(prev, w)
        writeWlCache(merged)
        return merged
      })
      setErr(null)
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return
      const aborted =
        (e instanceof DOMException && e.name === 'AbortError') ||
        (e instanceof Error && /abort/i.test(e.message))
      setErr(
        aborted
          ? 'Watchlist timed out — showing last list. Click Refresh.'
          : e instanceof Error
            ? e.message
            : 'Watchlist failed',
      )
    } finally {
      window.clearTimeout(timer)
      setLoading(false)
      notifyWatchlistSettled()
    }
  }, [])

  const loadBrief = useCallback(async () => {
    try {
      const b = await api<DailyBrief>('/api/daily-brief/latest')
      setBrief(b)
    } catch {
      /* pulse is optional */
    }
  }, [])

  const load = useCallback(async () => {
    await Promise.all([loadWatchlist(), loadBrief()])
  }, [loadWatchlist, loadBrief])

  const refreshingRef = useRef(false)
  const refreshDesk = useCallback(async () => {
    if (refreshingRef.current) return
    refreshingRef.current = true
    setRefreshing(true)
    const t0 = Date.now()
    try {
      void kickIndexDrawdownRefresh()
      await Promise.all([loadWatchlist(), loadBrief()])
      requestQuoteRefresh()
      setReportsKey((k) => k + 1)
    } finally {
      const wait = 700 - (Date.now() - t0)
      if (wait > 0) await new Promise((r) => window.setTimeout(r, wait))
      refreshingRef.current = false
      setRefreshing(false)
    }
  }, [loadWatchlist, loadBrief])

  useEffect(() => {
    if (!wl) return
    const map: Record<string, { price?: number | null; pct?: number | null }> = {}
    for (const tk of wl.tickers || []) {
      const q = wl.quotes?.[tk]
      map[tk] = { price: q?.price ?? null, pct: q?.pct ?? q?.pct_change ?? null }
    }
    publishQuotes(map)
  }, [wl])

  useEffect(() => {
    void loadWatchlist()
    // Brief waits. On the first open of the day it also waits for the list.
    const stopBrief = delayAfterWatchlist(600, () => void loadBrief())
    const unsub = subscribeQuoteRefresh(() => {
      void loadWatchlist()
    })
    return () => {
      stopBrief()
      unsub()
    }
  }, [loadWatchlist, loadBrief])

  useEffect(() => {
    return () => {
      if (briefShieldTimer.current != null) window.clearTimeout(briefShieldTimer.current)
    }
  }, [])

  const openBrief = (tk: string) => {
    if (Date.now() < briefGuardUntil.current) return
    setBriefTk(tk)
  }

  const closeBrief = () => {
    // The brief sits over the desk. A second click on Close lands on the row
    // underneath and opens the brief again, so Close looks like it did nothing.
    briefGuardUntil.current = Date.now() + 600
    flushSync(() => {
      setBriefTk(null)
      setBriefShield(true)
    })
    if (briefShieldTimer.current != null) window.clearTimeout(briefShieldTimer.current)
    briefShieldTimer.current = window.setTimeout(() => {
      briefShieldTimer.current = null
      setBriefShield(false)
    }, 600)
  }

  const rows = useMemo(() => {
    const tickers = wl?.tickers || []
    const quotes = wl?.quotes || {}
    const earnings = wl?.earnings || {}
    return [...tickers]
      .map((tk) => {
        const q = quotes[tk] || quotes[String(tk || '').toUpperCase()] || {}
        const pct = quotePct(q)
        const ytdStatus =
          q.ytd_status === 'ipo' || q.ytd_label === 'IPO' ? 'ipo' : q.ytd_status
        const ytdRaw = q.ytd ?? q.ytd_pct
        const ytd =
          ytdRaw == null || Number.isNaN(Number(ytdRaw)) ? null : Number(ytdRaw)
        const earn = earnings[tk] || null
        const last =
          q.price == null || Number.isNaN(Number(q.price)) ? null : Number(q.price)
        return {
          tk,
          q,
          pct,
          ytd,
          ytdStatus,
          earn,
          last,
          abs: pct == null ? -1 : Math.abs(pct),
        }
      })
  }, [wl])

  const ownedSet = useMemo(() => {
    const s = new Set<string>()
    for (const tk of wl?.owned_tickers || []) {
      const u = String(tk || '').toUpperCase()
      if (u) s.add(u)
    }
    return s
  }, [wl?.owned_tickers])

  const trackingRows = useMemo(
    () => sortDeskRows(
      rows.filter((r) => !ownedSet.has(String(r.tk).toUpperCase())),
      wlSort,
      wlDir,
    ),
    [rows, ownedSet, wlSort, wlDir],
  )
  const ownedRows = useMemo(
    () => sortDeskRows(
      rows.filter((r) => ownedSet.has(String(r.tk).toUpperCase())),
      ownedSort,
      ownedDir,
    ),
    [rows, ownedSet, ownedSort, ownedDir],
  )

  const clickWlSort = (col: WlSort) => {
    if (wlSort === col) {
      setWlDir((d) => (d === 'desc' ? 'asc' : 'desc'))
      return
    }
    setWlSort(col)
    setWlDir(col === 'ticker' ? 'asc' : 'desc')
  }

  const clickOwnedSort = (col: WlSort) => {
    if (ownedSort === col) {
      setOwnedDir((d) => (d === 'desc' ? 'asc' : 'desc'))
      return
    }
    setOwnedSort(col)
    setOwnedDir(col === 'ticker' ? 'asc' : 'desc')
  }

  const addTicker = async () => {
    const tk = tickerIn.trim().toUpperCase()
    if (!tk) return
    setBusy(true)
    try {
      await api('/api/watchlist', {
        method: 'POST',
        body: JSON.stringify({ ticker: tk }),
      })
      setTickerIn('')
      await load()
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Add failed')
    } finally {
      setBusy(false)
    }
  }

  const removeTicker = async (tk: string) => {
    setBusy(true)
    try {
      await api(`/api/watchlist/${encodeURIComponent(tk)}`, { method: 'DELETE' })
      await load()
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Remove failed')
    } finally {
      setBusy(false)
    }
  }

  const focusAnalyze = (tk: string, autoRun = false) => {
    setAnalyzeTk(tk.toUpperCase())
    if (autoRun) setRunToken((n) => n + 1)
  }

  const openPeek = (tk: string) => {
    setPeekFiling(null)
    const sym = (tk || '').trim().toUpperCase().replace(/[^A-Z0-9.\-]/g, '')
    if (sym) setPeekTk(sym)
  }

  // Topbar stock peek → “Run AI analysis” dispatches this event.
  useEffect(() => {
    const onFocus = (e: Event) => {
      const d = (e as CustomEvent<{ ticker?: string; autoRun?: boolean }>).detail
      const tk = (d?.ticker || '').trim().toUpperCase()
      if (!tk) return
      focusAnalyze(tk, !!d?.autoRun)
      // Scroll analyze card into view if present
      window.setTimeout(() => {
        document
          .querySelector('[data-desk-widget="analyze"]')
          ?.scrollIntoView({ behavior: 'smooth', block: 'center' })
      }, 80)
    }
    window.addEventListener('dga-focus-analyze', onFocus)
    return () => window.removeEventListener('dga-focus-analyze', onFocus)
  }, [])

  const cards = [
    {
      id: 'watchlist' as const,
      title: 'Watchlist',
      badge: trackingRows.length || '0',
      flush: true,
      action: (
        <span className={styles.meta}>
          {wl?.timing_ms != null
            ? `${wl.timing_ms}ms`
            : loading
              ? '…'
              : 'Live'}
        </span>
      ),
      children: (
        <div className={styles.fillCol}>
          <div className={styles.addRow}>
            <input
              className={styles.addInput}
              placeholder="Add ticker…"
              value={tickerIn}
              onChange={(e) => setTickerIn(e.target.value.toUpperCase())}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void addTicker()
              }}
            />
            <Button
              size="sm"
              variant="primary"
              onClick={() => void addTicker()}
              disabled={busy}
            >
              Add
            </Button>
          </div>
          <div className={styles.tableWrap}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th>
                    <button
                      type="button"
                      className={`${styles.thSort} ${wlSort === 'ticker' ? styles.thSortOn : ''}`}
                      onClick={() => clickWlSort('ticker')}
                    >
                      Ticker
                      {wlSort === 'ticker' && (
                        <span className={styles.sortMark}>{wlDir === 'desc' ? '▼' : '▲'}</span>
                      )}
                    </button>
                  </th>
                  <th className={`tabular ${styles.colLast}`}>
                    <button
                      type="button"
                      className={`${styles.thSort} ${wlSort === 'last' ? styles.thSortOn : ''}`}
                      onClick={() => clickWlSort('last')}
                    >
                      Last
                      {wlSort === 'last' && (
                        <span className={styles.sortMark}>{wlDir === 'desc' ? '▼' : '▲'}</span>
                      )}
                    </button>
                  </th>
                  <th className={`tabular ${styles.colDay}`}>
                    <button
                      type="button"
                      className={`${styles.thSort} ${wlSort === 'day' ? styles.thSortOn : ''}`}
                      title="Biggest |day %| first — click to reverse"
                      onClick={() => clickWlSort('day')}
                    >
                      Day %
                      {wlSort === 'day' && (
                        <span className={styles.sortMark}>{wlDir === 'desc' ? '▼' : '▲'}</span>
                      )}
                    </button>
                  </th>
                  <th className={`tabular ${styles.colYtd}`}>
                    <button
                      type="button"
                      className={`${styles.thSort} ${wlSort === 'ytd' ? styles.thSortOn : ''}`}
                      title="Calendar year-to-date return — click for largest first"
                      onClick={() => clickWlSort('ytd')}
                    >
                      YTD
                      {wlSort === 'ytd' && (
                        <span className={styles.sortMark}>{wlDir === 'desc' ? '▼' : '▲'}</span>
                      )}
                    </button>
                  </th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {loading && !trackingRows.length && (
                  <tr>
                    <td colSpan={5} className={styles.empty}>
                      Loading quotes…
                    </td>
                  </tr>
                )}
                {!loading && !trackingRows.length && (
                  <tr>
                    <td colSpan={5} className={styles.empty}>
                      {err
                        ? 'Could not load the list — click Refresh.'
                        : ownedRows.length
                          ? 'Every followed name is in an account.'
                          : 'No tickers yet — add a name above.'}
                    </td>
                  </tr>
                )}
                {trackingRows.map(({ tk, q, pct, ytd, ytdStatus, earn }) => (
                  <tr
                    key={tk}
                    className={`${styles.rowClick} ${earn ? styles.rowEarn : ''} ${briefTk === tk ? styles.rowOn : ''}`}
                    onClick={() => openBrief(tk)}
                  >
                    <td>
                      <div className={styles.tkCell}>
                        <button
                          type="button"
                          className={styles.tkBtn}
                          title={`Snapshot for ${tk}`}
                          onClick={(e) => {
                            e.stopPropagation()
                            openPeek(tk)
                          }}
                        >
                          <span className={styles.tk}>{tk}</span>
                        </button>
                        {earn && (
                          <button
                            type="button"
                            className={earnChipClass(earn)}
                            title={earnTitle(tk, earn)}
                            onClick={(e) => {
                              e.stopPropagation()
                              setEarningsTk(tk)
                            }}
                          >
                            {earnLabel(earn)}
                          </button>
                        )}
                        {(wl?.reports?.[tk] || earn?.has_report) && (
                          <button
                            type="button"
                            className={styles.rptBtn}
                            title={`Open saved report for ${tk}`}
                            onClick={(e) => {
                              e.stopPropagation()
                              openReportWindow(tk, 'grok')
                            }}
                          >
                            Rpt
                          </button>
                        )}
                      </div>
                    </td>
                    <td className={`tabular ${styles.colLast}`}>{fmtPx(q.price)}</td>
                    <td className={`tabular ${styles.colDay} ${pctClass(pct)}`}>
                      {fmtPct(pct)}
                    </td>
                    <td
                      className={`tabular ${styles.colYtd} ${pctClass(ytd)}`}
                      title={
                        ytdStatus === 'ipo'
                          ? `Return since IPO price${q.ytd_since ? ` (${q.ytd_since})` : ''} — not a full calendar YTD`
                          : ytd == null
                            ? 'YTD unavailable (no Jan price in store)'
                            : 'Calendar year-to-date %'
                      }
                    >
                      <span className={styles.ytdNum}>{fmtPct(ytd)}</span>
                      {ytdStatus === 'ipo' && (
                        <span className={styles.ytdMark}>IPO</span>
                      )}
                    </td>
                    <td className={styles.actions}>
                      <button
                        type="button"
                        className={styles.rm}
                        onClick={(e) => {
                          e.stopPropagation()
                          void removeTicker(tk)
                        }}
                        title="Remove"
                      >
                        ×
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ),
    },
    {
      id: 'owned' as const,
      title: 'Owned Companies',
      badge: ownedRows.length || '0',
      flush: true,
      action: <span className={styles.meta}>In an account</span>,
      children: (
        <div className={styles.fillCol}>
          <div className={styles.tableWrap}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th>
                    <button
                      type="button"
                      className={`${styles.thSort} ${ownedSort === 'ticker' ? styles.thSortOn : ''}`}
                      onClick={() => clickOwnedSort('ticker')}
                    >
                      Ticker
                      {ownedSort === 'ticker' && (
                        <span className={styles.sortMark}>{ownedDir === 'desc' ? '▼' : '▲'}</span>
                      )}
                    </button>
                  </th>
                  <th className={`tabular ${styles.colLast}`}>
                    <button
                      type="button"
                      className={`${styles.thSort} ${ownedSort === 'last' ? styles.thSortOn : ''}`}
                      onClick={() => clickOwnedSort('last')}
                    >
                      Last
                      {ownedSort === 'last' && (
                        <span className={styles.sortMark}>{ownedDir === 'desc' ? '▼' : '▲'}</span>
                      )}
                    </button>
                  </th>
                  <th className={`tabular ${styles.colDay}`}>
                    <button
                      type="button"
                      className={`${styles.thSort} ${ownedSort === 'day' ? styles.thSortOn : ''}`}
                      title="Biggest |day %| first — click to reverse"
                      onClick={() => clickOwnedSort('day')}
                    >
                      Day %
                      {ownedSort === 'day' && (
                        <span className={styles.sortMark}>{ownedDir === 'desc' ? '▼' : '▲'}</span>
                      )}
                    </button>
                  </th>
                  <th className={`tabular ${styles.colYtd}`}>
                    <button
                      type="button"
                      className={`${styles.thSort} ${ownedSort === 'ytd' ? styles.thSortOn : ''}`}
                      title="Calendar year-to-date return — click for largest first"
                      onClick={() => clickOwnedSort('ytd')}
                    >
                      YTD
                      {ownedSort === 'ytd' && (
                        <span className={styles.sortMark}>{ownedDir === 'desc' ? '▼' : '▲'}</span>
                      )}
                    </button>
                  </th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {!ownedRows.length && (
                  <tr>
                    <td colSpan={5} className={styles.empty}>
                      No followed name is in an account.
                    </td>
                  </tr>
                )}
                {ownedRows.map(({ tk, q, pct, ytd, ytdStatus, earn }) => (
                  <tr
                    key={tk}
                    className={`${styles.rowClick} ${earn ? styles.rowEarn : ''} ${briefTk === tk ? styles.rowOn : ''}`}
                    onClick={() => openBrief(tk)}
                  >
                    <td>
                      <div className={styles.tkCell}>
                        <button
                          type="button"
                          className={styles.tkBtn}
                          title={`Snapshot for ${tk}`}
                          onClick={(e) => {
                            e.stopPropagation()
                            openPeek(tk)
                          }}
                        >
                          <span className={styles.tk}>{tk}</span>
                        </button>
                        {earn && (
                          <button
                            type="button"
                            className={earnChipClass(earn)}
                            title={earnTitle(tk, earn)}
                            onClick={(e) => {
                              e.stopPropagation()
                              setEarningsTk(tk)
                            }}
                          >
                            {earnLabel(earn)}
                          </button>
                        )}
                        {(wl?.reports?.[tk] || earn?.has_report) && (
                          <button
                            type="button"
                            className={styles.rptBtn}
                            title={`Open saved report for ${tk}`}
                            onClick={(e) => {
                              e.stopPropagation()
                              openReportWindow(tk, 'grok')
                            }}
                          >
                            Rpt
                          </button>
                        )}
                      </div>
                    </td>
                    <td className={`tabular ${styles.colLast}`}>{fmtPx(q.price)}</td>
                    <td className={`tabular ${styles.colDay} ${pctClass(pct)}`}>
                      {fmtPct(pct)}
                    </td>
                    <td
                      className={`tabular ${styles.colYtd} ${pctClass(ytd)}`}
                      title={
                        ytdStatus === 'ipo'
                          ? 'Return since IPO'
                          : 'Calendar year-to-date %'
                      }
                    >
                      <span className={styles.ytdNum}>{fmtPct(ytd)}</span>
                      {ytdStatus === 'ipo' && (
                        <span className={styles.ytdMark}>IPO</span>
                      )}
                    </td>
                    <td className={styles.actions}>
                      <button
                        type="button"
                        className={styles.rm}
                        onClick={(e) => {
                          e.stopPropagation()
                          void removeTicker(tk)
                        }}
                        title="Remove from followed names"
                      >
                        ×
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ),
    },
    {
      id: 'pulse' as const,
      title: 'Morning note',
      badge: brief?.source || brief?.provider || '—',
      action: (
        <span className={styles.meta}>
          {brief?.generated_at ? relativeTime(brief.generated_at) : '—'}
        </span>
      ),
      children: brief?.markdown ? (
        <div className={styles.pulse}>
          <div className={styles.meta}>
            {brief.source === 'Finance Manager Bot'
              ? `Source: Finance Manager Bot${brief.date_str ? ` · ${brief.date_str}` : ''}`
              : `Source: ${brief.source || brief.model || 'Desk schedule'}`}
          </div>
          {brief.source === 'Finance Manager Bot' && brief.filed_today === false && (
            <p className={styles.meta}>
              This is the last note the Finance Manager Bot filed. Today's briefing has not arrived.
            </p>
          )}
          {brief.source !== 'Finance Manager Bot' && (
            <p className={styles.meta}>
              Finance Manager Bot has not filed today's briefing in this desk.
            </p>
          )}
          <pre className={styles.pulsePre}>{brief.markdown.slice(0, 24000)}</pre>
        </div>
      ) : (
        <div className={styles.emptyBlock}>
          <p>No morning note yet. It runs on the Settings schedule.</p>
        </div>
      ),
    },
    {
      id: 'mpulse' as const,
      title: 'Headlines',
      badge: 'Free',
      flush: true,
      action: <span className={styles.meta}>Newest headline</span>,
      children: (
        <MarketPulse
          watchlist={wl?.tickers || []}
          quotes={wl?.quotes || {}}
          onPeek={openPeek}
          bare
        />
      ),
    },
    {
      id: 'reports' as const,
      title: 'Saved Reports',
      flush: true,
      children: (
        <SavedReports
          refreshKey={reportsKey}
          onAnalyze={(tk) => focusAnalyze(tk, false)}
          embed
        />
      ),
    },
    {
      id: 'analyst' as const,
      title: 'Analyst',
      badge: 'Agentic',
      action: <span className={styles.meta}>Live quotes · reports · news</span>,
      flush: true,
      children: <AnalystCard bare />,
    },
    {
      id: 'strategist' as const,
      title: 'Portfolio Strategist',
      badge: 'Agentic · EV',
      action: (
        <span className={styles.meta}>whole-book → roundup / memo</span>
      ),
      flush: true,
      children: <StrategistCard bare />,
    },
    {
      id: 'wire' as const,
      title: 'Market Wire',
      flush: true,
      action: <span className={styles.meta}>Official + wires</span>,
      children: <MarketWire bare />,
    },
    {
      id: 'movers' as const,
      title: 'Top Movers',
      badge: '$1B+',
      flush: true,
      action: <span className={styles.meta}>Abs day % · either way</span>,
      children: <TopMovers onPeek={openPeek} bare />,
    },
    {
      id: 'analyze' as const,
      title: 'Analyze Ticker',
      flush: true,
      children: (
        <AnalyzeCard
          ticker={analyzeTk}
          onTickerChange={setAnalyzeTk}
          runToken={runToken}
          onStart={() => setReportsKey((k) => k + 1)}
          onComplete={() => setReportsKey((k) => k + 1)}
          bare
        />
      ),
    },
    {
      id: 'health' as const,
      title: 'Desk health',
      badge: 'OK',
      children: (
        <ul className={styles.health}>
          <li>
            <span>Watchlist</span>
            <strong>{trackingRows.length} names</strong>
          </li>
          <li>
            <span>Owned</span>
            <strong>{ownedRows.length}</strong>
          </li>
          <li>
            <span>Quotes</span>
            <strong>
              {trackingRows.filter((r) => r.q.price != null).length +
                ownedRows.filter((r) => r.q.price != null).length}
              /{trackingRows.length + ownedRows.length || 0}
            </strong>
          </li>
          <li>
            <span>Saved reports</span>
            <strong>{Object.keys(wl?.reports || {}).length}</strong>
          </li>
          <li>
            <span>Morning note</span>
            <strong>{brief?.markdown ? 'Ready' : 'Idle'}</strong>
          </li>
        </ul>
      ),
    },
    {
      id: 'drawdowns' as const,
      title: 'Index drawdown analysis',
      flush: true,
      children: <IndexDrawdownCard />,
    },
    {
      id: 'research' as const,
      title: 'Research notes',
      flush: true,
      children: <ResearchNotesCard refreshKey={reportsKey} />,
    },
    {
      id: 'letters' as const,
      title: 'Account Reports',
      badge: 'Book',
      flush: true,
      children: <AccountReportsCard />,
    },
  ]

  return (
    <div className={styles.desk} data-desk-board>
      {err && <div className={styles.bannerErr}>{err}</div>}

      <DeskBoard
        title="Desk"
        meta="Watchlist, owned companies, reports, and the morning note"
        onRefresh={() => void refreshDesk()}
        refreshBusy={refreshing}
        cards={cards}
      />

      {briefTk && (
        <CompanyBrief
          key={briefTk}
          variant="overlay"
          ticker={briefTk}
          facts={deskBriefFacts(rows.find((row) => row.tk === briefTk))}
          onClose={closeBrief}
        />
      )}
      {briefShield && <div className={styles.briefShield} data-brief-shield="" aria-hidden />}
      {peekTk && (
        <StockPeek
          key={peekTk}
          ticker={peekTk}
          alreadyOnWatchlist
          filing={peekFiling}
          onClose={() => {
            setPeekTk(null)
            setPeekFiling(null)
          }}
        />
      )}
      {earningsTk && (
        <EarningsCard
          ticker={earningsTk}
          onClose={() => setEarningsTk(null)}
        />
      )}
      <SecUpdatePopup
        onOpenTicker={(tk, filing) => {
          setPeekFiling(
            filing?.url
              ? { form: filing.form, filed: filing.filed, url: filing.url }
              : null,
          )
          setPeekTk(tk)
        }}
      />
    </div>
  )
}

function deskBriefFacts(row?: { last: number | null; pct: number | null; ytd: number | null }): { label: string; value: string }[] {
  if (!row) return []
  return [
    { label: 'Last', value: row.last == null ? '' : `$${row.last.toFixed(2)}` },
    { label: 'Day', value: row.pct == null ? '' : fmtPct(row.pct, 2) },
    { label: 'YTD', value: row.ytd == null ? '' : fmtPct(row.ytd, 2) },
  ]
}
