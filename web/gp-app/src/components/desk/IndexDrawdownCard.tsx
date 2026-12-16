import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Button } from '@/components/ui/Button'
import { api } from '@/lib/api'
import {
  kickIndexDrawdownRefresh,
  subscribeIndexDrawdownPoll,
  type DrawdownIndex,
  type DrawdownLatest,
  type DrawdownName,
  type DrawdownStatus,
} from '@/lib/indexDrawdowns'
import styles from './IndexDrawdownCard.module.css'

const INDEX_ORDER = ['sp500', 'ndx', 'dji', 'rut'] as const
type IndexId = (typeof INDEX_ORDER)[number]

const INDEX_LABEL: Record<IndexId, string> = {
  sp500: 'S&P 500',
  ndx: 'Nasdaq-100',
  dji: 'Dow 30',
  rut: 'Russell 2000',
}

const PAGE = 50
const POLL_MS = 3000

type SortKey = keyof DrawdownName
type SortDir = 'asc' | 'desc'

const SORT_COLS: { key: SortKey; label: string; num?: boolean }[] = [
  { key: 'ticker', label: 'Ticker' },
  { key: 'company', label: 'Company' },
  { key: 'sector', label: 'Sector' },
  { key: 'pct_off', label: '% off', num: true },
  { key: 'high_date', label: 'High date' },
  { key: 'close', label: 'Close', num: true },
  { key: 'high_close', label: 'High close', num: true },
]

function fmtOff(v: number | null | undefined, digits = 1): string {
  if (v == null || Number.isNaN(Number(v))) return '—'
  return `${Number(v).toFixed(digits)}%`
}

function fmtPx(v: number | null | undefined): string {
  if (v == null || Number.isNaN(Number(v))) return '—'
  return Number(v).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
}

function sleep(ms: number) {
  return new Promise((r) => window.setTimeout(r, ms))
}

