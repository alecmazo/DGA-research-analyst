import { useEffect, useMemo, useState } from 'react'
import { apiRetry } from '@/lib/api'
import { scrubPrintEngineNames } from '@/lib/format'
import { renderMd } from '@/lib/md'
import { gfMoney } from './financials/format'
import { FundCharts, type FundChartId } from './financials/FundCharts'
import type { DashSeriesPoint } from './financials/types'
import styles from './ReportPage.module.css'

type Section = { title: string; body: string }

type DashPayload = {
  ok?: boolean
  series?: DashSeriesPoint[]
  next_earnings_date?: string | null
  industry?: string | null
  sector?: string | null
}

type Statements = {
  heading: Section | null
  income: Section[]
  balance: Section | null
}

type Block =
  | { kind: 'plain'; section: Section }
  | { kind: 'statements'; group: Statements }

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

function isValuation(title: string): boolean {
  return /valuation|bull, base|bull base/.test(title.toLowerCase())
}

function isSection5(title: string): boolean {
  return /^section 5\b/i.test(title.trim())
}

function statementKind(title: string): 'annual' | 'quarter' | 'balance' | null {
  const text = title.trim().toLowerCase()
  if (/^5c\b|balance sheet/.test(text)) return 'balance'
  if (/^5b\b|quarterly/.test(text)) return 'quarter'
  if (/^5a\b/.test(text)) return 'annual'
  return null
}

function isBank(industry?: string | null, sector?: string | null): boolean {
  return /bank/i.test(`${industry || ''} ${sector || ''}`)
}

function groupSections(sections: Section[]): Block[] {
  const blocks: Block[] = []
  let index = 0
  while (index < sections.length) {
    const section = sections[index]
    const opens = isSection5(section.title) || statementKind(section.title) != null
    if (!opens) {
      blocks.push({ kind: 'plain', section })
      index += 1
      continue
    }
    const group: Statements = { heading: null, income: [], balance: null }
    if (isSection5(section.title)) {
      group.heading = section
      index += 1
    }
    while (index < sections.length) {
      const kind = statementKind(sections[index].title)
      if (!kind) break
      if (kind === 'balance') group.balance = sections[index]
      else group.income.push(sections[index])
      index += 1
    }
    if (!group.heading && group.income.length === 0 && !group.balance) {
      blocks.push({ kind: 'plain', section })
      index += 1
      continue
    }
    blocks.push({ kind: 'statements', group })
  }
  return blocks
}

function chartsFor(section: Section, bank: boolean): { ids: FundChartId[]; quarterly: boolean } {
  const title = section.title.toLowerCase()
  if (isValuation(section.title) || isSection5(section.title) || statementKind(section.title)) {
    return { ids: [], quarterly: false }
  }
  const tables = tableText(section.body)
  const financials = /financial/.test(title)
  const ids: FundChartId[] = []
  const add = (id: FundChartId) => {
    if (!ids.includes(id)) ids.push(id)
  }
  if (financials) {
    add('results')
    if (!bank) {
      add('margins')
      add('cashflow')
    }
  }
  if (/revenue|net income|ebitda/.test(tables)) add('results')
  if (!bank && /margin/.test(tables)) add('margins')
  if (!bank && /free cash|fcf|operating cash|\bocf\b/.test(tables)) add('cashflow')
  if (/total assets|liabilit|stockholders|balance sheet/.test(tables) || /balance sheet/.test(title)) {
    add('balance')
  }
  if (!bank && /roic|wacc/.test(tables)) add('returns')
  const quarterly = ids.length > 0 && (/quarter/.test(title) || /quarter/.test(tables))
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
  const [industry, setIndustry] = useState<string | null>(null)
  const [sector, setSector] = useState<string | null>(null)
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
        setIndustry(data.industry || null)
        setSector(data.sector || null)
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
  return { series, earnings, industry, sector, err }
}

function BankRatios({ series }: { series: DashSeriesPoint[] }) {
  const hist = series.filter((row) => !row.forecast)
  const last = [...hist].reverse().find((row) => row.equity != null && row.equity !== 0 && row.net_income != null)
  if (!last || last.equity == null || last.net_income == null) return null
  const roe = (last.net_income / last.equity) * 100
  const margin = last.operating_margin_pct
  const efficiency = margin != null && Number.isFinite(margin) ? 100 - margin : null
  return (
    <div className={styles.bankRatios}>
      <div>Book equity ${gfMoney(last.equity)}</div>
      <div>ROE {roe.toFixed(1)}%</div>
      {efficiency != null && <div>Efficiency {efficiency.toFixed(1)}%</div>}
    </div>
  )
}

