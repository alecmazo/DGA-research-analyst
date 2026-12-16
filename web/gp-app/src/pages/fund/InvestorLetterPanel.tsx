import { useCallback, useEffect, useRef, useState } from 'react'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { api, downloadAuth } from '@/lib/api'
import type { ReportPeriod } from './AccountChrome'
import styles from './fund.module.css'

const LABELS: Record<ReportPeriod, string> = {
  Q1: 'Q1',
  Q2: 'Q2',
  H1: 'Semi-annual',
  Q3: 'Q3',
  Q4: 'Q4',
  FY: 'Full Year',
}

type SavedReport = {
  id: string
  period: ReportPeriod
  period_label?: string
  filename?: string
  web_url?: string
  cover_letter?: string
  updated_at?: string
  short_name?: string
}

type Props = {
  fundId: string
  shortName?: string
  accountName?: string
  period: ReportPeriod | ''
  onPeriod: (period: ReportPeriod) => void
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

export function InvestorLetterPanel({
  fundId,
  shortName,
  accountName,
  period,
  onPeriod,
}: Props) {
  const [letter, setLetter] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [saved, setSaved] = useState<SavedReport[]>([])
  const [note, setNote] = useState<string | null>(null)
  const box = useRef<HTMLTextAreaElement>(null)

  const loadSaved = useCallback(async () => {
    try {
      const data = await api<{ reports?: SavedReport[] }>(
        `/api/fund/investor-letters?fund_id=${encodeURIComponent(fundId)}`,
      )
      setSaved(data.reports || [])
    } catch {
      /* the card still generates */
    }
  }, [fundId])

  useEffect(() => {
    void loadSaved()
  }, [loadSaved])

  useEffect(() => {
    if (period) box.current?.focus()
  }, [period])

  const openSaved = (row: SavedReport) => {
    if (row.web_url) {
      const opened = window.open(row.web_url, '_blank', 'noopener')
      if (!opened) setErr('Pop-up blocked — allow windows for this site, then click Open again.')
      else setErr(null)
      return
    }
    void downloadAuth(
      `/api/fund/investor-letters/${encodeURIComponent(row.id)}/docx`,
      row.filename || 'Financial_Report.docx',
    ).catch((e) => setErr(e instanceof Error ? e.message : 'Could not open the Word file'))
  }

  const useSaved = (row: SavedReport) => {
    setLetter(row.cover_letter || '')
    if (row.period) onPeriod(row.period)
    setNote(row.filename || null)
    box.current?.focus()
  }

  const removeSaved = async (row: SavedReport) => {
    if (!window.confirm('Delete this saved report? The Word file in Dropbox is removed too.')) return
    try {
      await api(`/api/fund/investor-letters/${encodeURIComponent(row.id)}`, { method: 'DELETE' })
      setSaved((cur) => cur.filter((r) => r.id !== row.id))
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not delete the report')
    }
  }

  const build = async () => {
    if (!period) return
    setBusy(true)
    setErr(null)
    const win = window.open('about:blank', 'dga-financial-report')
    try {
      const file = await downloadAuth(
        '/api/fund/investor-letter',
        `${shortName || fundId}_Investor_Letter_${period}.pdf`,
        { body: { fund_id: fundId, period, cover_letter: letter } },
      )
      await loadSaved()
      if (file.webUrl && win && !win.closed) {
        win.location.href = file.webUrl
        setNote('Saved in Dropbox → Financial Report. The Word file is editable.')
      } else {
        try {
          win?.close()
        } catch {
          /* */
        }
        setNote('Saved on this card. Open downloads the Word file.')
      }
    } catch (e) {
      try {
        win?.close()
      } catch {
        /* */
      }
      setErr(e instanceof Error ? e.message : 'Could not build the report')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Panel
      title="Financial report"
      badge={period ? LABELS[period] : 'Choose a period'}
      action={
        <select
          className={styles.pull}
          value={period}
          aria-label="Report period"
          onChange={(e) => {
            const v = e.target.value as ReportPeriod
            if (v) onPeriod(v)
          }}
        >
          <option value="" disabled>
            Period
          </option>
          <option value="Q1">Q1</option>
          <option value="Q2">Q2</option>
          <option value="H1">Semi-annual</option>
          <option value="Q3">Q3</option>
          <option value="Q4">Q4</option>
          <option value="FY">Full Year</option>
        </select>
      }
    >
      <p className={styles.letterLead}>
        {accountName || 'This account'}. The cover letter you write opens the report
        and is saved in the Word file.
      </p>
      <textarea
        ref={box}
        className={styles.letterBox}
        value={letter}
        rows={8}
        placeholder="Write the letter that opens this report."
        onChange={(e) => setLetter(e.target.value)}
      />
      <div className={styles.letterActions}>
        <Button size="sm" disabled={!period || busy} onClick={() => void build()}>
          {busy ? 'Generating…' : 'Generate Report'}
        </Button>
      </div>
      <p className={styles.letterHint}>
        Performance, cash, tax activity, and open lots come from this account’s books.
        Fidelity statements are the secondary check. Sale lines are proceeds, not a computed gain.
        The Word file is named for the account and the period, in Dropbox → Financial Report.
      </p>
      {note ? <p className={styles.letterHint}>{note}</p> : null}
      {err ? <div className={styles.bannerErr}>{err}</div> : null}

      <div className={styles.revBlock}>
        <div className={styles.revHead}>Saved reports</div>
        {!saved.length ? (
          <p className={styles.letterHint}>No saved reports yet — generate one above.</p>
        ) : (
          saved.map((row) => (
            <div key={row.id} className={styles.revRow}>
              <button type="button" className={styles.revPick} onClick={() => useSaved(row)}>
                <div className={styles.revTitle}>
                  {(row.short_name ? `${row.short_name} · ` : '') +
                    (row.period_label || LABELS[row.period] || row.period)}
                </div>
                <div className={styles.revMeta}>
                  {savedWhen(row.updated_at)}
                  {row.filename ? ` · ${row.filename}` : ''}
                </div>
              </button>
              <div className={styles.revActions}>
                <Button size="sm" onClick={() => openSaved(row)}>
                  Open
                </Button>
                <Button size="sm" variant="danger" onClick={() => void removeSaved(row)}>
                  ✕
                </Button>
              </div>
            </div>
          ))
        )}
      </div>
    </Panel>
  )
}