export function IndexDrawdownCard() {
  const [index, setIndex] = useState<IndexId>('sp500')
  const [latest, setLatest] = useState<DrawdownLatest | null>(null)
  const [status, setStatus] = useState<DrawdownStatus | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [sortKey, setSortKey] = useState<SortKey>('pct_off')
  const [sortDir, setSortDir] = useState<SortDir>('desc')
  const [page, setPage] = useState(0)
  const polling = useRef(false)
  const alive = useRef(true)

  const loadLatest = useCallback(async () => {
    const data = await api<DrawdownLatest>('/api/index-drawdowns/latest')
    if (alive.current) setLatest(data)
    return data
  }, [])

  const loadStatus = useCallback(async () => {
    const st = await api<DrawdownStatus>('/api/index-drawdowns/status')
    if (alive.current) setStatus(st)
    return st
  }, [])

  const pollUntilIdle = useCallback(async () => {
    if (polling.current) return
    polling.current = true
    try {
      for (let i = 0; i < 800; i += 1) {
        const st = await loadStatus()
        if (!st.running) {
          await loadLatest()
          if (st.error && alive.current) setErr(st.error)
          else if (alive.current) setErr(null)
          return
        }
        await sleep(POLL_MS)
        if (!alive.current) return
      }
    } catch (e) {
      if (alive.current) setErr(e instanceof Error ? e.message : 'Status poll failed')
    } finally {
      polling.current = false
    }
  }, [loadLatest, loadStatus])

  useEffect(() => {
    alive.current = true
    void (async () => {
      try {
        await Promise.all([loadLatest(), loadStatus()]).then(([, st]) => {
          if (st.running) void pollUntilIdle()
        })
      } catch (e) {
        if (alive.current) setErr(e instanceof Error ? e.message : 'Could not load drawdowns')
      }
    })()
    const unsub = subscribeIndexDrawdownPoll(() => {
      void pollUntilIdle()
    })
    return () => {
      alive.current = false
      unsub()
    }
  }, [loadLatest, loadStatus, pollUntilIdle])

  const selected: DrawdownIndex | undefined = latest?.indexes?.[index]
  const computing = !!status?.running
  const asOf =
    selected?.as_of ||
    status?.as_of?.[index] ||
    latest?.as_of?.[index] ||
    null

  const names = selected?.names_20_60 || []
  const sorted = useMemo(() => {
    const copy = [...names]
    copy.sort((a, b) => {
      const av = a[sortKey]
      const bv = b[sortKey]
      let d = 0
      if (typeof av === 'number' && typeof bv === 'number') d = av - bv
      else d = String(av ?? '').localeCompare(String(bv ?? ''), undefined, { numeric: true })
      return sortDir === 'desc' ? -d : d
    })
    return copy
  }, [names, sortKey, sortDir])

  const pages = Math.max(1, Math.ceil(sorted.length / PAGE))
  const safePage = Math.min(page, pages - 1)
  const slice = sorted.slice(safePage * PAGE, safePage * PAGE + PAGE)

  useEffect(() => {
    setPage(0)
  }, [index, sortKey, sortDir, names.length])

  const clickSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'))
      return
    }
    setSortKey(key)
    setSortDir(key === 'ticker' || key === 'company' || key === 'sector' || key === 'high_date' ? 'asc' : 'desc')
  }

  const onRefresh = () => {
    void kickIndexDrawdownRefresh()
  }

  const empty = !latest || latest.exists === false

  return (
    <div className={styles.wrap}>
      <div className={styles.toolbar}>
        <div className={styles.switcher} role="tablist" aria-label="Index">
          {INDEX_ORDER.map((id) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={index === id}
              className={`${styles.idxBtn} ${index === id ? styles.idxOn : ''}`}
              onClick={() => setIndex(id)}
            >
              {INDEX_LABEL[id]}
            </button>
          ))}
        </div>
        <div className={styles.toolbarRight}>
          {computing ? (
            <span className={styles.computing}>
              computing…{asOf ? ` · last as of ${asOf}` : ''}
              {status?.index ? ` · ${INDEX_LABEL[status.index as IndexId] || status.index}` : ''}
            </span>
          ) : asOf ? (
            <span className={styles.meta}>As of {asOf}</span>
          ) : null}
          <Button size="sm" variant="ghost" onClick={onRefresh} disabled={computing}>
            Refresh
          </Button>
        </div>
      </div>

      {err && <div className={styles.err}>{err}</div>}

      {empty && !computing && (
        <div className={styles.empty}>
          <p>No index drawdown analysis yet. Click Refresh to count how far each stock closed below this year's high.</p>
        </div>
      )}

      {empty && computing && (
        <div className={styles.empty}>
          <p>computing…{asOf ? ` Last as of ${asOf}.` : ''} The first result will appear here when the job finishes.</p>
        </div>
      )}

      {!empty && (
        <>
          {selected ? (
            <div className={styles.headline}>
              <strong>
                {selected.summary.in_20_60} of {selected.summary.analyzed} closed 20–60% off
                {selected.summary.pct_in_20_60 != null ? ` (${fmtOff(selected.summary.pct_in_20_60)})` : ''}
              </strong>
              <span>
                {selected.summary.over_60} more than 60% off
                {selected.summary.median_pct_off != null
                  ? ` · median ${fmtOff(selected.summary.median_pct_off)}`
                  : ''}
                {selected.as_of ? ` · as of ${selected.as_of}` : ''}
              </span>
            </div>
          ) : (
            <div className={styles.headline}>
              <span>No cached result for {INDEX_LABEL[index]} yet.</span>
            </div>
          )}

          <div className={styles.grid2}>
            <div>
              <div className={styles.sectionTitle}>Buckets</div>
              <ul className={styles.buckets}>
                {(selected?.buckets || []).map((b) => (
                  <li key={b.bucket}>
                    <span className={styles.bucketName}>{b.bucket}</span>
                    <span className={styles.barTrack}>
                      <span
                        className={styles.barFill}
                        style={{ width: `${Math.max(0, Math.min(100, b.pct || 0))}%` }}
                      />
                    </span>
                    <span className={`tabular ${styles.bucketNum}`}>
                      {b.count}
                      {b.pct != null ? ` · ${fmtOff(b.pct)}` : ''}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <div className={styles.sectionTitle}>20–60% off, by index</div>
              <ul className={styles.compare}>
                {INDEX_ORDER.map((id) => {
                  const row = latest?.indexes?.[id]
                  const pct = row?.summary.pct_in_20_60
                  const over = row?.summary.pct_over_60
                  return (
                    <li key={id}>
                      <span className={styles.compareName}>{INDEX_LABEL[id]}</span>
                      <span className={styles.barTrack}>
                        <span
                          className={styles.barFill}
                          style={{ width: `${Math.max(0, Math.min(100, pct || 0))}%` }}
                        />
                      </span>
                      <span className={`tabular ${styles.bucketNum}`}>
                        {pct == null ? '—' : fmtOff(pct)}
                        {over != null ? ` · >60% ${fmtOff(over)}` : ''}
                      </span>
                    </li>
                  )
                })}
              </ul>
            </div>
          </div>

          {selected && (
            <>
              <div className={styles.sectionTitle}>Sectors · {INDEX_LABEL[index]}</div>
              <div className={styles.tableWrap}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      <th>Sector</th>
                      <th className={styles.num}>Members</th>
                      <th className={styles.num}>20–60%</th>
                      <th className={styles.num}>Share</th>
                      <th className={styles.num}>&gt;60%</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(selected.sectors || []).map((s) => (
                      <tr key={s.sector}>
                        <td>{s.sector}</td>
                        <td className={`tabular ${styles.num}`}>{s.members}</td>
                        <td className={`tabular ${styles.num}`}>{s.in_20_60}</td>
                        <td className={`tabular ${styles.num}`}>{fmtOff(s.share_of_sector_pct)}</td>
                        <td className={`tabular ${styles.num}`}>{s.over_60}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className={styles.sectionTitle}>
                20–60% names · {sorted.length}
                {sorted.length > PAGE ? ` · page ${safePage + 1} of ${pages}` : ''}
              </div>
              <div className={styles.tableWrap}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      {SORT_COLS.map((col) => (
                        <th key={col.key} className={col.num ? styles.num : undefined}>
                          <button
                            type="button"
                            className={`${styles.thSort} ${col.num ? styles.thSortRight : ''} ${sortKey === col.key ? styles.thSortOn : ''}`}
                            onClick={() => clickSort(col.key)}
                          >
                            {col.label}
                            {sortKey === col.key && (
                              <span className={styles.sortMark}>{sortDir === 'desc' ? '▼' : '▲'}</span>
                            )}
                          </button>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {!slice.length && (
                      <tr>
                        <td colSpan={7} className={styles.emptyCell}>
                          No names in the 20–60% band.
                        </td>
                      </tr>
                    )}
                    {slice.map((row) => (
                      <tr key={row.ticker}>
                        <td>{row.ticker}</td>
                        <td>{row.company}</td>
                        <td>{row.sector}</td>
                        <td className={`tabular ${styles.num}`}>{fmtOff(row.pct_off, 2)}</td>
                        <td>{row.high_date}</td>
                        <td className={`tabular ${styles.num}`}>{fmtPx(row.close)}</td>
                        <td className={`tabular ${styles.num}`}>{fmtPx(row.high_close)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {pages > 1 && (
                <div className={styles.pager}>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={safePage <= 0}
                    onClick={() => setPage((p) => Math.max(0, p - 1))}
                  >
                    Previous
                  </Button>
                  <span className={styles.meta}>
                    {safePage * PAGE + 1}–{Math.min(sorted.length, (safePage + 1) * PAGE)} of {sorted.length}
                  </span>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={safePage >= pages - 1}
                    onClick={() => setPage((p) => Math.min(pages - 1, p + 1))}
                  >
                    Next
                  </Button>
                </div>
              )}
              {selected.failures && selected.failures.length > 0 && (
                <p className={styles.meta}>
                  {selected.failures.length} names had no usable close and were left out of the counts.
                </p>
              )}
            </>
          )}
        </>
      )}
    </div>
  )
}
