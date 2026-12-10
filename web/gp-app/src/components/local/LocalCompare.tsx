import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api } from '@/lib/api'
import { fmtPct, fmtPx, relativeTime } from '@/lib/format'
import { renderMd } from '@/lib/md'
import {
  LOCAL_MODEL,
  LOCAL_PICK_KEYS,
  ollamaChat,
  ollamaStatus,
  shortModelLabel,
} from '@/lib/localOllama'
import { openCompareWindow, openReportWindow } from '@/lib/openWindows'
import { LocalModelPick, useLocalModelChoice } from '@/components/local/LocalModelPick'
import { Button } from '@/components/ui/Button'
import styles from '@/pages/LocalPage.module.css'

type Side = {
  id: string
  label: string
  rating?: string | null
  price_target?: number | null
  upside_pct?: number | null
  generated_at?: string | null
  thesis?: string | null
}

type Pack = {
  ticker: string
  frontier: Side[]
  local: Side[]
  packet: string
}

const SYSTEM = `You compare saved equity notes. The user message is the only source.
Write markdown with these sections:
## Price targets
A table with source, rating, target, and upside. Then one sentence on the dollar gap between the frontier notes and the local notes.
## Thesis
Where the notes agree, then where they differ. Name the source. Stay with the growth, multiple, moat, and risk that the excerpts mention.
## Check next
Three bullets a portfolio manager can verify. Do not invent a new price target.`

function money(value: number | null | undefined): string {
  if (value == null || Number.isNaN(Number(value))) return '—'
  const n = Number(value)
  return fmtPx(n, n >= 100 ? 0 : 2)
}

function rangeLabel(name: string, rows: Side[]): string | null {
  const values = rows
    .map((row) => row.price_target)
    .filter((value): value is number => value != null && Number.isFinite(Number(value)))
    .map(Number)
  if (!values.length) return null
  const low = Math.min(...values)
  const high = Math.max(...values)
  if (low === high) return `${name} ${money(low)}`
  return `${name} ${money(low)}–${money(high)}`
}

function spreadLine(pack: Pack): string {
  const parts = [rangeLabel('Frontier', pack.frontier), rangeLabel('Local', pack.local)].filter(
    (part): part is string => Boolean(part),
  )
  const values = [...pack.frontier, ...pack.local]
    .map((row) => row.price_target)
    .filter((value): value is number => value != null && Number.isFinite(Number(value)))
    .map(Number)
  if (values.length >= 2) {
    const gap = Math.max(...values) - Math.min(...values)
    if (gap > 0) parts.push(`Widest gap ${money(gap)}`)
  }
  return parts.join(' · ')
}

function Column({
  title,
  rows,
  ticker,
  provider,
  wide,
}: {
  title: string
  rows: Side[]
  ticker: string
  provider: 'frontier' | 'local'
  wide?: boolean
}) {
  return (
    <div className={styles.compCol}>
      <div className={styles.compHead}>{title}</div>
      {rows.length === 0 && <p className={styles.meta}>No saved note.</p>}
      {rows.map((row) => (
        <button
          key={row.id}
          type="button"
          className={styles.compRow}
          onClick={() =>
            openReportWindow(ticker, provider === 'local' ? 'local' : row.id, provider === 'local' ? row.id : undefined)
          }
        >
          <strong>{provider === 'local' ? shortModelLabel(row.label) : row.label}</strong>
          <span className={styles.compNums}>
            {row.rating || '—'} · {money(row.price_target)} · {fmtPct(row.upside_pct, 1)}
            {row.generated_at ? ` · ${relativeTime(row.generated_at)}` : ''}
          </span>
          {row.thesis && (
            <span className={wide ? styles.compThesisWide : styles.compThesis}>{row.thesis}</span>
          )}
        </button>
      ))}
    </div>
  )
}

