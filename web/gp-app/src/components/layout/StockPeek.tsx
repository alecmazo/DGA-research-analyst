import { useEffect, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { Button } from '@/components/ui/Button'
import { api } from '@/lib/api'
import { openFinancialsPage } from '@/lib/financialsNav'
import { fmtPct, fmtPx, pctClass } from '@/lib/format'
import { openReportWindow } from '@/lib/openWindows'
import styles from './StockPeek.module.css'

export type StockInfo = {
  ticker?: string
  free?: boolean
  quote?: {
    price?: number | null
    pct_change?: number | null
    prev_close?: number | null
    realized_vol?: number | null
    as_of?: string | null
    live?: boolean
  }
  meta?: {
    name?: string
    sector?: string
    industry?: string
  }
  range52w?: {
    high?: number | null
    low?: number | null
    off_high_pct?: number | null
    ytd_pct?: number | null
    ytd_status?: string | null
    ytd_label?: string | null
    one_year_pct?: number | null
  }
  derived?: {
    market_cap?: number | null
    pe?: number | null
    fcf_yield_pct?: number | null
    net_cash?: number | null
    debt_to_equity?: number | null
  }
  financials?: {
    entity_name?: string
    fy?: number | string
    revenue?: number | null
    net_income?: number | null
    ebitda?: number | null
    gross_margin?: number | null
    operating_margin?: number | null
    net_margin?: number | null
    diluted_eps?: number | null
    free_cash_flow?: number | null
  }
  saved_report?: {
    exists?: boolean
    rating?: string | null
    price_target?: number | null
    generated_at?: string | null
  }
  latest_filing?: {
    form?: string
    filed?: string
    url?: string
  }
  history?: Array<{ d?: string; c?: number | null }>
  sparkline?: Array<{ d?: string; c?: number | null }>
  street?: {
    consensus?: string | null
    ratings?: number | null
    buy?: number | null
    hold?: number | null
    sell?: number | null
    target_high?: number | null
    target_mean?: number | null
    target_low?: number | null
    target_analysts?: number | null
    last?: number | null
    actions?: Array<{
      firm?: string
      grade?: string
      action?: string
      target?: number | null
      prior_target?: number | null
      date?: string
    }>
  }
}

export type SnapshotFiling = {
  form?: string
  filed?: string
  url?: string
}

function compact(v: number | null | undefined): string | null {
  if (v == null || Number.isNaN(Number(v))) return null
  const n = Number(v)
  const abs = Math.abs(n)
  if (abs >= 1e12) return `$${(n / 1e12).toFixed(2)}T`
  if (abs >= 1e9) return `$${(n / 1e9).toFixed(2)}B`
  if (abs >= 1e6) return `$${(n / 1e6).toFixed(2)}M`
  if (abs >= 1e3) return `$${(n / 1e3).toFixed(1)}K`
  return `$${n.toFixed(0)}`
}

function signedPct(v: number | null | undefined): string | null {
  if (v == null || Number.isNaN(Number(v))) return null
  return fmtPct(v)
}

function marginPct(v: number | null | undefined): string | null {
  if (v == null || Number.isNaN(Number(v))) return null
  const n = Number(v)
  const pct = Math.abs(n) <= 1.5 ? n * 100 : n
  return `${pct.toFixed(1)}%`
}

function toneClass(v: number | null | undefined): string {
  const c = pctClass(v)
  if (c === 'pos') return styles.up
  if (c === 'neg') return styles.dn
  return ''
}

function Row({
  label,
  value,
  tone,
}: {
  label: string
  value: string | null
  tone?: number | null
}) {
  if (!value) return null
  return (
    <div className={styles.row}>
      <span className={styles.rowLbl}>{label}</span>
      <span className={`${styles.rowVal} ${tone != null ? toneClass(tone) : ''}`}>
        {value}
      </span>
    </div>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  const items = Array.isArray(children) ? children : [children]
  if (!items.some(Boolean)) return null
  return (
    <section className={styles.section}>
      <h4 className={styles.secTitle}>{title}</h4>
      <div className={styles.rows}>{children}</div>
    </section>
  )
}

function num(v: number | null | undefined): number | null {
  if (v == null || Number.isNaN(Number(v))) return null
  return Number(v)
}

function monthLabel(iso: string | undefined): string {
  if (!iso) return ''
  const d = new Date(`${iso.slice(0, 10)}T00:00:00`)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 7)
  return d.toLocaleString('en-US', { month: 'short', year: 'numeric' })
}

function shortDate(iso: string | undefined): string {
  if (!iso) return ''
  const [y, m, d] = iso.slice(0, 10).split('-')
  if (!y || !m || !d) return iso
  return `${m}/${d}/${y.slice(-2)}`
}

function RatingsDonut({
  consensus,
  ratings,
  buy,
  hold,
  sell,
}: {
  consensus: string
  ratings: number
  buy: number
  hold: number
  sell: number
}) {
  const total = Math.max(ratings, buy + hold + sell, 1)
  const r = 42
  const c = 2 * Math.PI * r
  const segs = [
    { n: buy, color: '#1aa6ad' },
    { n: hold, color: '#c5c9d1' },
    { n: sell, color: '#9b2d6a' },
  ]
  let offset = 0
  return (
    <div className={styles.donutWrap}>
      <svg className={styles.donut} viewBox="0 0 120 120" aria-hidden>
        <circle cx="60" cy="60" r={r} fill="none" stroke="#e6eaf0" strokeWidth="12" />
        {segs.map((seg) => {
          if (!seg.n) return null
          const len = (seg.n / total) * c
          const dash = `${len} ${c - len}`
          const el = (
            <circle
              key={seg.color}
              cx="60"
              cy="60"
              r={r}
              fill="none"
              stroke={seg.color}
              strokeWidth="12"
              strokeDasharray={dash}
              strokeDashoffset={-offset}
              transform="rotate(-90 60 60)"
            />
          )
          offset += len
          return el
        })}
        <text x="60" y="56" textAnchor="middle" className={styles.donutWord}>
          {consensus || '—'}
        </text>
        <text x="60" y="74" textAnchor="middle" className={styles.donutCount}>
          {ratings}
        </text>
        <text x="60" y="86" textAnchor="middle" className={styles.donutCap}>
          Ratings
        </text>
      </svg>
      <div className={styles.legend}>
        <span>
          <i style={{ background: '#1aa6ad' }} />
          {buy} Buy
        </span>
        <span>
          <i style={{ background: '#c5c9d1' }} />
          {hold} Hold
        </span>
        <span>
          <i style={{ background: '#9b2d6a' }} />
          {sell} Sell
        </span>
      </div>
    </div>
  )
}

function ForecastChart({
  history,
  last,
  high,
  mean,
  low,
}: {
  history: Array<{ d?: string; c?: number | null }>
  last: number | null
  high: number | null
  mean: number | null
  low: number | null
}) {
  const pts = history
    .map((p) => ({ d: p.d || '', c: num(p.c) }))
    .filter((p): p is { d: string; c: number } => p.c != null && p.c > 0)
  if (last != null && last > 0) {
    const lastPt = pts[pts.length - 1]
    if (!lastPt) {
      pts.push({ d: '', c: last })
    } else {
      pts[pts.length - 1] = { ...lastPt, c: last }
    }
  }
  if (pts.length < 2 && high == null && mean == null && low == null) return null

  const w = 520
  const h = 188
  const padL = 36
  const padR = 58
  const padT = 22
  const padB = 28
  const plotW = w - padL - padR
  const plotH = h - padT - padB
  const split = padL + plotW * 0.62
  const values = [
    ...pts.map((p) => p.c),
    high,
    mean,
    low,
    last,
  ].filter((v): v is number => v != null && v > 0)
  const rawMin = Math.min(...values)
  const rawMax = Math.max(...values)
  const pad = Math.max((rawMax - rawMin) * 0.12, rawMax * 0.04, 0.4)
  const yMin = Math.max(0, rawMin - pad)
  const yMax = rawMax + pad
  const ySpan = yMax - yMin || 1
  const xPast = (i: number) =>
    padL + (pts.length <= 1 ? 0 : (i / (pts.length - 1)) * (split - padL))
  const yAt = (v: number) => padT + ((yMax - v) / ySpan) * plotH
  const line = pts.map((p, i) => `${xPast(i).toFixed(1)},${yAt(p.c).toFixed(1)}`).join(' ')
  const nowX = pts.length ? xPast(pts.length - 1) : split
  const nowY = last != null ? yAt(last) : pts.length ? yAt(pts[pts.length - 1].c) : padT + plotH / 2
  const endX = padL + plotW
  const ticks = [yMax, (yMax + yMin) / 2, yMin]
  const first = pts[0]?.d
  const mid = pts[Math.floor(pts.length / 2)]?.d
  const nowLabel = pts[pts.length - 1]?.d

  const forecast = (
    value: number | null,
    color: string,
    label: string,
  ) => {
    if (value == null) return null
    const y = yAt(value)
    return (
      <g key={label}>
        <line
          x1={nowX}
          y1={nowY}
          x2={endX}
          y2={y}
          stroke={color}
          strokeWidth="1.6"
          strokeDasharray="4 3"
        />
        <text x={endX + 4} y={y + 3} className={styles.chartEnd} fill={color}>
          {label} {fmtPx(value)}
        </text>
      </g>
    )
  }

  return (
    <svg className={styles.forecast} viewBox={`0 0 ${w} ${h}`} role="img" aria-label="Past 12 months and 12 month forecast">
      <text x={padL} y="14" className={styles.chartHead}>
        Past 12 Months
      </text>
      <text x={split + 8} y="14" className={styles.chartHead}>
        12 Month Forecast
      </text>
      {ticks.map((t) => (
        <g key={t}>
          <line
            x1={padL}
            x2={endX}
            y1={yAt(t)}
            y2={yAt(t)}
            stroke="#e6eaf0"
            strokeWidth="1"
          />
          <text x={padL - 4} y={yAt(t) + 3} textAnchor="end" className={styles.chartTick}>
            {fmtPx(t, t >= 20 ? 0 : 2)}
          </text>
        </g>
      ))}
      <line x1={split} x2={split} y1={padT} y2={padT + plotH} stroke="#d5dbe3" strokeDasharray="3 3" />
      {line && (
        <polyline
          points={line}
          fill="none"
          stroke="#3b6ea5"
          strokeWidth="2"
          strokeLinejoin="round"
          strokeLinecap="round"
        />
      )}
      {pts.map((p, i) => (
        <circle key={`${p.d}-${i}`} cx={xPast(i)} cy={yAt(p.c)} r="2.4" fill="#3b6ea5" />
      ))}
      <circle cx={nowX} cy={nowY} r="3.4" fill="#0a1628" />
      {forecast(high, '#1aa6ad', 'High')}
      {forecast(mean, '#8b93a1', 'Average')}
      {forecast(low, '#9b2d6a', 'Low')}
      {first && (
        <text x={padL} y={h - 8} className={styles.chartTick}>
          {monthLabel(first)}
        </text>
      )}
      {mid && (
        <text x={(padL + split) / 2} y={h - 8} textAnchor="middle" className={styles.chartTick}>
          {monthLabel(mid)}
        </text>
      )}
      {nowLabel && (
        <text x={split} y={h - 8} textAnchor="middle" className={styles.chartTick}>
          {monthLabel(nowLabel)}
        </text>
      )}
      <text x={endX} y={h - 8} textAnchor="end" className={styles.chartTick}>
        {nowLabel
          ? monthLabel(
              `${Number(nowLabel.slice(0, 4)) + 1}${nowLabel.slice(4)}`,
            )
          : ''}
      </text>
    </svg>
  )
}

function StreetDashboard({
  name,
  street,
  history,
  last,
}: {
  name: string
  street: NonNullable<StockInfo['street']>
  history: Array<{ d?: string; c?: number | null }>
  last: number | null
}) {
  const buy = street.buy || 0
  const hold = street.hold || 0
  const sell = street.sell || 0
  const ratings = street.ratings || buy + hold + sell
  const high = num(street.target_high)
  const mean = num(street.target_mean)
  const low = num(street.target_low)
  const px = last ?? num(street.last)
  const analysts = street.target_analysts || ratings
  const upside =
    mean != null && px != null && px > 0 ? ((mean / px) - 1) * 100 : null
  const hasRatings = ratings > 0
  const hasTargets = high != null || mean != null || low != null
  if (!hasRatings && !hasTargets && history.length < 2) return null
  const move =
    upside == null
      ? ''
      : upside < 0
        ? `a ${Math.abs(upside).toFixed(2)}% change from the last price of ${fmtPx(px)}`
        : `a ${upside.toFixed(2)}% change from the last price of ${fmtPx(px)}`

  return (
    <section className={styles.street} aria-label="Analyst ratings and 12 month forecast">
      <div className={styles.streetGrid}>
        <div className={styles.streetRatings}>
          <h4 className={styles.streetTitle}>Analyst Ratings</h4>
          {hasRatings ? (
            <RatingsDonut
              consensus={street.consensus || 'Hold'}
              ratings={ratings}
              buy={buy}
              hold={hold}
              sell={sell}
            />
          ) : (
            <p className={styles.streetNote}>No Street rating counts for this name.</p>
          )}
          {hasRatings && (
            <p className={styles.streetNote}>
              Based on {ratings} analyst rating{ratings === 1 ? '' : 's'} for {name}.
            </p>
          )}
        </div>
        <div className={styles.streetForecast}>
          <h4 className={styles.streetTitle}>Stock 12 Month Forecast</h4>
          {hasTargets && (
            <p className={styles.forecastLead}>
              {mean != null && (
                <span className={styles.forecastAvg}>{fmtPx(mean)}</span>
              )}
              <span>
                {analysts
                  ? `Based on ${analysts} Wall Street analyst${analysts === 1 ? '' : 's'} offering 12 month price targets for ${name}.`
                  : `12 month price targets for ${name}.`}
                {mean != null ? ` The average price target is ${fmtPx(mean)}` : ''}
                {high != null ? ` with a high forecast of ${fmtPx(high)}` : ''}
                {low != null ? ` and a low forecast of ${fmtPx(low)}` : ''}
                {move ? `. The average price target represents ${move}` : '.'}
              </span>
            </p>
          )}
          {upside != null && (
            <p className={`${styles.forecastMove} ${toneClass(upside)}`}>
              {upside < 0 ? '▼' : '▲'} ({fmtPct(upside)} {upside < 0 ? 'Downside' : 'Upside'})
            </p>
          )}
          <ForecastChart history={history} last={px} high={high} mean={mean} low={low} />
        </div>
      </div>
      {hasTargets && (
        <div className={styles.targetRow}>
          <div>
            <span>Highest Price Target</span>
            <strong className={styles.tgtHigh}>{high != null ? fmtPx(high) : '—'}</strong>
          </div>
          <div>
            <span>Average Price Target</span>
            <strong>{mean != null ? fmtPx(mean) : '—'}</strong>
          </div>
          <div>
            <span>Lowest Price Target</span>
            <strong className={styles.tgtLow}>{low != null ? fmtPx(low) : '—'}</strong>
          </div>
        </div>
      )}
      {!!street.actions?.length && (
        <div className={styles.actionWrap}>
          <table className={styles.actionTable}>
            <thead>
              <tr>
                <th>Firm</th>
                <th>Rating</th>
                <th>Price Target</th>
                <th>Action</th>
                <th>Date</th>
              </tr>
            </thead>
            <tbody>
              {street.actions.slice(0, 6).map((row, i) => (
                <tr key={`${row.firm}-${row.date}-${i}`}>
                  <td>{row.firm}</td>
                  <td>{row.grade || '—'}</td>
                  <td>
                    {row.prior_target != null && row.prior_target > 0 && row.target != null && row.target > 0 && row.prior_target !== row.target
                      ? `${fmtPx(row.prior_target)} → ${fmtPx(row.target)}`
                      : row.target != null && row.target > 0
                        ? fmtPx(row.target)
                        : '—'}
                  </td>
                  <td>{row.action || '—'}</td>
                  <td>{shortDate(row.date)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function RangeBar({
  low,
  high,
  last,
}: {
  low?: number | null
  high?: number | null
  last?: number | null
}) {
  if (low == null || high == null || high <= low) return null
  const px = last != null && last > 0 ? last : (low + high) / 2
  const pos = Math.max(0, Math.min(1, (px - low) / (high - low)))
  return (
    <div className={styles.range}>
      <div className={styles.rangeMeta}>
        <span>{fmtPx(low)}</span>
        <span className={styles.rangeCap}>52-week range</span>
        <span>{fmtPx(high)}</span>
      </div>
      <div className={styles.rangeTrack} aria-hidden>
        <div className={styles.rangeFill} style={{ width: `${pos * 100}%` }} />
        <div className={styles.rangeDot} style={{ left: `${pos * 100}%` }} />
      </div>
    </div>
  )
}

/** Dispatch so Desk can prefill Analyze without coupling. */
export function focusAnalyzeTicker(ticker: string, autoRun = false) {
  const tk = ticker.trim().toUpperCase()
  if (!tk) return
  try {
    window.dispatchEvent(
      new CustomEvent('dga-focus-analyze', { detail: { ticker: tk, autoRun } }),
    )
  } catch {
    /* ignore */
  }
}

type Props = {
  ticker: string
  onClose: () => void
  alreadyOnWatchlist?: boolean
  /** Overnight filing that opened this snapshot, if any. */
  filing?: SnapshotFiling | null
  /** Let the page under the dim receive hover/click (Builder boards). */
  passThrough?: boolean
  /** Builder hover: keep the snapshot while the pointer is on the card. */
  onHoverEnter?: () => void
  onHoverLeave?: () => void
}

export function StockPeek({
  ticker,
  onClose,
  alreadyOnWatchlist = false,
  filing = null,
  passThrough = false,
  onHoverEnter,
  onHoverLeave,
}: Props) {
  const navigate = useNavigate()
  const tk = ticker.trim().toUpperCase()
  const [data, setData] = useState<StockInfo | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [wlBusy, setWlBusy] = useState(false)
  const [wlDone, setWlDone] = useState(alreadyOnWatchlist)

  useEffect(() => {
    let alive = true
    ;(async () => {
      setLoading(true)
      setErr(null)
      try {
        const d = await api<StockInfo>(`/api/stock-info/${encodeURIComponent(tk)}`)
        if (alive) setData(d)
      } catch (e) {
        if (alive) setErr(e instanceof Error ? e.message : 'Could not load snapshot')
      } finally {
        if (alive) setLoading(false)
      }
    })()
    return () => {
      alive = false
    }
  }, [tk])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const q = data?.quote || {}
  const m = data?.meta || {}
  const w = data?.range52w || {}
  const dv = data?.derived || {}
  const fin = data?.financials || {}
  const name = m.name || fin.entity_name || tk
  const sector = [m.sector, m.industry].filter(Boolean).join(' · ')
  const sr = data?.saved_report
  const pct = q.pct_change
  const fy = fin.fy ? `FY${String(fin.fy).slice(-2)}` : 'Operations'
  const history = (data?.history && data.history.length ? data.history : data?.sparkline) || []
  const street = data?.street

  const addWatchlist = async () => {
    setWlBusy(true)
    try {
      await api('/api/watchlist', {
        method: 'POST',
        body: JSON.stringify({ ticker: tk }),
      })
      setWlDone(true)
    } catch {
      setWlDone(false)
    } finally {
      setWlBusy(false)
    }
  }

  const runAi = () => {
    onClose()
    navigate('/desk')
    window.setTimeout(() => focusAnalyzeTicker(tk, false), 50)
  }

  const openFinancials = () => {
    onClose()
    openFinancialsPage(tk)
  }

  return (
    <div
      className={`${styles.overlay} ${passThrough ? styles.overlayPass : ''}`}
      role="dialog"
      aria-modal={!passThrough}
      aria-label={`${tk} snapshot`}
      onClick={(e) => {
        if (!passThrough && e.target === e.currentTarget) onClose()
      }}
    >
      <div
        className={styles.dialog}
        onMouseEnter={onHoverEnter}
        onMouseLeave={onHoverLeave}
      >
        <header className={styles.hero}>
          <div className={styles.heroLeft}>
            <div className={styles.tk}>{tk}</div>
            {name && name !== tk && <div className={styles.name}>{name}</div>}
            {sector && <div className={styles.sector}>{sector}</div>}
          </div>
          <div className={styles.heroRight}>
            {q.price != null && (
              <div className={styles.quote}>
                <span className={styles.px}>{fmtPx(q.price)}</span>
                {pct != null && (
                  <span className={`${styles.chg} ${toneClass(pct)}`}>{fmtPct(pct)}</span>
                )}
              </div>
            )}
            <button type="button" className={styles.closeBtn} onClick={onClose} aria-label="Close">
              ✕
            </button>
          </div>
        </header>

        <div className={styles.body}>
          {loading && <div className={styles.loading}>Loading snapshot…</div>}
          {err && !loading && <div className={styles.error}>Could not load {tk}: {err}</div>}
          {!loading && !err && data && (
            <>
              {street && (
                <StreetDashboard
                  name={name}
                  street={street}
                  history={history}
                  last={q.price ?? null}
                />
              )}
              <RangeBar low={w.low} high={w.high} last={q.price} />
              {w.off_high_pct != null && (
                <p className={styles.rangeNote}>
                  <span className={toneClass(w.off_high_pct)}>{fmtPct(w.off_high_pct)}</span>
                  {' '}from 52-week high
                </p>
              )}

              <Section title="Market">
                <Row
                  label={
                    w.ytd_status === 'ipo' || w.ytd_label === 'IPO'
                      ? 'Year to date · IPO'
                      : 'Year to date'
                  }
                  value={signedPct(w.ytd_pct)}
                  tone={w.ytd_pct}
                />
                <Row label="One year" value={signedPct(w.one_year_pct)} tone={w.one_year_pct} />
                <Row
                  label="Realized vol"
                  value={q.realized_vol != null ? `${Number(q.realized_vol).toFixed(1)}%` : null}
                />
                <Row label="Market cap" value={compact(dv.market_cap)} />
                <Row label="P/E" value={dv.pe != null ? Number(dv.pe).toFixed(1) : null} />
              </Section>

              <Section title="Capital">
                <Row
                  label="FCF yield"
                  value={
                    dv.fcf_yield_pct != null ? `${Number(dv.fcf_yield_pct).toFixed(2)}%` : null
                  }
                />
                <Row label="Net cash" value={compact(dv.net_cash)} />
                <Row
                  label="Debt / equity"
                  value={dv.debt_to_equity != null ? Number(dv.debt_to_equity).toFixed(2) : null}
                />
              </Section>

              <Section title={fy}>
                <Row label="Revenue" value={compact(fin.revenue)} />
                <Row label="Net income" value={compact(fin.net_income)} />
                <Row label="EBITDA" value={compact(fin.ebitda)} />
                <Row label="Gross margin" value={marginPct(fin.gross_margin)} />
                <Row label="Operating margin" value={marginPct(fin.operating_margin)} />
                <Row label="Net margin" value={marginPct(fin.net_margin)} />
                <Row
                  label="Diluted EPS"
                  value={fin.diluted_eps != null ? `$${Number(fin.diluted_eps).toFixed(2)}` : null}
                />
                <Row label="Free cash flow" value={compact(fin.free_cash_flow)} />
              </Section>

              {!data.quote?.price && !m.name && (
                <p className={styles.muted}>
                  No stored data for {tk} yet — the market-data store syncs on demand.
                </p>
              )}
            </>
          )}
        </div>

        <footer className={styles.foot}>
          <span className={styles.footHint}>
            {(() => {
              const link = filing?.url
                ? filing
                : data?.latest_filing?.url
                  ? data.latest_filing
                  : null
              if (!link?.url) {
                return (
                  <a
                    href={`https://www.gurufocus.com/stock/${encodeURIComponent(tk)}/summary`}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    GuruFocus
                  </a>
                )
              }
              const label = `${link.form || 'Filing'}${link.filed ? ` · ${String(link.filed).slice(0, 10)}` : ''}`
              return (
                <>
                  <a href={link.url} target="_blank" rel="noopener noreferrer">
                    {label} on EDGAR
                  </a>
                  {' · '}
                  <a
                    href={`https://www.gurufocus.com/stock/${encodeURIComponent(tk)}/summary`}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    GuruFocus
                  </a>
                </>
              )
            })()}
          </span>
          {!alreadyOnWatchlist && (
            <Button size="sm" disabled={wlBusy || wlDone} onClick={() => void addWatchlist()}>
              {wlDone ? 'On watchlist' : wlBusy ? '…' : 'Add to watchlist'}
            </Button>
          )}
          {sr?.exists && (
            <Button
              size="sm"
              onClick={() => {
                openReportWindow(tk, 'grok')
              }}
            >
              Open report{sr.rating ? ` · ${sr.rating}` : ''}
            </Button>
          )}
          <Button size="sm" onClick={openFinancials}>
            Financials
          </Button>
          <Button size="sm" variant="primary" onClick={runAi}>
            Run analysis
          </Button>
        </footer>
      </div>
    </div>
  )
}
