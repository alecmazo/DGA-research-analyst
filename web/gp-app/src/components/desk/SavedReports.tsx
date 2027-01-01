import { useCallback, useEffect, useMemo, useState, type MouseEvent } from 'react'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { api, type Quote, type SavedReport } from '@/lib/api'
import { publishQuotes, readQuote, subscribeQuoteBook } from '@/lib/quoteBook'
import { delayAfterWatchlist } from '@/lib/deskBoot'
import { fmtPct, fmtPx, pctClass, relativeTime } from '@/lib/format'
import { openReportWindow, openValuationWindow } from '@/lib/openWindows'
import styles from './deskWidgets.module.css'

/** Latest last for the local list. Batches, not one request per ticker. */
async function refreshLocalPrices(tickers: string[]) {
  const unique = [...new Set(tickers.map((tk) => tk.trim().toUpperCase()).filter(Boolean))]
  for (let i = 0; i < unique.length; i += 80) {
    const slice = unique.slice(i, i + 80)
    try {
      const book = await api<Record<string, { price?: number | null; pct_change?: number | null }>>(
        `/api/quotes?tickers=${encodeURIComponent(slice.join(','))}`,
      )
      if (book && typeof book === 'object') publishQuotes(book)
    } catch {
      /* the cover price stays until a quote arrives */
    }
  }
}

function tsMs(v?: string | null): number {
  if (!v) return 0
  const t = new Date(v).getTime()
  return !Number.isNaN(t) && t > 0 ? t : 0
}

function fmtTgt(v: number | null | undefined): string {
  if (v == null || Number.isNaN(Number(v))) return '—'
  const n = Number(v)
  return `$${n >= 100 ? n.toFixed(0) : n.toFixed(2)}`
}

/** Live last vs 12m PT; fall back to the stored report-day %. */
function liveUpside(
  pt: number | null | undefined,
  price: number | null,
  fallback?: number | null,
): number | null {
  if (pt != null && Number.isFinite(Number(pt)) && price != null && price > 0) {
    return ((Number(pt) - price) / price) * 100
  }
  if (fallback != null && Number.isFinite(Number(fallback))) return Number(fallback)
  return null
}

function freshnessMs(rep: SavedReport): number {
  return Math.max(
    tsMs(rep.generated_at),
    tsMs(rep.claude_generated_at),
    tsMs(rep.kimi_generated_at),
    tsMs(rep.deepseek_generated_at),
    tsMs(rep.astra_generated_at),
    tsMs(rep.last_attempt_at),
    tsMs(rep.report_date),
  )
}

/** Open the engine that actually just ran, not always Grok. */
function stylePill(style?: string | null): {
  label: string
  cls: string
  hint: string
} | null {
  switch (String(style || '').toLowerCase()) {
    case 'value':
      return {
        label: 'VALUE',
        cls: styles.pillStyleValue,
        hint: 'DCF undervalued — cheap on the model',
      }
    case 'growth':
      return {
        label: 'GROWTH',
        cls: styles.pillStyleGrowth,
        hint: 'Forward revenue/earnings growth; not yet cheap on DCF',
      }
    case 'garp':
      return {
        label: 'GARP',
        cls: styles.pillStyleGarp,
        hint: 'DCF cheap and growing — growth at a reasonable price',
      }
    case 'expensive':
      return {
        label: 'RICH',
        cls: styles.pillStyleRich,
        hint: 'DCF above last — rich vs the model',
      }
    case 'core':
      return {
        label: 'CORE',
        cls: styles.pillStyleCore,
        hint: 'Fair on DCF, no standout forward growth',
      }
    default:
      return null
  }
}

type Props = {
  refreshKey?: number
  onAnalyze?: (ticker: string) => void
  /** When true, omit outer Panel (Desk board supplies chrome). */
  embed?: boolean
  /** Desk lists Grok reports. The Local page lists only local reports. */
  provider?: 'grok' | 'local'
}