function SideCharts({
  ids,
  series,
  earnings,
  err,
  bank,
}: {
  ids: FundChartId[]
  series: DashSeriesPoint[] | null
  earnings: string | null
  err: string | null
  bank: boolean
}) {
  if (!ids.length) return null
  return (
    <aside className={styles.sectionSide}>
      {err && <p className={styles.err}>{err}</p>}
      {series && series.length > 0 && (
        <>
          <FundCharts series={series} nextEarningsDate={earnings} which={ids} layout="stack" />
          {bank && ids.includes('results') && <BankRatios series={series} />}
        </>
      )}
    </aside>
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
  const blocks = useMemo(() => groupSections(sections), [sections])
  const wantsAnnual = blocks.some((block) => {
    if (block.kind === 'statements') return true
    const picked = chartsFor(block.section, false)
    return picked.ids.length > 0 && !picked.quarterly
  })
  const wantsQuarter = blocks.some(
    (block) => block.kind === 'plain' && chartsFor(block.section, false).quarterly,
  )
  const annual = useSeries(ticker, 'annual', wantsAnnual && !!ticker)
  const quarter = useSeries(ticker, 'quarter', wantsQuarter)
  const bank = isBank(annual.industry || quarter.industry, annual.sector || quarter.sector)
  const paint = (source: string) => {
    const rendered = renderMd(source)
    return scrub ? scrubPrintEngineNames(rendered) : rendered
  }
  const prose = (section: Section, key: string, split: boolean) => (
    <div key={key}>
      {section.title && (
        <article
          className={split ? `${styles.md} ${styles.mdInSplit}` : styles.md}
          dangerouslySetInnerHTML={{ __html: paint(`# ${section.title}`) }}
        />
      )}
      {section.body && (
        <article
          className={split ? `${styles.md} ${styles.mdInSplit}` : styles.md}
          dangerouslySetInnerHTML={{ __html: paint(section.body) }}
        />
      )}
    </div>
  )
  return (
    <div>
      {blocks.map((block, index) => {
        if (block.kind === 'statements') {
          const { group } = block
          const incomeIds: FundChartId[] = bank ? ['results'] : ['results', 'margins', 'cashflow']
          return (
            <section key={`statements-${index}`} className={styles.reportSection}>
              {group.heading?.title && (
                <article className={styles.md} dangerouslySetInnerHTML={{ __html: paint(`# ${group.heading.title}`) }} />
              )}
              {group.heading?.body && (
                <article className={styles.md} dangerouslySetInnerHTML={{ __html: paint(group.heading.body) }} />
              )}
              {group.income.length > 0 && (
                <div className={styles.sectionSplit}>
                  <div>{group.income.map((section, row) => prose(section, `income-${row}`, true))}</div>
                  <SideCharts
                    ids={incomeIds}
                    series={annual.series}
                    earnings={annual.earnings}
                    err={annual.err}
                    bank={bank}
                  />
                </div>
              )}
              {group.balance && (
                <div className={styles.sectionSplit}>
                  <div>{prose(group.balance, 'balance', true)}</div>
                  <SideCharts
                    ids={['balance']}
                    series={annual.series}
                    earnings={null}
                    err={annual.err}
                    bank={false}
                  />
                </div>
              )}
            </section>
          )
        }
        const charts = chartsFor(block.section, bank)
        const section = block.section
        const hasCharts = charts.ids.length > 0
        return (
          <section key={`${section.title}-${index}`} className={styles.reportSection}>
            {hasCharts ? (
              <div className={styles.sectionSplit}>
                <div>{prose(section, 'plain', true)}</div>
                <SideCharts
                  ids={charts.ids}
                  series={charts.quarterly ? quarter.series : annual.series}
                  earnings={charts.quarterly ? null : annual.earnings}
                  err={charts.quarterly ? quarter.err : annual.err}
                  bank={bank}
                />
              </div>
            ) : (
              prose(section, 'plain', false)
            )}
          </section>
        )
      })}
    </div>
  )
}
