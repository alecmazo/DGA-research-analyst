import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '@/components/ui/Button'
import { api, downloadAuth } from '@/lib/api'
import type { FundOverview, OverviewAcct, OverviewFund } from '@/pages/fund/types'
import type { ReportPeriod } from '@/pages/fund/AccountChrome'
import styles from './AccountReportsCard.module.css'

const PERIODS: { id: ReportPeriod; label: string }[] = [
  { id: 'Q1', label: 'Q1' },
  { id: 'Q2', label: 'Q2' },
  { id: 'H1', label: 'Semi-annual' },
  { id: 'Q3', label: 'Q3' },
  { id: 'Q4', label: 'Q4' },
  { id: 'FY', label: 'Annual' },
]

const NOTE_KEY = 'dga.desk.account-reports.note'
const ADJUST_KEY = 'dga.desk.account-reports.adjust'
const PERIOD_KEY = 'dga.desk.account-reports.period'

type Book = {
  id: string
  label: string
  group: 'Managed' | 'LP Funds'
}

type SavedReport = {
  id: string
  fund_id?: string
  short_name?: string
  account_name?: string
  period?: ReportPeriod
  period_label?: string
  filename?: string
  web_url?: string
  cover_letter?: string
  updated_at?: string
}

type RunRow = {
  id: string
  label: string
  status: string
  webUrl?: string
  gammaUrl?: string
  error?: string
}

function readStored(key: string, fallback = '') {
  try {
    return localStorage.getItem(key) || fallback
  } catch {
    return fallback
  }
}

function writeStored(key: string, value: string) {
  try {
    localStorage.setItem(key, value)
  } catch {
    /* quota */
  }
}

function bookLabel(name: string | undefined, shortName: string | undefined, id: string) {
  if (shortName && name && !name.includes(shortName)) return `${name} (${shortName})`
  return name || shortName || id
}

function booksFromOverview(data: FundOverview): Book[] {
  const managed = (data.managed_accounts || []).map((a: OverviewAcct) => ({
    id: a.fund_id,
    label: bookLabel(a.account_name, a.short_name, a.fund_id),
    group: 'Managed' as const,
  }))
  const funds = (data.funds || []).map((f: OverviewFund) => ({
    id: f.fund_id,
    label: bookLabel(f.fund_name, f.short_name, f.fund_id),
    group: 'LP Funds' as const,
  }))
  return [...managed, ...funds]
}

function sleep(ms: number) {
  return new Promise((resolve) => window.setTimeout(resolve, ms))
}

function savedWhen(iso?: string) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 16).replace('T', ' ')
  return (
    d.toLocaleString('en-US', {
      timeZone: 'America/Los_Angeles',
      month: 'short',
      day: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
    }) + ' PT'
  )
}

