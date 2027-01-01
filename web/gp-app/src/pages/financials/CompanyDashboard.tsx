import { useCallback, useEffect, useRef, useState } from 'react'
import type { MouseEvent } from 'react'
import { CollapsibleCard } from '@/components/ui/CollapsibleCard'
import { Button } from '@/components/ui/Button'
import { Empty, Spinner } from '@/components/ui/Empty'
import { api, apiRetry } from '@/lib/api'
import { capitalAtReportPrice, impliedUpside } from '@/lib/coverPrice'
import { fmtPct, fmtPx, pctClass } from '@/lib/format'
import type {
  CoverageRow,
  Dashboard,
  DgaScoreExplain,
  DgaScoreExplainBlock,
  PeriodType,
} from './types'
import { HoverTip } from './HoverTip'
import { BizBlurb } from './BizBlurb'
import { LS_LAST_TICKER } from './types'
import {
  gfCap,
  gfMoney,
  gradeColor,
  notesText,
  peerList,
  peerMeta,
  sgnColor,
  verdictColor,
} from './format'
import { RankCardsView } from './RankCards'
import { SeriesPanel } from './SeriesTable'
import { FundCharts } from './FundCharts'
import { PriceChart } from './PriceChart'
import styles from '../FinancialsPage.module.css'

function dayMoveLabel(
  chg: number | null | undefined,
  pct: number | null | undefined,
): { text: string; tone: 'up' | 'down' | 'flat' } | null {
  if (chg == null || pct == null) return null
  const c = Number(chg)
  const p = Number(pct)
  if (!Number.isFinite(c) || !Number.isFinite(p)) return null
  const tone: 'up' | 'down' | 'flat' =
    p > 0 || (p === 0 && c > 0) ? 'up' : p < 0 || c < 0 ? 'down' : 'flat'
  const dollar = `${c > 0 ? '+' : ''}${c.toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`
  const pctTxt = `${p > 0 ? '+' : ''}${p.toFixed(2)}%`
  return { text: `${dollar} (${pctTxt})`, tone }
}

const SCORE_ROWS: Array<{
  name: string
  key: keyof Pick<
    DgaScoreExplain,
    'profitability' | 'growth' | 'financial_strength' | 'predictability' | 'value'
  >
}> = [
  { name: 'Profitability', key: 'profitability' },
  { name: 'Growth', key: 'growth' },
  { name: 'Fin. Strength', key: 'financial_strength' },
  { name: 'Predictability', key: 'predictability' },
  { name: 'Value', key: 'value' },
]

function ScoreTipBody({
  title,
  block,
  totalBlurb,
}: {
  title: string
  block?: DgaScoreExplainBlock | null
  totalBlurb?: string
}) {
  const w = block?.weight != null ? `${Math.round(block.weight * 100)}% weight` : ''
  const sc = block?.score == null ? '—' : String(block.score)
  return (
    <>
      <div className={styles.scoreTipTitle}>
        {title}
        {block ? ` · ${sc}/100` : ''}
        {w ? ` · ${w}` : ''}
      </div>
      {block?.blurb && <div className={styles.scoreTipBlurb}>{block.blurb}</div>}
      {(block?.parts || []).map((p, i) => (
        <div key={i} className={styles.scoreTipPart}>
          <strong>{p.name}</strong>
          {p.raw != null ? ` ${p.raw}` : ''}
          {p.score != null ? ` → ${p.score}` : ' → —'}
          {p.note ? <div className={styles.scoreTipNote}>{p.note}</div> : null}
        </div>
      ))}
      {totalBlurb && <div className={styles.scoreTipBlurb}>{totalBlurb}</div>}
    </>
  )
}

type Props = {
  ticker: string
  setTicker?: (t: string) => void
  period?: PeriodType
  setPeriod?: (p: PeriodType) => void
  coverage?: CoverageRow[]
  onViewed?: (tk: string) => void
  reloadKey?: number
  /** Read-only annual dashboard under a saved report. */
  snapshot?: boolean
  /** Narrow column beside a report. Cards stack, one per row. */
  rail?: boolean
  /** Price printed on the report. Market cap and EV follow this, not the live last. */
  reportPrice?: number | null
  /** The report's target, so the live line can show its own upside. */
  reportTarget?: number | null
}

