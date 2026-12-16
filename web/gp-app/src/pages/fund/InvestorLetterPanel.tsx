import { useEffect, useRef, useState } from 'react'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { downloadAuth } from '@/lib/api'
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

type Props = {
  fundId: string
  shortName?: string
  accountName?: string
  period: ReportPeriod | ''
  onPeriod: (period: ReportPeriod) => void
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
  const box = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    if (period) box.current?.focus()
  }, [period])

  const build = async () => {
    if (!period) return
    setBusy(true)
    setErr(null)
    try {
      await downloadAuth(
        '/api/fund/investor-letter',
        `${shortName || fundId}_Investor_Letter_${period}.pdf`,
        { body: { fund_id: fundId, period, cover_letter: letter } },
      )
    } catch (e) {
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
        {accountName || 'This account'}. The cover letter you write opens the report.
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
      </p>
      {err ? <div className={styles.bannerErr}>{err}</div> : null}
    </Panel>
  )
}