export function AccountReportsCard() {
  const [books, setBooks] = useState<Book[]>([])
  const [selected, setSelected] = useState<Record<string, boolean>>({})
  const [period, setPeriod] = useState<ReportPeriod>(() => {
    const stored = readStored(PERIOD_KEY, 'FY')
    return PERIODS.some((p) => p.id === stored) ? (stored as ReportPeriod) : 'FY'
  })
  const [note, setNote] = useState(() => readStored(NOTE_KEY))
  const [adjust, setAdjust] = useState(() => readStored(ADJUST_KEY))
  const [saved, setSaved] = useState<SavedReport[]>([])
  const [runs, setRuns] = useState<RunRow[]>([])
  const [busy, setBusy] = useState(false)
  const [loadingBooks, setLoadingBooks] = useState(true)
  const [status, setStatus] = useState('Choose a period. The whole book is selected.')
  const [err, setErr] = useState<string | null>(null)

  const chosen = useMemo(
    () => books.filter((b) => selected[b.id]),
    [books, selected],
  )

  const loadBooks = useCallback(async () => {
    const data = await api<FundOverview>('/api/v2/lp/me/overview')
    const next = booksFromOverview(data)
    setBooks(next)
    setSelected((cur) => {
      const out: Record<string, boolean> = {}
      for (const book of next) out[book.id] = cur[book.id] ?? true
      return out
    })
  }, [])

  const loadSaved = useCallback(async () => {
    try {
      const data = await api<{ reports?: SavedReport[] }>('/api/fund/investor-letters/book')
      setSaved(data.reports || [])
    } catch {
      /* the card can still generate */
    }
  }, [])

  useEffect(() => {
    void loadBooks()
      .catch((e) => {
        setErr(e instanceof Error ? e.message : 'Could not load accounts')
      })
      .finally(() => setLoadingBooks(false))
    void loadSaved()
  }, [loadBooks, loadSaved])

  useEffect(() => {
    writeStored(NOTE_KEY, note)
  }, [note])
  useEffect(() => {
    writeStored(ADJUST_KEY, adjust)
  }, [adjust])
  useEffect(() => {
    writeStored(PERIOD_KEY, period)
  }, [period])

  const setGroup = (group: Book['group'], on: boolean) => {
    setSelected((cur) => {
      const next = { ...cur }
      for (const book of books) {
        if (book.group === group) next[book.id] = on
      }
      return next
    })
  }

  const setAll = (on: boolean) => {
    const next: Record<string, boolean> = {}
    for (const book of books) next[book.id] = on
    setSelected(next)
  }

  const openSaved = (row: SavedReport) => {
    if (row.web_url) {
      const opened = window.open(row.web_url, '_blank', 'noopener')
      if (!opened) setErr('Pop-up blocked — allow windows for this site, then click Open again.')
      return
    }
    void downloadAuth(
      `/api/fund/investor-letters/${encodeURIComponent(row.id)}/docx`,
      row.filename || 'Financial_Report.docx',
    ).catch((e) => setErr(e instanceof Error ? e.message : 'Could not open the Word file'))
  }

  const waitForGamma = async (generationId: string, label: string) => {
    const deadline = Date.now() + 25 * 60 * 1000
    while (Date.now() < deadline) {
      const poll = await api<{
        status?: string
        gamma_url?: string
        percent?: number
        error?: string
      }>(`/api/fund/investor-letter/gamma/${encodeURIComponent(generationId)}`)
      if (poll.status === 'completed' && poll.gamma_url) return poll.gamma_url
      if (poll.status === 'failed') {
        throw new Error(poll.error || 'Gamma could not finish the presentation.')
      }
      const pct = typeof poll.percent === 'number' ? ` ${Math.round(poll.percent)}%` : ''
      setStatus(`Building the Gamma presentation for ${label}…${pct}`)
      await sleep(5000)
    }
    throw new Error('The Gamma presentation is still building. Check Gamma in a few minutes.')
  }

  const generateReports = async () => {
    if (!chosen.length) {
      setErr('Select at least one account.')
      return
    }
    setBusy(true)
    setErr(null)
    const next: RunRow[] = chosen.map((b) => ({ id: b.id, label: b.label, status: 'Waiting' }))
    setRuns(next)
    let ok = 0
    for (let i = 0; i < chosen.length; i++) {
      const book = chosen[i]
      setStatus(`Generating ${book.label} · ${i + 1} of ${chosen.length}`)
      setRuns((cur) => cur.map((r) => (r.id === book.id ? { ...r, status: 'Generating' } : r)))
      try {
        const savedRow = await api<{
          ok?: boolean
          web_url?: string
          error?: string
          filename?: string
        }>('/api/fund/investor-letter/save', {
          method: 'POST',
          body: JSON.stringify({
            fund_id: book.id,
            period,
            cover_letter: note,
            notes: adjust,
          }),
        })
        if (!savedRow.ok && savedRow.error) throw new Error(savedRow.error)
        ok += 1
        setRuns((cur) =>
          cur.map((r) =>
            r.id === book.id
              ? { ...r, status: 'Saved', webUrl: savedRow.web_url || undefined }
              : r,
          ),
        )
      } catch (e) {
        const message = e instanceof Error ? e.message : 'Could not build the report'
        setRuns((cur) =>
          cur.map((r) => (r.id === book.id ? { ...r, status: 'Failed', error: message } : r)),
        )
      }
    }
    await loadSaved()
    setStatus(
      ok === chosen.length
        ? `Saved ${ok} report${ok === 1 ? '' : 's'}. Edit the GP note, then Generate Gamma.`
        : `Saved ${ok} of ${chosen.length}. Fix the failed accounts, then Generate Gamma.`,
    )
    setBusy(false)
  }

  const generateGamma = async () => {
    if (!chosen.length) {
      setErr('Select at least one account.')
      return
    }
    setBusy(true)
    setErr(null)
    setRuns((cur) => {
      const byId = new Map(cur.map((r) => [r.id, r]))
      return chosen.map((b) => byId.get(b.id) || { id: b.id, label: b.label, status: 'Waiting' })
    })
    let ok = 0
    for (let i = 0; i < chosen.length; i++) {
      const book = chosen[i]
      setStatus(`Starting Gamma for ${book.label} · ${i + 1} of ${chosen.length}`)
      setRuns((cur) => cur.map((r) => (r.id === book.id ? { ...r, status: 'Gamma' } : r)))
      try {
        const started = await api<{ generation_id?: string }>(
          '/api/fund/investor-letter/gamma',
          {
            method: 'POST',
            body: JSON.stringify({
              fund_id: book.id,
              period,
              cover_letter: note,
              notes: adjust,
            }),
          },
        )
        if (!started.generation_id) throw new Error('Gamma did not start the presentation.')
        const url = await waitForGamma(started.generation_id, book.label)
        ok += 1
        setRuns((cur) =>
          cur.map((r) => (r.id === book.id ? { ...r, status: 'Gamma ready', gammaUrl: url } : r)),
        )
      } catch (e) {
        const message = e instanceof Error ? e.message : 'Could not build the Gamma presentation'
        setRuns((cur) =>
          cur.map((r) => (r.id === book.id ? { ...r, status: 'Gamma failed', error: message } : r)),
        )
      }
    }
    setStatus(
      ok === chosen.length
        ? `Gamma finished ${ok} presentation${ok === 1 ? '' : 's'}.`
        : `Gamma finished ${ok} of ${chosen.length}.`,
    )
    setBusy(false)
  }

  const managed = books.filter((b) => b.group === 'Managed')
  const funds = books.filter((b) => b.group === 'LP Funds')

  return (
    <div className={styles.wrap}>
      <p className={styles.lead}>
        Master reports for the whole book. Generate Report writes the same Word file
        each account keeps on Accounts. The GP note opens every selected report.
        Generate Gamma builds the Annual Investment Performance Review deck.
      </p>
      <div className={styles.toolbar}>
        <select
          className={styles.period}
          aria-label="Report period"
          value={period}
          disabled={busy}
          onChange={(e) => setPeriod(e.target.value as ReportPeriod)}
        >
          {PERIODS.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
        </select>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => setAll(true)}>
          Whole book
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => setAll(false)}>
          Clear
        </Button>
        <Button size="sm" disabled={busy || !chosen.length} onClick={() => void generateReports()}>
          {busy ? 'Working…' : 'Generate Report'}
        </Button>
        <Button
          size="sm"
          variant="primary"
          disabled={busy || !chosen.length}
          onClick={() => void generateGamma()}
        >
          Generate Gamma
        </Button>
        <Link className={styles.link} to="/fund">
          Accounts
        </Link>
      </div>

      <div className={styles.accounts}>
        {(
          [
            ['Managed', managed],
            ['LP Funds', funds],
          ] as const
        ).map(([group, rows]) => (
          <div key={group} className={styles.group}>
            <div className={styles.groupHead}>
              <span>
                {group} · {rows.filter((r) => selected[r.id]).length}/{rows.length}
              </span>
              <button type="button" className={styles.link} disabled={busy} onClick={() => setGroup(group, true)}>
                All
              </button>
            </div>
            {loadingBooks ? (
              <div className={styles.rowMeta}>Loading accounts…</div>
            ) : !rows.length ? (
              <div className={styles.rowMeta}>No {group.toLowerCase()} yet.</div>
            ) : (
              rows.map((book) => (
                <label key={book.id} className={styles.check}>
                  <input
                    type="checkbox"
                    checked={!!selected[book.id]}
                    disabled={busy}
                    onChange={(e) =>
                      setSelected((cur) => ({ ...cur, [book.id]: e.target.checked }))
                    }
                  />
                  {book.label}
                </label>
              ))
            )}
          </div>
        ))}
      </div>

      <textarea
        className={styles.note}
        value={note}
        disabled={busy}
        placeholder="GP note. This opens every selected report."
        aria-label="GP note"
        onChange={(e) => setNote(e.target.value)}
      />
      <textarea
        className={styles.adjust}
        value={adjust}
        disabled={busy}
        placeholder="Other adjustments and important notes."
        aria-label="Report adjustments"
        onChange={(e) => setAdjust(e.target.value)}
      />

      <p className={styles.status}>{status}</p>
      {err ? <p className={styles.err}>{err}</p> : null}

      {runs.length ? (
        <div className={styles.rows}>
          {runs.map((row) => (
            <div key={row.id} className={styles.row}>
              <div className={styles.rowMain}>
                <div className={styles.rowTitle}>{row.label}</div>
                <div className={styles.rowMeta}>
                  {row.status}
                  {row.error ? ` · ${row.error}` : ''}
                </div>
              </div>
              <div className={styles.rowActions}>
                {row.webUrl ? (
                  <a className={styles.link} href={row.webUrl} target="_blank" rel="noreferrer">
                    Open
                  </a>
                ) : null}
                {row.gammaUrl ? (
                  <a className={styles.link} href={row.gammaUrl} target="_blank" rel="noreferrer">
                    Gamma
                  </a>
                ) : null}
                <Link className={styles.link} to={`/fund?account=${encodeURIComponent(row.id)}`}>
                  Account
                </Link>
              </div>
            </div>
          ))}
        </div>
      ) : null}

      <div className={styles.rows}>
        <div className={styles.groupHead}>Saved reports</div>
        {!saved.length ? (
          <p className={styles.status}>No saved account reports yet.</p>
        ) : (
          saved.slice(0, 24).map((row) => (
            <div key={row.id} className={styles.row}>
              <div className={styles.rowMain}>
                <div className={styles.rowTitle}>
                  {(row.account_name || row.short_name || 'Account') +
                    ' · ' +
                    (row.period_label || row.period || '')}
                </div>
                <div className={styles.rowMeta}>
                  {savedWhen(row.updated_at)}
                  {row.filename ? ` · ${row.filename}` : ''}
                </div>
              </div>
              <div className={styles.rowActions}>
                <Button size="sm" onClick={() => openSaved(row)}>
                  Open
                </Button>
                {row.fund_id ? (
                  <Link
                    className={styles.link}
                    to={`/fund?account=${encodeURIComponent(row.fund_id)}`}
                  >
                    Account
                  </Link>
                ) : null}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  )
}
