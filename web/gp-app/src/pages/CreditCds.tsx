import { useEffect, useMemo, useState } from 'react'
import { api } from '@/lib/api'
import styles from './CreditPage.module.css'

type CdsRow = {
  instrument: string
  red: string
  name: string
  tier_label: string
  currency: string
  doc: string
  doc_label: string
  coupon: string
  maturity: string
  price: string
  clearing_date: string
  source_name?: string
  live_spread_bp?: string | null
  live_source?: string | null
}

type LiveSnap = {
  source: string
  spread_bp?: string | null
  price?: string | null
  as_of?: string
  note?: string
}

type CdsDetail = {
  name: string
  red: string
  note?: string
  focus: CdsRow
  contracts: CdsRow[]
  history: { clearing_date: string; price: string }[]
  stats: {
    last?: string | null
    last_on?: string | null
    change?: string | null
    high?: string | null
    low?: string | null
    high_on?: string | null
    low_on?: string | null
    days?: number
  }
  live?: LiveSnap | null
}

type CdsBook = {
  as_of?: string
  note?: string
  source?: string
  source_url?: string
  stale_note?: string
  rows: CdsRow[]
}

const LIVE_LABEL: Record<string, string> = {
  bloomberg_cman: 'Bloomberg CMAN',
  ice_data: 'ICE Data',
  sp_global: 'S&P Global CDS',
}

function points(value?: string | null) {
  if (!value) return '—'
  const number = Number(value)
  if (!Number.isFinite(number)) return value
  return number.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })
}

function signed(value?: string | null) {
  if (!value) return '—'
  const number = Number(value)
  if (!Number.isFinite(number)) return value
  const text = points(value)
  return number > 0 ? `+${text}` : text
}