export function CompanyDashboard({
  ticker,
  setTicker,
  period = 'annual',
  setPeriod,
  coverage = [],
  onViewed,
  reloadKey = 0,
  snapshot = false,
  rail = false,
  reportPrice = null,
  reportTarget = null,
}: Props) {
  const shownPeriod: PeriodType = snapshot ? 'annual' : period
  const [input, setInput] = useState(ticker)
  const [dash, setDash] = useState<Dashboard | null>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [refreshMsg, setRefreshMsg] = useState<string | null>(null)
  const [scoreTip, setScoreTip] = useState<{
    x: number
    y: number
    title: string
    key: 'total' | (typeof SCORE_ROWS)[number]['key']
  } | null>(null)
  const loadGen = useRef(0)
  const activeTk = useRef('')
  const activePeriod = useRef(shownPeriod)
  const forecastTries = useRef(0)
  activePeriod.current = shownPeriod

  const load = useCallback(
    async (tk: string, pt: PeriodType = shownPeriod) => {
      const t = tk.trim().toUpperCase()
      if (!t) return
      const gen = ++loadGen.current
      activeTk.current = t
      forecastTries.current = 0
      setLoading(true)
      setErr(null)
      setRefreshMsg(null)
      setTicker?.(t)
      setInput(t)
      onViewed?.(t)
      try {
        const d = await apiRetry<Dashboard>(
          `/api/financials/${encodeURIComponent(t)}/dashboard?period_type=${encodeURIComponent(pt)}`,
        )
        if (gen !== loadGen.current) return
        if (d && d.ok === false) {
          setDash(null)
          setErr(d.error || `No financials stored for ${t}`)
          return
        }
        setDash(d)
        if (!snapshot) {
          try {
            localStorage.setItem(LS_LAST_TICKER, t)
          } catch {
            /* ignore */
          }
        }
      } catch (e) {
        if (gen !== loadGen.current) return
        setDash(null)
        const message = e instanceof Error ? e.message : ''
        setErr(
          /Failed to fetch|NetworkError|Load failed/i.test(message)
            ? `The financials for ${t} did not load. The filing is in the store. Open the section again.`
            : message || 'Dashboard failed',
        )
      } finally {
        if (gen === loadGen.current) setLoading(false)
      }
    },
    [shownPeriod, setTicker, onViewed, snapshot],
  )

  // Hollow forecast bars fill after Yahoo returns. One or two quiet refetches.
  // Do not blank the dashboard that is already on screen.
  useEffect(() => {
    const tk = (dash?.ticker || '').toUpperCase()
    const waiting = !!(dash?.forecasts_pending || dash?.guidance_pending)
    if (period !== 'annual' || !waiting || !tk) return
    const cap = dash?.guidance_pending ? 6 : 2
    if (forecastTries.current >= cap) return
    const timer = window.setTimeout(() => {
      const gen = loadGen.current
      if (activeTk.current !== tk || activePeriod.current !== 'annual') return
      forecastTries.current += 1
      void (async () => {
        try {
          const d = await api<Dashboard>(
            `/api/financials/${encodeURIComponent(tk)}/dashboard?period_type=annual`,
          )
          if (loadGen.current !== gen) return
          if (activeTk.current !== tk || activePeriod.current !== 'annual') return
          if (!d || d.ok === false) return
          if ((d.ticker || '').toUpperCase() !== tk) return
          setDash(d)
        } catch {
          /* keep the painted dashboard */
        }
      })()
    }, dash?.guidance_pending ? 3000 : 2200)
    return () => window.clearTimeout(timer)
  }, [dash, period])

  // Initial restore from localStorage or soft AAPL (once).
  // A report snapshot loads only the company in that report.
  useEffect(() => {
    if (snapshot) return
    let last: string | null = null
    try {
      last = localStorage.getItem(LS_LAST_TICKER)
    } catch {
      /* ignore */
    }
    const t = (ticker || last || 'AAPL').toUpperCase()
    setInput(t)
    void load(t, period)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- mount only
  }, [])

  // External ticker changes (chip click, screen, nightly) — skip initial empty.
  // A report snapshot follows the report ticker and stays on annual.
  useEffect(() => {
    if (snapshot) {
      const t = (ticker || '').trim().toUpperCase()
      if (!t) return
      setInput(t)
      void load(t, 'annual')
      return
    }
    if (!ticker) return
    if (reloadKey === 0) return
    setInput(ticker)
    void load(ticker, period)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- driven by ticker + reloadKey
  }, [ticker, reloadKey])

  // Sheet and dashboard share `period`. Skip the mount run — the effect above
  // already loaded — then reload once when the period actually changes.
  const skipPeriodLoad = useRef(true)
  useEffect(() => {
    if (snapshot) return
    if (skipPeriodLoad.current) {
      skipPeriodLoad.current = false
      return
    }
    const t = (ticker || input).trim()
    if (t) void load(t, period)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- period only; mount load stays above
  }, [period])

  const refreshSec = async () => {
    const tk = (dash?.ticker || ticker || input).trim().toUpperCase()
    if (!tk) return
    setRefreshMsg('↻ Refreshing…')
    try {
      await api(`/api/financials/${encodeURIComponent(tk)}/refresh`, {
        method: 'POST',
      })
      setRefreshMsg('✓ Queued — reloading in 25s…')
      setTimeout(() => {
        void load(tk, period)
      }, 25000)
    } catch (e) {
      setRefreshMsg(
        `↻ Refresh failed: ${e instanceof Error ? e.message : 'error'}`,
      )
    }
  }

  const price =
    typeof dash?.price === 'number'
      ? dash.price
      : dash?.price &&
          typeof dash.price === 'object' &&
          typeof (dash.price as { last?: number }).last === 'number'
        ? (dash.price as { last: number }).last
        : null

  const km = capitalAtReportPrice(dash?.key_metrics || {}, price, reportPrice)
  const liveUpside = impliedUpside(reportTarget, price)
  const sc = dash?.dga_score || {}
  const comps = sc.components || {}
  const explain = (sc.explain || {}) as DgaScoreExplain
  const showScoreTip = (
    e: MouseEvent,
    title: string,
    key: 'total' | (typeof SCORE_ROWS)[number]['key'],
  ) => {
    setScoreTip({ x: e.clientX, y: e.clientY, title, key })
  }
  const tg = dash?.targets || {}
  const ttm = dash?.ttm || {}
  const peers = peerList(dash?.peers)
  const pMeta = peerMeta(dash?.peers)
  const anchors = dash?.valuation || []
  const maxAbs = Math.max(
    price || 0,
    ...anchors.map((a) => Math.abs(a.value || 0)),
    1,
  )
  const aColor = (k?: string) =>
    k === 'dga' ? '#eab308' : k === 'target' ? '#3b82f6' : '#64748b'
  const move = dayMoveLabel(dash?.price_change, dash?.price_change_pct)
  const moveTone =
    move?.tone === 'up'
      ? styles.dayUp
      : move?.tone === 'down'
        ? styles.dayDown
        : styles.dayFlat

  const valueCard = dash ? (
    <div className={`${styles.chartCard} ${styles.valueCard}`}>
      <div className={styles.valueHead}>
        <span className={styles.scoreKicker}>DGA VALUE™</span>
        <span className={styles.valuePx}>
          {dash.dga_value != null
            ? `$${Number(dash.dga_value).toLocaleString('en-US', {
                maximumFractionDigits: 2,
              })}`
            : '—'}
        </span>
        {dash.verdict && (
          <span
            className={styles.verdictPill}
            style={{ color: verdictColor(dash.verdict) }}
          >
            {dash.verdict}
          </span>
        )}
      </div>
      <div className={styles.anchors}>
        {anchors.length ? (
          anchors.map((a, i) => {
            const w = Math.min(100, (Math.abs(a.value || 0) / maxAbs) * 100)
            return (
              <div key={i} className={styles.anchorRow}>
                <span className={styles.anchorLbl} title={a.label}>
                  {a.label}
                </span>
                <div className={styles.anchorTrack}>
                  <div
                    className={styles.anchorFill}
                    style={{
                      width: `${w}%`,
                      background:
                        (a.value || 0) < 0 ? '#dc2626' : aColor(a.kind),
                    }}
                  />
                  {price != null && (
                    <div
                      className={styles.anchorPx}
                      style={{
                        left: `${Math.min(100, (price / maxAbs) * 100)}%`,
                      }}
                    />
                  )}
                </div>
                <span className={`${styles.anchorVal} tabular`}>
                  $
                  {Number(a.value).toLocaleString('en-US', {
                    maximumFractionDigits: 2,
                  })}
                </span>
              </div>
            )
          })
        ) : (
          <span className={styles.mutedSm}>
            No valuation anchors (need a saved report + financials).
          </span>
        )}
      </div>
      {price != null && (
        <div className={styles.mutedSm}>
          ┆ dashed line = current price ({fmtPx(price)})
        </div>
      )}
    </div>
  ) : null

  const action = (
    <div className={styles.dashActions}>
      <input
        className={styles.search}
        list="fin-dash-list"
        value={input}
        onChange={(e) => setInput(e.target.value.toUpperCase())}
        onKeyDown={(e) => e.key === 'Enter' && void load(input, period)}
        placeholder="Ticker…"
        maxLength={8}
      />
      <datalist id="fin-dash-list">
        {coverage.map((c) => (
          <option key={c.ticker} value={c.ticker || ''}>
            {c.entity_name || ''}
          </option>
        ))}
      </datalist>
      <div className={styles.seg}>
        <button
          type="button"
          className={period === 'annual' ? styles.segOn : styles.segBtn}
          onClick={() => setPeriod?.('annual')}
        >
          Annual
        </button>
        <button
          type="button"
          className={period === 'quarter' ? styles.segOn : styles.segBtn}
          onClick={() => setPeriod?.('quarter')}
        >
          Quarterly
        </button>
      </div>
      <Button
        variant="primary"
        size="sm"
        onClick={() => void load(input, period)}
        disabled={loading || !input.trim()}
      >
        View ▶
      </Button>
    </div>
  )

  const dashboard = (
    <>
      {err && <div className={styles.inlineErr}>{err}</div>}
      {loading && !dash && <Spinner label={`Loading ${ticker || input}…`} />}
      {loading && dash && (
        <div className={styles.loadingNote}>Loading {ticker || input}…</div>
      )}

      {!loading && !dash && !err && (
        <Empty
          title="Enter a ticker"
          sub="Type a name (e.g. MSFT) and hit View — peer comps, rank cards, DGA Score & Value from the SEC store."
        />
      )}

      {dash && (
        <>
          <div className={styles.headGrid}>
            {/* Identity + key metrics */}
            <div className={styles.card}>
              <div className={styles.entityLine}>
                <strong>{dash.entity_name || dash.ticker}</strong>
                <span className={styles.muted}>· {dash.ticker || ticker}</span>
              </div>
              {(dash.sector || dash.industry) && (
                <div className={styles.sectorLine}>
                  {[dash.sector, dash.industry].filter(Boolean).join(' · ')}
                </div>
              )}
              <BizBlurb text={dash.business_summary} />
              <div className={styles.priceBig}>
                <span>{price != null ? fmtPx(price) : '—'}</span>
                {move && (
                  <span className={`${styles.dayMove} ${styles.dayMovePrice} ${moveTone}`}>
                    {move.text}
                  </span>
                )}
                {dash.rating && (
                  <span className={styles.ratingPill}>
                    {String(dash.rating).toUpperCase()}
                  </span>
                )}
                {liveUpside != null && (
                  <span className={`${styles.dayMove} ${pctClass(liveUpside) || ''}`}>
                    Live upside {fmtPct(liveUpside)}
                  </span>
                )}
              </div>
              <div className={styles.kmGrid}>
                <Km
                  lbl={`P/E${km.pe_basis ? ` (${km.pe_basis})` : ''}`}
                  val={km.pe != null ? Number(km.pe).toFixed(2) : '—'}
                />
                <Km lbl="Market Cap" val={gfCap(km.market_cap)} />
                <Km
                  lbl="EV / EBITDA"
                  val={
                    km.ev_ebitda != null
                      ? `${Number(km.ev_ebitda).toFixed(2)}×`
                      : '—'
                  }
                />
                <Km lbl="Enterprise V" val={gfCap(km.enterprise_value)} />
                <Km
                  lbl="P/B"
                  val={km.pb != null ? Number(km.pb).toFixed(2) : '—'}
                />
                <Km
                  lbl="FCF Yield"
                  val={
                    km.fcf_yield_pct != null
                      ? `${Number(km.fcf_yield_pct).toFixed(1)}%`
                      : '—'
                  }
                />
                <Km
                  lbl="Rev YoY"
                  val={
                    km.rev_yoy_pct != null
                      ? `${km.rev_yoy_pct >= 0 ? '+' : ''}${Number(km.rev_yoy_pct).toFixed(1)}%`
                      : '—'
                  }
                  col={sgnColor(km.rev_yoy_pct)}
                />
                <Km
                  lbl="ROIC"
                  val={
                    km.roic_pct != null
                      ? `${Number(km.roic_pct).toFixed(1)}%`
                      : '—'
                  }
                />
              </div>
              <div className={styles.targetsLine}>
                Targets — Grok: {tg.grok != null ? `$${tg.grok}` : '—'} · Claude:{' '}
                {tg.claude != null ? `$${tg.claude}` : '—'} · Astra:{' '}
                {tg.astra != null ? `$${tg.astra}` : '—'} · Local:{' '}
                {tg.local != null ? `$${tg.local}` : '—'}
                {tg.as_of && (
                  <>
                    <br />
                    as of {String(tg.as_of).slice(0, 10)}
                  </>
                )}
              </div>
              <div className={styles.secMeta}>
                {dash.provenance?.label || 'SEC 10-K/10-Q XBRL store'} · {dash.period_type || period} · zero
                LLM tokens
                {dash.provenance?.adr_ratio ? (
                  <>
                    <br />
                    1 ADS = {Number(dash.provenance.adr_ratio)} shares
                  </>
                ) : null}
                {(dash.provenance?.banners || []).map((banner) => (
                  <div key={banner} className={styles.finBanner}>{banner}</div>
                ))}
                {dash.latest_period?.period_end && (
                  <>
                    <br />
                    Latest period in store:{' '}
                    <strong>
                      {dash.latest_period.fp
                        ? `${dash.latest_period.fp} · `
                        : ''}
                      {String(dash.latest_period.period_end).slice(0, 10)}
                    </strong>
                  </>
                )}{' '}
                {!snapshot && (
                  <>
                    {' '}
                    ·{' '}
                    <button
                      type="button"
                      className={styles.linkBtn}
                      onClick={() => void refreshSec()}
                    >
                      {refreshMsg || '↻ Refresh from SEC'}
                    </button>
                  </>
                )}
              </div>
              {dash.earnings_8k_pending_10q?.filed && (
                <div className={styles.pendingBanner}>
                  <strong>Earnings 8-K</strong> filed{' '}
                  {String(dash.earnings_8k_pending_10q.filed).slice(0, 10)}{' '}
                  (Item 2.02). Full 10-Q XBRL is not in the store yet — numbers
                  stay at the last 10-Q until EDGAR posts the filing.
                </div>
              )}
            </div>

            {/* DGA Score */}
            <div className={styles.card}>
              <div className={styles.scoreKicker}>DGA SCORE™</div>
              <div
                className={styles.scoreBig}
                style={{ color: gradeColor(sc.total), cursor: 'help' }}
                onMouseEnter={(e) => showScoreTip(e, 'DGA Score', 'total')}
                onMouseMove={(e) => showScoreTip(e, 'DGA Score', 'total')}
                onMouseLeave={() => setScoreTip(null)}
              >
                {sc.total == null ? '—' : sc.total}
                <span className={styles.scoreOf}> /100</span>
              </div>
              {SCORE_ROWS.map(({ name, key }) => {
                const v = comps[key]
                return (
                  <div
                    key={name}
                    className={styles.compRow}
                    onMouseEnter={(e) => showScoreTip(e, name, key)}
                    onMouseMove={(e) => showScoreTip(e, name, key)}
                    onMouseLeave={() => setScoreTip(null)}
                  >
                    <span className={styles.compName}>{name}</span>
                    <div className={styles.compTrack}>
                      <div
                        className={styles.compFill}
                        style={{
                          width: `${v == null ? 0 : v}%`,
                          background: gradeColor(v),
                        }}
                      />
                    </div>
                    <span
                      className={styles.compVal}
                      style={{ color: gradeColor(v) }}
                    >
                      {v == null ? '—' : v}
                    </span>
                  </div>
                )
              })}
              <div className={styles.mutedSm}>
                30% profit · 25% growth · 20% strength · 15% pred · 10% value · hover a bar for the math
              </div>
              {scoreTip && (
                <HoverTip x={scoreTip.x} y={scoreTip.y} className={styles.scoreTip}>
                  {scoreTip.key === 'total' ? (
                    <ScoreTipBody title="DGA Score" totalBlurb={explain.total_blurb} />
                  ) : (
                    <ScoreTipBody
                      title={scoreTip.title}
                      block={explain[scoreTip.key]}
                    />
                  )}
                </HoverTip>
              )}
            </div>

            {(dash.ticker || ticker) && (
              <div className={styles.priceStack}>
                <PriceChart ticker={dash.ticker || ticker} compact />
              </div>
            )}
          </div>

          {/* TTM */}
          {ttm.periods != null && (
            <div className={styles.ttmStrip}>
              <div className={styles.ttmHead}>
                TTM SNAPSHOT · last {ttm.periods} quarters
                {ttm.period_end
                  ? ` through ${String(ttm.period_end).slice(0, 10)}`
                  : ''}
              </div>
              <div className={styles.ttmGrid}>
                <Ttm
                  lbl="Revenue"
                  val={
                    ttm.revenue != null ? `$${gfMoney(ttm.revenue)}` : '—'
                  }
                />
                <Ttm
                  lbl="EBITDA"
                  val={ttm.ebitda != null ? `$${gfMoney(ttm.ebitda)}` : '—'}
                />
                <Ttm
                  lbl="Net Income"
                  val={
                    ttm.net_income != null
                      ? `$${gfMoney(ttm.net_income)}`
                      : '—'
                  }
                />
                <Ttm
                  lbl="FCF"
                  val={
                    ttm.free_cash_flow != null
                      ? `$${gfMoney(ttm.free_cash_flow)}`
                      : '—'
                  }
                />
                <Ttm
                  lbl="EPS"
                  val={
                    ttm.eps != null ? `$${Number(ttm.eps).toFixed(2)}` : '—'
                  }
                />
                <Ttm
                  lbl="Net Margin"
                  val={
                    ttm.net_margin != null
                      ? `${(Number(ttm.net_margin) * 100).toFixed(1)}%`
                      : '—'
                  }
                />
                <Ttm
                  lbl="FCF Margin"
                  val={
                    ttm.fcf_margin != null
                      ? `${(Number(ttm.fcf_margin) * 100).toFixed(1)}%`
                      : '—'
                  }
                />
              </div>
            </div>
          )}

          {/* Pre-React multi-card fundamentals charts */}
          {Array.isArray(dash.series) && dash.series.length > 0 ? (
            <>
              <FundCharts
                series={dash.series}
                nextEarningsDate={dash.next_earnings_date}
                trailing={valueCard}
                layout={rail ? 'stack' : 'grid'}
              />
              {typeof dash.notes === 'object' &&
                dash.notes &&
                !Array.isArray(dash.notes) &&
                dash.notes.debt && (
                <p className={styles.help} style={{ marginTop: 4 }}>
                  {dash.notes.debt}
                </p>
              )}
            </>
          ) : (
            valueCard && <div className={styles.chartGrid}>{valueCard}</div>
          )}

          {/* Compact series table under charts */}
          {Array.isArray(dash.series) && dash.series.length > 0 && (
            <SeriesPanel series={dash.series} ticker={dash.ticker} />
          )}

          {/* Peers */}
          {peers.length > 0 && (
            <div className={styles.card}>
              <div className={styles.peersHead}>
                <span className={styles.peersTitle}>Comparable companies</span>
                <span className={styles.mutedSm}>
                  {[pMeta.industry || pMeta.group_id, pMeta.sector]
                    .filter(Boolean)
                    .join(' · ') || 'covered names'}
                </span>
              </div>
              <div className={styles.tableWrap}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      <th>Ticker</th>
                      <th className="tabular">Price</th>
                      <th className="tabular">Mkt Cap</th>
                      <th className="tabular">P/E</th>
                      <th className="tabular">EV/EBITDA</th>
                      <th className="tabular">Net Mgn</th>
                      <th className="tabular">Rev YoY</th>
                    </tr>
                  </thead>
                  <tbody>
                    {peers.map((p, i) => (
                      <tr
                        key={p.ticker || i}
                        className={p.is_subject ? styles.subject : undefined}
                        onClick={() => {
                          if (snapshot || !p.ticker || p.is_subject) return
                          void load(p.ticker, shownPeriod)
                        }}
                        style={{
                          cursor:
                            !snapshot && p.ticker && !p.is_subject
                              ? 'pointer'
                              : undefined,
                        }}
                      >
                        <td>
                          <span className={styles.tkSm}>{p.ticker || '—'}</span>
                          {p.name && p.name !== p.ticker && (
                            <span className={styles.peerName}>
                              {String(p.name).slice(0, 36)}
                            </span>
                          )}
                        </td>
                        <td className="tabular">
                          {p.price != null ? fmtPx(p.price) : '—'}
                        </td>
                        <td className="tabular">{gfCap(p.market_cap)}</td>
                        <td
                          className="tabular"
                          style={
                            p.pe_nm
                              ? { color: 'var(--text-tertiary)' }
                              : undefined
                          }
                        >
                          {p.pe != null
                            ? `${Number(p.pe).toFixed(1)}×`
                            : p.pe_nm
                              ? 'n/m'
                              : '—'}
                        </td>
                        <td className="tabular">
                          {p.ev_ebitda != null
                            ? `${Number(p.ev_ebitda).toFixed(1)}×`
                            : '—'}
                        </td>
                        <td className="tabular">
                          {p.net_margin_pct != null
                            ? `${Number(p.net_margin_pct).toFixed(1)}%`
                            : '—'}
                        </td>
                        <td
                          className="tabular"
                          style={{ color: sgnColor(p.rev_yoy_pct) }}
                        >
                          {p.rev_yoy_pct != null
                            ? `${p.rev_yoy_pct >= 0 ? '+' : ''}${Number(p.rev_yoy_pct).toFixed(1)}%`
                            : '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className={styles.mutedSm}>
                {pMeta.note ||
                  'Sell-side style: same industry / business model + similar market-cap band.'}
                {snapshot ? '' : ' Click a ticker to load its dashboard.'}
              </div>
            </div>
          )}

          {/* Rank cards */}
          <RankCardsView
            rc={dash.rank_cards}
            metricHistory={dash.metric_history}
          />

          {/* Notes */}
          {notesText(dash.notes) && (
            <div className={styles.notesBlock}>
              <strong>Methodology</strong> · {notesText(dash.notes)}
            </div>
          )}
        </>
      )}
    </>
  )

  if (rail) return <div className={styles.rail}>{dashboard}</div>

  return (
    <CollapsibleCard
      id={snapshot ? 'fin-dash-snapshot' : 'fin-dash-panel'}
      title="📊 Company Dashboard"
      badge={snapshot ? 'Annual' : undefined}
      action={snapshot ? undefined : action}
      defaultOpen
      compact
    >
      {dashboard}
    </CollapsibleCard>
  )
}

function Km({
  lbl,
  val,
  col,
}: {
  lbl: string
  val: string
  col?: string
}) {
  return (
    <div className={styles.kmCell}>
      <span className={styles.kmLbl}>{lbl}</span>
      <span className={`${styles.kmVal} tabular`} style={col ? { color: col } : undefined}>
        {val}
      </span>
    </div>
  )
}

function Ttm({ lbl, val }: { lbl: string; val: string }) {
  return (
    <div className={styles.ttmCell}>
      <div className={styles.ttmLbl}>{lbl}</div>
      <div className={`${styles.ttmVal} tabular`}>{val}</div>
    </div>
  )
}
