import { useEffect, useMemo, useState } from 'react'
import { api } from '@/lib/api'
import styles from './CreditPage.module.css'

type StressRow = {
  red: string
  name: string
  doc: string
  doc_label: string
  maturity: string
  clearing_date: string
  price: string
  points_below_par: string
  price_500?: string | null
  band: 'through_500' | 'through_100' | 'inside'
}

type StressBook = {
  as_of?: string
  note?: string
  source?: string
  source_url?: string
  stale_note?: string
  standard_count?: number
  below_par?: number
  through_500?: number
  median_price?: string | null
  rows: StressRow[]
}

const BAND: Record<StressRow['band'], string> = {
  through_500: '500 coupon',
  through_100: '100 coupon',
  inside: 'Inside the coupon',
}

function points(value?: string | null) {
  if (!value) return '—'
  const number = Number(value)
  if (!Number.isFinite(number)) return value
  return number.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export function CreditStress() {
  const [book, setBook] = useState<StressBook | null>(null)
  const [err, setErr] = useState('')
  const [query, setQuery] = useState('')
  const [stressedOnly, setStressedOnly] = useState(true)

  useEffect(() => {
    let cancelled = false
    api<StressBook>('/api/credit/stress')
      .then((data) => {
        if (!cancelled) setBook(data)
      })
      .catch((error) => {
        if (!cancelled) setErr(error instanceof Error ? error.message : 'The settlement file did not load')
      })
    return () => {
      cancelled = true
    }
  }, [])

  const rows = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return (book?.rows || []).filter((row) => {
      if (stressedOnly && row.band === 'inside') return false
      if (!needle) return true
      return `${row.name} ${row.red}`.toLowerCase().includes(needle)
    })
  }, [book, query, stressedOnly])

  return (
    <div className={styles.desk}>
      <header className={styles.mast}>
        <p className={styles.kicker}>DGA Capital · Credit · Stress</p>
        <h1>Where the clearing mark is wide</h1>
        <p className={styles.mastCopy}>
          {book?.note || 'The list ranks the ICE settlement against par. Names through the 500 coupon lead.'}
        </p>
      </header>
      <div className={styles.counts}>
        <div><span>Settlement</span><strong>{book?.as_of || '—'}</strong></div>
        <div><span>Standard names</span><strong>{book?.standard_count ?? '—'}</strong></div>
        <div><span>Median price</span><strong>{points(book?.median_price)}</strong></div>
        <div><span>Below par</span><strong>{book?.below_par ?? '—'}</strong></div>
        <div><span>Through the 500 coupon</span><strong>{book?.through_500 ?? '—'}</strong></div>
      </div>
      {book?.source_url && (
        <p className={styles.meta}>
          Source <a href={book.source_url} target="_blank" rel="noreferrer">{book.source || 'ICE Clear Credit'}</a>.
          The standard contract is USD senior, 100 coupon. Par is 100.
        </p>
      )}
      {book?.stale_note && <p className={styles.warn}>{book.stale_note}</p>}
      {err && <p className={styles.err}>{err}</p>}
      <div className={styles.filters}>
        <input
          aria-label="Search stressed names"
          placeholder="Name or RED code"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <label className={styles.check}>
          <input
            type="checkbox"
            checked={stressedOnly}
            onChange={(event) => setStressedOnly(event.target.checked)}
          />
          Below par only
        </label>
        <span className={styles.meta}>{rows.length} on the screen</span>
      </div>
      <div className={styles.scroll}>
        <table className={styles.book}>
          <thead>
            <tr>
              <th>Name</th>
              <th>RED</th>
              <th>Doc</th>
              <th>100 price</th>
              <th>Points below par</th>
              <th>500 price</th>
              <th>Mark</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.red} className={row.band === 'through_500' ? styles.stressed : undefined}>
                <td>{row.name || row.red}</td>
                <td className={styles.num}>{row.red}</td>
                <td title={row.doc_label}>{row.doc}</td>
                <td className={styles.num}>{points(row.price)}</td>
                <td className={styles.num}>{points(row.points_below_par)}</td>
                <td className={styles.num}>{points(row.price_500)}</td>
                <td>{BAND[row.band]}</td>
              </tr>
            ))}
            {!rows.length && (
              <tr><td colSpan={7}>{book ? 'Nothing on this screen.' : 'Loading the settlement file.'}</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
