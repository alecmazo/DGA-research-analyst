import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/Button'
import { Empty, Spinner } from '@/components/ui/Empty'
import { api } from '@/lib/api'
import styles from '../FinancialsPage.module.css'

type ForeignRow = {
  period_type?: string
  fy?: number
  fp?: string
  end?: string
  source?: string
  source_label?: string
  currency?: string
  revenue?: number | null
  net_income?: number | null
  eps?: number | null
  fcf?: number | null
}

type ForeignPack = {
  ok?: boolean
  error?: string
  ticker?: string
  entity_name?: string
  where_lines?: string[]
  banners?: string[]
  errors?: string[]
  rows?: ForeignRow[]
  stored?: number
}

function money(value: number | null | undefined, currency: string | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(Number(value))) return '—'
  const n = Number(value)
  const abs = Math.abs(n)
  const sign = n < 0 ? '−' : ''
  const body =
    abs >= 1e12 ? `${(abs / 1e12).toFixed(2)}T`
    : abs >= 1e9 ? `${(abs / 1e9).toFixed(2)}B`
    : abs >= 1e6 ? `${(abs / 1e6).toFixed(1)}M`
    : abs.toFixed(digits)
  return `${sign}${currency || ''} ${body}`.trim()
}

export function ForeignTab({
  ticker,
  onSelect,
}: {
  ticker: string
  onSelect: (tk: string) => void
}) {
  const [input, setInput] = useState(ticker)
  const [pack, setPack] = useState<ForeignPack | null>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    setInput(ticker)
  }, [ticker])

  const pull = async (raw: string) => {
    const t = raw.trim().toUpperCase()
    if (!t) return
    setLoading(true)
    setErr(null)
    onSelect(t)
    try {
      const data = await api<ForeignPack>(
        `/api/financials/${encodeURIComponent(t)}/foreign`,
        { method: 'POST' },
      )
      setPack(data)
      if (data.ok === false) setErr(data.error || `No foreign figures for ${t}`)
    } catch (e) {
      setPack(null)
      setErr(e instanceof Error ? e.message : 'Pull failed')
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className={styles.foreignPane} aria-label="Foreign financials">
      <div className={styles.dashActions}>
        <input
          className={styles.search}
          value={input}
          onChange={(e) => setInput(e.target.value.toUpperCase())}
          onKeyDown={(e) => e.key === 'Enter' && void pull(input)}
          placeholder="TSM"
          maxLength={12}
          aria-label="Foreign ticker"
        />
        <Button
          variant="primary"
          size="sm"
          onClick={() => void pull(input)}
          disabled={loading || !input.trim()}
        >
          Pull
        </Button>
      </div>
      <p className={styles.foreignLead}>
        A 20-F or 40-F annual comes from the filing. Quarters come from Yahoo.
        A name with no fresh SEC annual uses Yahoo only. The lines under the
        name say which of those this pull used.
      </p>
      {err && <div className={styles.inlineErr}>{err}</div>}
      {loading && <Spinner label={`Reading ${input || ticker} from the filing and Yahoo…`} />}
      {!loading && !pack && !err && (
        <Empty
          title="Pull a foreign name"
          sub="Type TSM, ASML, NVO, BABA, or SONY. The table fills from the 20-F and Yahoo, and the note says which source each line used."
        />
      )}
      {pack && (
        <div className={styles.card}>
          <div className={styles.entityLine}>
            <strong>{pack.entity_name || pack.ticker}</strong>
            <span className={styles.muted}>· {pack.ticker}</span>
          </div>
          <div className={styles.secMeta}>
            {(pack.where_lines || []).map((line) => (
              <div key={line}>{line}</div>
            ))}
            {(pack.banners || []).map((banner) => (
              <div key={banner} className={styles.finBanner}>{banner}</div>
            ))}
          </div>
          {pack.rows && pack.rows.length > 0 && (
            <div className={styles.tableWrap}>
              <table className={styles.table}>
                <thead>
                  <tr>
                    <th>Period</th>
                    <th>End</th>
                    <th>Where</th>
                    <th className="tabular">Revenue</th>
                    <th className="tabular">Net income</th>
                    <th className="tabular">EPS</th>
                  </tr>
                </thead>
                <tbody>
                  {pack.rows.map((row) => (
                    <tr key={`${row.period_type}-${row.end}`}>
                      <td>{row.fp || row.period_type}</td>
                      <td>{row.end}</td>
                      <td>{row.source_label || row.source}</td>
                      <td className="tabular">{money(row.revenue, row.currency)}</td>
                      <td className="tabular">{money(row.net_income, row.currency)}</td>
                      <td className="tabular">
                        {row.eps == null ? '—' : money(row.eps, row.currency, 2)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