function SettlementChart({ history }: { history: { clearing_date: string; price: string }[] }) {
  const values = history.map((row) => Number(row.price)).filter((value) => Number.isFinite(value))
  if (!values.length) {
    return <p className={styles.meta}>No settlement has been saved for this contract.</p>
  }
  const min = Math.min(...values)
  const max = Math.max(...values)
  const span = max - min || 1
  const width = 720
  const height = 240
  const coords = values.map((value, index) => {
    const x = values.length === 1 ? width / 2 : 16 + (index / (values.length - 1)) * (width - 32)
    const y = 18 + (1 - (value - min) / span) * (height - 42)
    return [x, y] as const
  })
  const line = coords.map(([x, y], index) => `${index ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ')
  const last = coords[coords.length - 1]
  return (
    <svg className={styles.chart} viewBox={`0 0 ${width} ${height}`} role="img" aria-label="ICE settlement price">
      <line x1="16" y1={height - 24} x2={width - 16} y2={height - 24} className={styles.axis} />
      {values.length > 1 && <path d={line} className={styles.line} />}
      <circle cx={last[0]} cy={last[1]} r="3.5" className={styles.dot} />
      <text x="16" y="14" className={styles.chartText}>{history[0].clearing_date}</text>
      <text x={width - 16} y="14" textAnchor="end" className={styles.chartText}>{history[history.length - 1].clearing_date}</text>
      <text x={width - 16} y={height - 8} textAnchor="end" className={styles.chartText}>{points(history[history.length - 1].price)}</text>
    </svg>
  )
}

export function CreditCds() {
  const [book, setBook] = useState<CdsBook | null>(null)
  const [err, setErr] = useState('')
  const [query, setQuery] = useState('')
  const [scope, setScope] = useState<'run' | 'all'>('run')
  const [selected, setSelected] = useState('')
  const [detail, setDetail] = useState<CdsDetail | null>(null)

  useEffect(() => {
    let cancelled = false
    setErr('')
    const path = scope === 'all' ? '/api/credit/cds?scope=all' : '/api/credit/cds'
    api<CdsBook>(path)
      .then((data) => {
        if (!cancelled) setBook(data)
      })
      .catch((error) => {
        if (!cancelled) setErr(error instanceof Error ? error.message : 'ICE settlement did not load')
      })
    return () => {
      cancelled = true
    }
  }, [scope])

  useEffect(() => {
    if (!selected) {
      setDetail(null)
      return
    }
    let cancelled = false
    api<CdsDetail>(`/api/credit/cds/${encodeURIComponent(selected)}`)
      .then((data) => {
        if (!cancelled) setDetail(data)
      })
      .catch((error) => {
        if (!cancelled) setErr(error instanceof Error ? error.message : 'That contract did not load')
      })
    return () => {
      cancelled = true
    }
  }, [selected])

  const rows = useMemo(() => {
    const needle = query.trim().toLowerCase()
    const list = book?.rows || []
    if (!needle) return list
    return list.filter((row) => `${row.name} ${row.red}`.toLowerCase().includes(needle))
  }, [book, query])

  const focus = detail?.focus
  const live = detail?.live

  return (
    <div className={styles.desk}>
      <header className={styles.mast}>
        <p className={styles.kicker}>DGA Capital · Credit · CDS</p>
        <h1>Credit default swaps</h1>
        <p className={styles.mastCopy}>
          {book?.note || 'The board shows the official end-of-day settlement. A live spread stays blank until a licensed feed is connected.'}
        </p>
      </header>
      {book?.source_url && (
        <p className={styles.meta}>
          Source <a href={book.source_url} target="_blank" rel="noreferrer">{book.source || 'ICE Clear Credit'}</a>
          {book.as_of ? ` · settlement day ${book.as_of}` : ''}.
          The on-the-run row is the USD senior 100-coupon contract. Other coupons are on the name.
        </p>
      )}
      {book?.stale_note && <p className={styles.warn}>{book.stale_note}</p>}
      {err && <p className={styles.err}>{err}</p>}
      <div className={styles.filters}>
        <input
          aria-label="Search CDS names"
          placeholder="Name or RED code"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <label className={styles.check}>
          <input
            type="checkbox"
            checked={scope === 'all'}
            onChange={(event) => setScope(event.target.checked ? 'all' : 'run')}
          />
          Every cleared contract
        </label>
        <span className={styles.meta}>{rows.length} contracts</span>
      </div>
      <div className={styles.cdsSplit}>
        <div className={styles.scroll}>
          <table className={`${styles.book} ${styles.cdsBook}`}>
            <thead>
              <tr>
                <th>Name</th>
                <th>RED</th>
                <th>Tier</th>
                <th>Ccy</th>
                <th>Doc</th>
                <th>Coupon</th>
                <th>Maturity</th>
                <th>Settlement</th>
                <th>Live spread</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.instrument} className={selected === row.red ? styles.picked : undefined}>
                  <td>
                    <button type="button" className={styles.nameBtn} onClick={() => setSelected(row.red)}>
                      {row.name || row.red}
                    </button>
                  </td>
                  <td className={styles.num}>{row.red}</td>
                  <td>{row.tier_label}</td>
                  <td>{row.currency}</td>
                  <td>{row.doc}</td>
                  <td className={styles.num}>{row.coupon}</td>
                  <td className={styles.num}>{row.maturity}</td>
                  <td className={styles.num}>{points(row.price)}</td>
                  <td className={styles.num}>
                    {row.live_spread_bp
                      ? `${points(row.live_spread_bp)} bp`
                      : '—'}
                  </td>
                </tr>
              ))}
              {!rows.length && (
                <tr>
                  <td colSpan={9}>{book ? 'No contract matches.' : 'Loading the settlement file.'}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        <aside className={styles.cdsCard}>
          {!focus && <p className={styles.meta}>Open a name. The chart is the saved settlement price, not a CMAN history.</p>}
          {focus && (
            <>
              <p className={styles.kicker}>{detail?.red} · {focus.tier_label} · {focus.currency} · {focus.doc}</p>
              <h2>{detail?.name}</h2>
              <p className={styles.quote}>{points(focus.price)}</p>
              <p className={styles.meta}>
                ICE settlement price, {focus.clearing_date}. Coupon {focus.coupon}. Matures {focus.maturity}. {focus.doc_label}.
              </p>
              <ul className={styles.stats}>
                <li><span>Change</span><strong>{signed(detail?.stats?.change)}</strong></li>
                <li><span>High</span><strong>{points(detail?.stats?.high)}{detail?.stats?.high_on ? ` · ${detail.stats.high_on}` : ''}</strong></li>
                <li><span>Low</span><strong>{points(detail?.stats?.low)}{detail?.stats?.low_on ? ` · ${detail.stats.low_on}` : ''}</strong></li>
              </ul>
              <p className={styles.meta}>
                High and low are across {detail?.stats?.days || 0} saved settlement day{(detail?.stats?.days || 0) === 1 ? '' : 's'}.
                They are not the terminal’s twenty-year range.
              </p>
              <SettlementChart history={detail?.history || []} />
              <p className={styles.meta}>
                {live
                  ? `Live ${LIVE_LABEL[live.source] || live.source}${live.spread_bp ? ` ${points(live.spread_bp)} bp` : ''}${live.price ? `, price ${points(live.price)}` : ''}${live.as_of ? `, ${live.as_of}` : ''}. This is a posted snap, separate from the settlement.`
                  : 'Live spread is not connected. Bloomberg CMAN, ICE Data, and S&P Global CDS Live are the feeds that carry one. This page does not estimate it from the settlement price.'}
              </p>
              {(detail?.contracts || []).length > 1 && (
                <table className={styles.book}>
                  <thead>
                    <tr><th>Coupon</th><th>Doc</th><th>Maturity</th><th>Settlement</th></tr>
                  </thead>
                  <tbody>
                    {detail?.contracts.map((row) => (
                      <tr key={row.instrument}>
                        <td className={styles.num}>{row.coupon}</td>
                        <td>{row.doc}</td>
                        <td className={styles.num}>{row.maturity}</td>
                        <td className={styles.num}>{points(row.price)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          )}
        </aside>
      </div>
    </div>
  )
}