export function SavedReports({
  refreshKey = 0,
  onAnalyze,
  embed = false,
  provider = 'grok',
}: Props) {
  const local = provider === 'local'
  const [reports, setReports] = useState<SavedReport[]>([])
  const [quotes, setQuotes] = useState<Record<string, Quote>>({})
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState<string | null>(null)
  const [busyTk, setBusyTk] = useState<string | null>(null)
  const [sortKey, setSortKey] = useState<'recent' | 'upside'>('recent')
  const [sortDir, setSortDir] = useState<'desc' | 'asc'>('desc')
  const [frontierTickers, setFrontierTickers] = useState<Set<string> | null>(null)
  const [localOnly, setLocalOnly] = useState<SavedReport[]>([])

  const openRep = (ticker: string, model?: string) => {
    openReportWindow(ticker, local ? 'local' : 'grok', model)
  }

  const load = useCallback(async () => {
    setErr(null)
    try {
      const [list, other] = await Promise.all([
        api<SavedReport[]>(local ? '/api/local/reports' : '/api/reports'),
        api<SavedReport[]>(local ? '/api/reports' : '/api/local/reports').catch(() => [] as SavedReport[]),
      ])
      if (!Array.isArray(list)) {
        throw new Error('Saved reports did not return a list')
      }
      setReports(list)
      if (local) {
        const names = list.map((row) => (row.ticker || '').toUpperCase()).filter(Boolean)
        void refreshLocalPrices(names)
      }
      const otherRows = Array.isArray(other) ? other : []
      if (local) {
        setFrontierTickers(new Set(otherRows.map((row) => (row.ticker || '').toUpperCase()).filter(Boolean)))
        setLocalOnly([])
      } else {
        const covered = new Set(list.map((row) => (row.ticker || '').toUpperCase()).filter(Boolean))
        setFrontierTickers(covered)
        setLocalOnly(otherRows.filter((row) => row.ticker && !covered.has(row.ticker.toUpperCase())))
      }
      // Day-% comes from the shared quote clock. The local list asks for
      // those prices in batches of 80. One quote per ticker used to pin
      // the worker.
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not load reports')
    } finally {
      setLoading(false)
    }
  }, [local])

  useEffect(() => {
    if (local) {
      void load()
      return
    }
    return delayAfterWatchlist(refreshKey ? 0 : 800, () => void load())
  }, [load, refreshKey, local])

  useEffect(() => {
    const pull = () => {
      const next: Record<string, Quote> = {}
      for (const r of reports) {
        const q = readQuote(r.ticker)
        if (q && q.price != null) next[r.ticker] = q
      }
      if (Object.keys(next).length) setQuotes((prev) => ({ ...prev, ...next }))
    }
    pull()
    return subscribeQuoteBook(pull)
  }, [reports])

  const anyRunning = reports.some(
    (r) =>
      r.last_attempt_status === 'running' ||
      r.last_attempt_status === 'in_progress',
  )
  useEffect(() => {
    const ms = anyRunning ? 8000 : 60_000
    const id = window.setInterval(() => void load(), ms)
    return () => window.clearInterval(id)
  }, [load, anyRunning])

  const grokUpsideOf = useCallback(
    (rep: SavedReport): number | null => {
      const q = quotes[rep.ticker] || {}
      const price =
        q.price != null
          ? Number(q.price)
          : rep.current_price != null
            ? Number(rep.current_price)
            : null
      if (local) {
        const pt = rep.ms_price_target != null ? Number(rep.ms_price_target) : null
        return liveUpside(pt, price, null)
      }
      const grokPt =
        rep.grok_price_target != null ? Number(rep.grok_price_target) : null
      return liveUpside(grokPt, price, rep.grok_upside_pct)
    },
    [quotes],
  )

  const sorted = useMemo(
    () =>
      [...reports].sort((a, b) => {
        if (sortKey === 'upside') {
          const au = grokUpsideOf(a)
          const bu = grokUpsideOf(b)
          const aN = au == null || Number.isNaN(au)
          const bN = bu == null || Number.isNaN(bu)
          if (aN && bN) return freshnessMs(b) - freshnessMs(a)
          if (aN) return 1
          if (bN) return -1
          const d = au - bu
          return sortDir === 'desc' ? -d : d
        }
        const d = freshnessMs(b) - freshnessMs(a)
        if (d !== 0) return sortDir === 'desc' ? d : -d
        return String(a.ticker || '').localeCompare(String(b.ticker || ''))
      }),
    [reports, sortKey, sortDir, grokUpsideOf],
  )

  const clickSort = (key: 'recent' | 'upside') => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'))
      return
    }
    setSortKey(key)
    setSortDir('desc')
  }

  const remove = async (tk: string, e: MouseEvent) => {
    e.stopPropagation()
    if (!confirm(local ? `Remove the local report for ${tk}?` : `Remove saved report for ${tk}?`)) return
    setBusyTk(tk)
    try {
      await api(
        local
          ? `/api/local/reports/${encodeURIComponent(tk)}`
          : `/api/reports/${encodeURIComponent(tk)}`,
        { method: 'DELETE' },
      )
      await load()
    } catch (err) {
      setErr(err instanceof Error ? err.message : 'Delete failed')
    } finally {
      setBusyTk(null)
    }
  }

  const needsFrontier = local
    ? reports.filter((row) => frontierTickers != null && !frontierTickers.has((row.ticker || '').toUpperCase()))
    : []
  const gapRows = [...localOnly].sort((a, b) => {
    const up = (row: SavedReport) => {
      const view = (row.local_views || [])[0]
      const n = view?.upside_pct ?? row.upside_pct
      return n == null || Number.isNaN(Number(n)) ? -Infinity : Number(n)
    }
    return up(b) - up(a)
  })

  const table = (
    <>
      {!local && gapRows.length > 0 && (
        <div className={styles.frontierGap}>
          <div className={styles.frontierGapHead}>
            {gapRows.length} local {gapRows.length === 1 ? 'note has' : 'notes have'} no frontier report.
            Run a paid model on these.
          </div>
          <div className={styles.frontierGapList}>
            {gapRows.map((row) => {
              const view = (row.local_views || [])[0]
              const pt = view?.price_target ?? row.price_target
              const up = view?.upside_pct ?? row.upside_pct
              return (
                <button
                  key={row.ticker}
                  type="button"
                  className={styles.frontierChip}
                  title="No Grok, Claude, Kimi, or DeepSeek report. Open Analyze for this ticker."
                  onClick={() => onAnalyze?.(row.ticker)}
                >
                  <strong>{row.ticker}</strong>
                  {view?.rating || row.rating ? ` ${view?.rating || row.rating}` : ''}
                  {pt != null ? ` ${fmtTgt(Number(pt))}` : ''}
                  {up != null ? ` ${fmtPct(Number(up))}` : ''}
                </button>
              )
            })}
          </div>
        </div>
      )}
      {local && needsFrontier.length > 0 && (
        <p className={styles.frontierNote}>
          {needsFrontier.length} of these have no frontier report on the desk. Those are the names for a paid model.
        </p>
      )}
      <div className={styles.reportsToolbar}>
        <span className={styles.metaDim}>
          {loading ? '…' : `${sorted.length} reports`} · click opens new window
        </span>
        <Button size="sm" variant="ghost" onClick={() => void load()}>
          Refresh
        </Button>
      </div>
      {err && <div className={styles.bannerErr}>{err}</div>}
      <div className={styles.reportsScroll}>
        <table className={styles.repTable}>
          <thead>
            <tr>
              <th>
                <button
                  type="button"
                  className={`${styles.thSort} ${sortKey === 'recent' ? styles.thSortOn : ''}`}
                  title="Default: most recently run report first"
                  onClick={() => clickSort('recent')}
                >
                  Ticker
                  {sortKey === 'recent' && (
                    <span className={styles.sortMark}>{sortDir === 'desc' ? '▼' : '▲'}</span>
                  )}
                </button>
              </th>
              <th className={styles.num}>Price</th>
              <th className={styles.num}>
                <button
                  type="button"
                  className={`${styles.thSort} ${styles.thSortRight} ${sortKey === 'upside' ? styles.thSortOn : ''}`}
                  title={local ? "Sort by Morgan Stanley's 12-month target versus the live last." : 'Sort by Grok 12m upside vs live last — largest first'}
                  onClick={() => clickSort('upside')}
                >
                  {local ? 'MS 12m TGT / Upside' : 'TGT / Upside'}
                  {sortKey === 'upside' && (
                    <span className={styles.sortMark}>{sortDir === 'desc' ? '▼' : '▲'}</span>
                  )}
                </button>
              </th>
            </tr>
          </thead>
          <tbody>
            {loading && !sorted.length && (
              <tr>
                <td colSpan={3} className={styles.emptyCell}>
                  Loading saved reports…
                </td>
              </tr>
            )}
            {!loading && !sorted.length && !err && (
              <tr>
                <td colSpan={3} className={styles.emptyCell}>
                  {local
                    ? 'No local reports yet — run a ticker on this page.'
                    : 'No saved reports yet — run Analyze on a ticker.'}
                </td>
              </tr>
            )}
            {sorted.map((rep) => {
              const q = quotes[rep.ticker] || {}
              const price =
                q.price != null
                  ? Number(q.price)
                  : rep.current_price != null
                    ? Number(rep.current_price)
                    : null
              const pct =
                q.pct != null
                  ? Number(q.pct)
                  : q.pct_change != null
                    ? Number(q.pct_change)
                    : rep.pct_change != null
                      ? Number(rep.pct_change)
                      : null
              const grokPt =
                rep.grok_price_target != null ? Number(rep.grok_price_target) : null
              const claudePt =
                rep.claude_price_target != null
                  ? Number(rep.claude_price_target)
                  : null
              const astraPt =
                rep.astra_price_target != null
                  ? Number(rep.astra_price_target)
                  : null
              const grokUp = liveUpside(grokPt, price, rep.grok_upside_pct)
              const claudeUp = liveUpside(claudePt, price, rep.claude_upside_pct)
              const astraUp = liveUpside(astraPt, price, rep.astra_upside_pct)
              const engineLines = [
                grokPt != null ? { mark: 'G', cls: styles.tgtG, title: 'Grok 12m PT vs live last', pt: grokPt, up: grokUp } : null,
                claudePt != null ? { mark: 'C', cls: styles.tgtC, title: 'Claude 12m PT vs live last', pt: claudePt, up: claudeUp } : null,
                astraPt != null ? { mark: 'O', cls: styles.tgtO, title: 'GPT Astra 12m PT vs live last', pt: astraPt, up: astraUp } : null,
              ].filter((line): line is { mark: string; cls: string; title: string; pt: number; up: number | null } => line != null)
              const showEngineStack = engineLines.length > 1 || astraPt != null
              const target =
                grokPt != null
                  ? grokPt
                  : claudePt != null
                    ? claudePt
                    : astraPt != null
                      ? astraPt
                      : rep.price_target != null
                        ? Number(rep.price_target)
                        : null
              const upside = liveUpside(target, price, rep.upside_pct)
              const runMs = freshnessMs(rep)
              const runIso = runMs ? new Date(runMs).toISOString() : rep.last_attempt_at
              const failed = rep.last_attempt_status === 'failed'
              const incomplete = rep.last_attempt_status === 'incomplete'
              const running =
                rep.last_attempt_status === 'running' ||
                rep.last_attempt_status === 'in_progress'

              return (
                <tr
                  key={rep.ticker}
                  className={styles.repRow}
                  onClick={() => openRep(rep.ticker, local ? (rep.local_views || [])[0]?.model : undefined)}
                >
                    <td>
                      <div className={styles.repTkRow}>
                        {running ? (
                          <span title="Analyze in progress">⏳</span>
                        ) : incomplete ? (
                          <span
                            title={
                              rep.last_attempt_error ||
                              'Report stopped early — verdict was not written'
                            }
                          >
                            ⚠
                          </span>
                        ) : (rep.providers || []).length || grokPt != null || claudePt != null || astraPt != null ? (
                          <>
                            <span title="OK">✅</span>
                            {failed && (
                              <span
                                title={
                                  rep.last_attempt_error ||
                                  'Last refresh failed — prior report still available'
                                }
                              >
                                ⚠
                              </span>
                            )}
                          </>
                        ) : failed ? (
                          <span title={rep.last_attempt_error || 'Failed'}>❌</span>
                        ) : null}
                        <span className={styles.repTk}>{rep.ticker}</span>
                        {local && frontierTickers != null && !frontierTickers.has(rep.ticker.toUpperCase()) && (
                          <span
                            className={`${styles.pill} ${styles.pillFrontier}`}
                            title="No frontier report on the desk. Worth a paid Grok or Claude run."
                          >
                            Frontier
                          </span>
                        )}
                        {rep.gamma_url ? (
                          <a
                            href={rep.gamma_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className={`${styles.pill} ${styles.pillGamma}`}
                            title="Open the Gamma deck"
                            onClick={(e) => e.stopPropagation()}
                          >
                            Gamma
                          </a>
                        ) : null}
                        {Number(rep.grok_version_count || 0) > 0 && (
                          <span
                            className={`${styles.pill} ${styles.pillVer}`}
                            title="DGA-G runs for this ticker"
                          >
                            DGA-G v{rep.grok_version_count}
                          </span>
                        )}
                        {Number(rep.claude_version_count || 0) > 0 && (
                          <span
                            className={`${styles.pill} ${styles.pillVer}`}
                            title="DGA-C runs for this ticker"
                          >
                            DGA-C v{rep.claude_version_count}
                          </span>
                        )}
                        {rep.delta_from_prior &&
                          (rep.delta_from_prior.rating_changed ||
                            rep.delta_from_prior.pt_changed ||
                            rep.delta_from_prior.has_change) && (
                            <span
                              className={`${styles.pill} ${styles.pillDelta}`}
                              title="Changed vs prior Analyze — open report for thesis continuity"
                            >
                              Δ
                            </span>
                          )}
                        <button
                          type="button"
                          className={styles.repDel}
                          title="Remove report"
                          disabled={busyTk === rep.ticker}
                          onClick={(e) => void remove(rep.ticker, e)}
                        >
                          ×
                        </button>
                      </div>
                      <div className={styles.repPills}>
                        {(() => {
                          const st = stylePill(rep.stock_style)
                          if (!st) return null
                          return (
                            <button
                              type="button"
                              className={`${styles.pill} ${st.cls} ${styles.pillClick}`}
                              title={(rep.stock_style_note || st.hint) + ' — click for valuation bridge'}
                              onClick={(e) => {
                                e.stopPropagation()
                                openValuationWindow(rep.ticker)
                              }}
                            >
                              {st.label}
                            </button>
                          )
                        })()}
                        {onAnalyze && (
                          <button
                            type="button"
                            className={styles.pillGhost}
                            title="Re-run analyze"
                            onClick={(e) => {
                              e.stopPropagation()
                              onAnalyze(rep.ticker)
                            }}
                          >
                            ⚡
                          </button>
                        )}
                      </div>
                      <div className={styles.repDate}>{relativeTime(runIso)}</div>
                    </td>
                    <td className={styles.num}>
                      <div className={styles.numPrimary}>{fmtPx(price)}</div>
                      <div className={`tabular ${pctClass(pct)}`}>{fmtPct(pct)}</div>
                      <div
                        className={styles.dgaScore}
                        title="DGA score from the financials, the live last, and DGA Value"
                      >
                        {rep.dga_score != null && Number.isFinite(Number(rep.dga_score))
                          ? `DGA ${Math.round(Number(rep.dga_score))}`
                          : 'DGA —'}
                      </div>
                    </td>
                    <td className={styles.num}>
                      {local ? (
                        <button
                          type="button"
                          className={`${styles.tgtLine} ${styles.tgtBtn}`}
                          title={
                            rep.ms_price_target != null
                              ? `Morgan Stanley 12-month target${rep.ms_rating ? ` · ${rep.ms_rating}` : ''}${rep.ms_date ? ` · ${rep.ms_date}` : ''}`
                              : 'Morgan Stanley has no published target in the feed'
                          }
                          onClick={(e) => {
                            e.stopPropagation()
                            openRep(rep.ticker, (rep.local_views || [])[0]?.model)
                          }}
                        >
                          <div className={styles.tgtPx}>
                            <span className={`${styles.tgtMark} ${styles.tgtMs}`}>MS</span>{' '}
                            {fmtTgt(rep.ms_price_target)}
                          </div>
                          <div className={`tabular ${styles.tgtUp} ${pctClass(liveUpside(rep.ms_price_target, price, null))}`}>
                            {fmtPct(liveUpside(rep.ms_price_target, price, null))}
                          </div>
                        </button>
                      ) : showEngineStack ? (
                        <div className={styles.tgtStack}>
                          {engineLines.map((line) => (
                            <div key={line.mark} className={styles.tgtLine} title={line.title}>
                              <div className={styles.tgtPx}>
                                <span className={line.cls}>{line.mark}</span> {fmtTgt(line.pt)}
                              </div>
                              <div className={`tabular ${styles.tgtUp} ${pctClass(line.up)}`}>
                                {fmtPct(line.up)}
                              </div>
                            </div>
                          ))}
                        </div>
                      ) : (
                        <>
                          <div className={styles.numPrimary}>{fmtTgt(target)}</div>
                          <div className={`tabular ${pctClass(upside)}`}>
                            {fmtPct(upside)}
                          </div>
                        </>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
    </>
  )

  if (embed) {
    return (
      <div className={`${styles.reportsEmbed} ${local ? styles.reportsLocal : ''}`}>
        {table}
      </div>
    )
  }
  return (
    <Panel
      title="Saved Reports"
      badge={loading ? '…' : String(sorted.length)}
      flush
      className={styles.reportsPanel}
    >
      {table}
    </Panel>
  )
}
