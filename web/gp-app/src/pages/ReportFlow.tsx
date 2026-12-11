import { useEffect, useMemo, useState } from 'react'
import { apiRetry } from '@/lib/api'
import { scrubPrintEngineNames } from '@/lib/format'
import { renderMd } from '@/lib/md'
import { FundCharts, type FundChartId } from './financials/FundCharts'
import { SeriesPanel } from './financials/SeriesTable'
import type { DashSeriesPoint } from './financials/types'
import styles from './ReportPage.module.css'

type Section = { title: string; body: string }

type DashPayload = {
  ok?: boolean
  series?: DashSeriesPoint[]
  next_earnings_date?: string | null
}

function splitSections(markdown: string): Section[] {
  const sections: Section[] = []
  let title = ''
  let buf: string[] = []
  const flush = () => {
    const body = buf.join('\n').trim()
    if (title || body) sections.push({ title, body })
    buf = []
  }
  for (const line of markdown.split('\n')) {
    const hashed = /^(#{1,3}) /.exec(line)
    const plain = /^section \d+\b/i.test(line.trim())
    if (hashed || plain) {
      flush()
      title = hashed ? line.replace(/^#{1,3} /, '').trim() : line.trim()
    } else {
      buf.push(line)
    }
  }
  flush()
  return sections
}

function tableText(body: string): string {
  return body
    .split('\n')
    .filter((line) => line.includes('|'))
    .join(' ')
    .toLowerCase()
}

function chartsFor(section: Section): { ids: FundChartId[]; quarterly: boolean } {
  const title = section.title.toLowerCase()
  const tables = tableText(section.body)
  const financials = /financial/.test(title)
  const ids: FundChartId[] = []
  const add = (id: FundChartId) => {
    if (!ids.includes(id)) ids.push(id)
  }
  if (financials) {
    add('results')
    add('margins')
    add('cashflow')
    add('balance')
  }
  if (/revenue|net income|ebitda/.test(tables)) add('results')
  if (/margin/.test(tables)) add('margins')
  if (/free cash|fcf|operating cash|\bocf\b/.test(tables)) add('cashflow')
  if (/total assets|liabilit|stockholders|balance sheet/.test(tables) || /balance sheet/.test(title)) {
    add('balance')
  }
  if (/roic|wacc/.test(tables)) add('returns')
  const quarterly = ids.length > 0 && (financials || /quarter/.test(title) || /quarter/.test(tables))
  return { ids, quarterly }
}

function calm(err: unknown): string {
  const message = err instanceof Error ? err.message : ''
  if (/Failed to fetch|NetworkError|Load failed|HTTP 50/i.test(message)) {
    return 'The financials chart did not load. The filing is in the store. Open the report again.'
  }
  return message || 'The financials chart did not load.'
}

function useSeries(ticker: string, period: 'annual' | 'quarter', enabled: boolean) {
  const [series, setSeries] = useState<DashSeriesPoint[] | null>(null)
  const [earnings, setEarnings] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    if (!enabled || !ticker) {
      setSeries(null)
      setErr(null)
      return
    }
    let alive = true
    setErr(null)
    void apiRetry<DashPayload>(
      `/api/financials/${encodeURIComponent(ticker)}/dashboard?period_type=${period}`,
    )
      .then((data) => {
        if (!alive) return
        if (!data || data.ok === false) {
          setSeries([])
          return
        }
        setSeries(Array.isArray(data.series) ? data.series : [])
        setEarnings(data.next_earnings_date || null)
      })
      .catch((error) => {
        if (!alive) return
        setSeries(null)
        setErr(calm(error))
      })
    return () => {
      alive = false
    }
  }, [ticker, period, enabled])
  return { series, earnings, err }
}

function Charts({
  label,
  ids,
  series,
  earnings,
  err,
  ticker,
}: {
  label: string
  ids: FundChartId[]
  series: DashSeriesPoint[] | null
  earnings: string | null
  err: string | null
  ticker: string
}) {
  if (!ids.length) return null
  return (
    <div className={styles.sectionCharts}>
      <div className={styles.sectionLabel}>{label}</div>
      {err && <p className={styles.err}>{err}</p>}
      {series && series.length > 0 && (
        <>
          <FundCharts series={series} nextEarningsDate={earnings} which={ids} />
          <SeriesPanel series={series} ticker={ticker} />
        </>
      )}
    </div>
  )
}

export function ReportFlow({
  ticker,
  markdown,
  scrub,
}: {
  ticker: string
  markdown: string
  scrub: boolean
}) {
  const sections = useMemo(() => splitSections(markdown), [markdown])
  const picked = useMemo(() => sections.map(chartsFor), [sections])
  const annual = useSeries(ticker, 'annual', picked.some((row) => row.ids.length > 0))
  const quarter = useSeries(ticker, 'quarter', picked.some((row) => row.quarterly))
  return (
    <div>
      {sections.map((section, index) => {
        const charts = picked[index]
        const paint = (source: string) => {
          const rendered = renderMd(source)
          return scrub ? scrubPrintEngineNames(rendered) : rendered
        }
        return (
          <section key={`${section.title}-${index}`} className={styles.reportSection}>
            {section.title && (
              <article className={styles.md} dangerouslySetInnerHTML={{ __html: paint(`# ${section.title}`) }} />
            )}
            <Charts
              label="From the financials store"
              ids={charts.ids}
              series={annual.series}
              earnings={annual.earnings}
              err={annual.err}
              ticker={ticker}
            />
            {charts.quarterly && (
              <Charts
                label="Quarterly"
                ids={charts.ids}
                series={quarter.series}
                earnings={null}
                err={quarter.err}
                ticker={ticker}
              />
            )}
            {section.body && (
              <article className={styles.md} dangerouslySetInnerHTML={{ __html: paint(section.body) }} />
            )}
          </section>
        )
      })}
    </div>
  )
}