export function LocalCompare({
  ticker,
  online,
  model,
  standalone = false,
  startExplain = false,
}: {
  ticker: string
  online: boolean
  model: string
  standalone?: boolean
  startExplain?: boolean
}) {
  const [tk, setTk] = useState(ticker)
  const [pack, setPack] = useState<Pack | null>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [explaining, setExplaining] = useState(false)
  const [explainErr, setExplainErr] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [answer, setAnswer] = useState('')
  const [wantExplain, setWantExplain] = useState(startExplain)
  const explainStarted = useRef(false)

  useEffect(() => {
    setTk(ticker)
  }, [ticker])

  const load = useCallback(async (next: string) => {
    setLoading(true)
    setErr(null)
    setAnswer('')
    setDraft('')
    setExplainErr(null)
    try {
      const data = await api<Pack>(`/api/local/compare/${encodeURIComponent(next)}`)
      setPack(data)
    } catch (e) {
      setPack(null)
      setErr(e instanceof Error ? e.message : 'Could not load the notes')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!standalone) return
    const next = ticker.trim().toUpperCase()
    if (next) void load(next)
  }, [standalone, ticker, load])

  const explain = useCallback(async () => {
    if (!pack?.packet || explaining) return
    setExplaining(true)
    setExplainErr(null)
    setAnswer('')
    setDraft('')
    try {
      const chat = await ollamaChat({
        system: SYSTEM,
        user: pack.packet,
        model,
        maxTokens: 1600,
        onDelta: (chunk) => setDraft((prev) => prev + chunk),
      })
      if (!chat.text.trim()) throw new Error(`${shortModelLabel(model)} returned no comparison.`)
      setAnswer(chat.text)
      setDraft('')
    } catch (e) {
      setExplainErr(e instanceof Error ? e.message : 'Could not compare the notes')
    } finally {
      setExplaining(false)
    }
  }, [explaining, model, pack])

  useEffect(() => {
    if (!wantExplain || !online || !pack?.packet || explaining) return
    if (pack.ticker !== tk.trim().toUpperCase()) return
    if (explainStarted.current) return
    explainStarted.current = true
    setWantExplain(false)
    void explain()
  }, [wantExplain, online, pack, tk, explaining, explain])

  const show = () => {
    const next = tk.trim().toUpperCase()
    if (!next) return
    setTk(next)
    if (!standalone) {
      openCompareWindow(next, false)
      return
    }
    setWantExplain(false)
    void load(next)
  }

  const explainClick = () => {
    const next = tk.trim().toUpperCase()
    if (!next) return
    setTk(next)
    if (!standalone) {
      openCompareWindow(next, true)
      return
    }
    explainStarted.current = false
    if (pack?.ticker === next && pack.packet) {
      void explain()
      return
    }
    setWantExplain(true)
    void load(next)
  }

  const gap = pack ? spreadLine(pack) : ''

  return (
    <section className={`${styles.card} ${standalone ? '' : styles.tight} ${standalone ? styles.compWide : ''}`}>
      <h2>Compare</h2>
      <p>
        Frontier notes and local notes for one company.
        {standalone
          ? ` Explain differences asks ${shortModelLabel(model)}, on this Mac, to name the gaps.`
          : ' Show targets and Explain differences open in a wider window.'}
      </p>
      <div className={styles.row}>
        <input
          value={tk}
          aria-label="Compare ticker"
          onChange={(e) => setTk(e.target.value.toUpperCase())}
          onKeyDown={(e) => {
            if (e.key === 'Enter') show()
          }}
        />
        <Button size="sm" variant="primary" disabled={loading || !tk.trim()} onClick={show}>
          {loading ? 'Loading…' : 'Show targets'}
        </Button>
        <Button
          size="sm"
          disabled={!online || explaining || loading || !tk.trim()}
          onClick={explainClick}
        >
          {explaining ? 'Reading the notes…' : 'Explain differences'}
        </Button>
      </div>
      {err && <p className={styles.warn}>{err}</p>}
      {standalone && pack && (
        <>
          {gap && <p className={styles.meta}>{gap}</p>}
          <div className={styles.comp}>
            <Column title="Frontier" rows={pack.frontier} ticker={pack.ticker} provider="frontier" wide />
            <Column title="Local" rows={pack.local} ticker={pack.ticker} provider="local" wide />
          </div>
        </>
      )}
      {standalone && explainErr && <p className={styles.warn}>{explainErr}</p>}
      {standalone && (draft || answer) && (
        <article
          className={styles.noteBody}
          dangerouslySetInnerHTML={{ __html: renderMd(draft || answer) }}
        />
      )}
    </section>
  )
}

export function LocalComparePage() {
  const [params] = useSearchParams()
  const model = useLocalModelChoice(LOCAL_PICK_KEYS.ask)
  const [online, setOnline] = useState(false)
  const ticker = params.get('ticker') || ''

  useEffect(() => {
    const tk = ticker.trim().toUpperCase()
    document.title = tk ? `${tk} compare · DGA` : 'Compare · DGA'
  }, [ticker])

  useEffect(() => {
    void ollamaStatus().then((s) => setOnline(Boolean(s.ok)))
  }, [])

  return (
    <div className={styles.compPage}>
      <div className={styles.compModel}>
        <LocalModelPick
          compact
          label="Model"
          choices={model.choices}
          picked={model.picked}
          onToggle={model.toggle}
        />
      </div>
      <LocalCompare
        ticker={ticker}
        online={online}
        model={model.picked[0] || LOCAL_MODEL}
        standalone
        startExplain={params.get('explain') === '1'}
      />
    </div>
  )
}
