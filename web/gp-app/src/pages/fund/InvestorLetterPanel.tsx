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

type LetterRun = {
  text: string
  bold?: boolean
  italic?: boolean
  underline?: boolean
}

type LetterBlock = {
  kind?: string
  runs: LetterRun[]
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

function sleep(ms: number) {
  return new Promise((resolve) => window.setTimeout(resolve, ms))
}

export function InvestorLetterPanel({
  fundId,
  shortName,
  accountName,
  period,
  onPeriod,
}: Props) {
  const [letter, setLetter] = useState('')
  const [notes, setNotes] = useState('')
  const [letterBlocks, setLetterBlocks] = useState<LetterBlock[] | null>(null)
  const [notesBlocks, setNotesBlocks] = useState<LetterBlock[] | null>(null)
  const [gamma, setGamma] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [saved, setSaved] = useState<SavedReport[]>([])
  const [note, setNote] = useState<string | null>(null)
  const [gammaUrl, setGammaUrl] = useState<string | null>(null)
  const box = useRef<HTMLTextAreaElement>(null)
  const fileBox = useRef<HTMLInputElement>(null)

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
    setLetterBlocks(null)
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

  const importWord = async (file: File) => {
    setBusy(true)
    setErr(null)
    try {
      const fd = new FormData()
      fd.append('file', file)
      const data = await api<{
        letter?: string
        notes?: string
        letter_blocks?: LetterBlock[]
        notes_blocks?: LetterBlock[]
      }>('/api/fund/investor-letter/import', { method: 'POST', body: fd })
      setLetter(data.letter || '')
      setNotes(data.notes || '')
      setLetterBlocks(data.letter_blocks?.length ? data.letter_blocks : null)
      setNotesBlocks(data.notes_blocks?.length ? data.notes_blocks : null)
      setNote(
        data.notes
          ? 'Imported the letter and the important notes. Formatting stays in the report.'
          : 'Imported the letter. Formatting stays in the report.',
      )
      box.current?.focus()
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not import the Word file')
    } finally {
      setBusy(false)
      if (fileBox.current) fileBox.current.value = ''
    }
  }

  const waitForGamma = async (generationId: string) => {
    const deadline = Date.now() + 25 * 60 * 1000
    while (Date.now() < deadline) {
      const status = await api<{
        status?: string
        gamma_url?: string
        percent?: number
        error?: string
      }>(`/api/fund/investor-letter/gamma/${encodeURIComponent(generationId)}`)
      if (status.status === 'completed' && status.gamma_url) return status.gamma_url
      if (status.status === 'failed') {
        throw new Error(status.error || 'Gamma could not finish the presentation.')
      }
      const pct = typeof status.percent === 'number' ? ` ${Math.round(status.percent)}%` : ''
      setNote(`Building the Gamma presentation…${pct}`)
      await sleep(5000)
    }
    throw new Error('The Gamma presentation is still building. Check Gamma in a few minutes.')
  }

  const build = async () => {
    if (!period) return
    setBusy(true)
    setErr(null)
    setGammaUrl(null)
    const win = window.open('about:blank', 'dga-financial-report')
    const gammaWin = gamma ? window.open('about:blank', 'dga-gamma-report') : null
    let wordOk = false
    try {
      const file = await downloadAuth(
        '/api/fund/investor-letter',
        `${shortName || fundId}_Investor_Letter_${period}.pdf`,
        {
          body: {
            fund_id: fundId,
            period,
            cover_letter: letter,
            notes,
            letter_blocks: letterBlocks,
            notes_blocks: notesBlocks,
          },
        },
      )
      await loadSaved()
      wordOk = true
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
    }

    if (gamma) {
      try {
        setNote((cur) =>
          wordOk
            ? `${cur || 'Report saved.'} Building the Gamma presentation…`
            : 'Building the Gamma presentation…',
        )
        const started = await api<{ generation_id?: string; detail?: string }>(
          '/api/fund/investor-letter/gamma',
          {
            method: 'POST',
            body: JSON.stringify({
              fund_id: fundId,
              period,
              cover_letter: letter,
              notes,
              letter_blocks: letterBlocks,
              notes_blocks: notesBlocks,
            }),
          },
        )
        if (!started.generation_id) throw new Error('Gamma did not start the presentation.')
        const url = await waitForGamma(started.generation_id)
        setGammaUrl(url)
        if (gammaWin && !gammaWin.closed) gammaWin.location.href = url
        else {
          const opened = window.open(url, '_blank', 'noopener')
          if (!opened) setErr('Pop-up blocked — allow windows for this site, then open the Gamma presentation.')
        }
        setNote((cur) => `${cur || ''} Gamma presentation is ready.`.trim())
      } catch (e) {
        try {
          gammaWin?.close()
        } catch {
          /* */
        }
        const msg = e instanceof Error ? e.message : 'Could not build the Gamma presentation'
        setErr((cur) => (cur ? `${cur} ${msg}` : msg))
      }
    } else {
      try {
        gammaWin?.close()
      } catch {
        /* */
      }
    }
    setBusy(false)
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
        and is saved in the Word file. Import a Word file to bring in the letter and
        the important notes with their formatting.
      </p>
      <textarea
        ref={box}
        className={styles.letterBox}
        value={letter}
        rows={8}
        placeholder="Write the letter that opens this report."
        onChange={(e) => {
          setLetter(e.target.value)
          setLetterBlocks(null)
        }}
      />
      <textarea
        className={`${styles.letterBox} ${styles.notesBox}`}
        value={notes}
        rows={4}
        placeholder="Important notes. Import a Word file, or write them here."
        onChange={(e) => {
          setNotes(e.target.value)
          setNotesBlocks(null)
        }}
      />
      <div className={styles.letterActions}>
        <input
          ref={fileBox}
          type="file"
          accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          hidden
          onChange={(e) => {
            const file = e.target.files?.[0]
            if (file) void importWord(file)
          }}
        />
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => fileBox.current?.click()}>
          Import Word
        </Button>
        <Button size="sm" disabled={!period || busy} onClick={() => void build()}>
          {busy ? 'Generating…' : 'Generate Report'}
        </Button>
        <label className={styles.gammaLabel}>
          <input
            type="checkbox"
            checked={gamma}
            onChange={(e) => setGamma(e.target.checked)}
            disabled={busy}
          />
          Gamma Presentation
        </label>
      </div>
      <p className={styles.letterHint}>
        Performance, cash, tax activity, and open lots come from this account’s books.
        Fidelity statements are the secondary check. Sale lines are proceeds, not a computed gain.
        The Word file is named for the account and the period, in Dropbox → Financial Report.
        Gamma Presentation follows the Annual Investment Performance Review on dgacapital.com.
      </p>
      {note ? <p className={styles.letterHint}>{note}</p> : null}
      {gammaUrl ? (
        <p className={styles.letterHint}>
          <a href={gammaUrl} target="_blank" rel="noreferrer">
            Open the Gamma presentation
          </a>
        </p>
      ) : null}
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
