import { useCallback, useEffect, useMemo, useState } from 'react'
import { Button } from '@/components/ui/Button'
import { Empty, Spinner } from '@/components/ui/Empty'
import { api, downloadAuth } from '@/lib/api'
import { fmtPct, fmtUsd, fmtUsdSigned } from '@/lib/format'
import styles from './planning.module.css'

type Section = 'current' | 'long_term' | 'liability' | 'income'
type Source = 'manual' | 'managed' | 'fund'

type PlanRow = {
  id: string
  section: Section
  label: string
  amount: number | null
  yield_pct: number | null
  pnl_actual: number | null
  notes: string
  include_in_investments: boolean
  source: Source
  link_id?: string | null
  hidden: boolean
  amount_override: number | null
  live_amount?: number | null
  pnl_actual_live?: number | null
  live_as_of?: string | null
  ytd_pct?: number | null
  live?: boolean
  stale?: boolean
  commitment?: number | null
  yield_pct_live?: number | null
  capital_gains?: number | null
  capital_gains_lt?: number | null
  capital_gains_st?: number | null
  capital_gains_live?: number | null
  income_actual?: number | null
  income_live?: number | null
  realized_na?: boolean
  dividends_ytd?: number | null
}

type Computed = {
  total_assets: number
  total_liabilities: number
  net_worth: number
  investable: number
  other_income: number
  pnl_estimate: number | null
  pnl_actual: number | null
  ytd_performance: number | null
  capital_gains: number | null
  lt_gain: number | null
  st_gain: number | null
  div_int: number | null
  annual_expenses: number
  required_generation: number
  total_yield: number
  surplus: number
  gap: number
  covered: boolean | null
}

type RosterLp = {
  lp_id: string
  name?: string
  email?: string
  role?: string
  fund_count?: number
  acct_count?: number
  has_snapshot?: boolean
}

const SECTIONS: { key: Section; label: string; add: string; cls: string }[] = [
  { key: 'current', label: 'Current assets', add: '+ Add asset', cls: styles.secCurrent },
  { key: 'long_term', label: 'Long-term assets', add: '+ Add property', cls: styles.secCurrent },
  { key: 'income', label: 'Other annual income', add: '+ Add income', cls: styles.secCurrent },
  { key: 'liability', label: 'Liabilities', add: '+ Add liability', cls: styles.secLiab },
]

const LS_KEY = 'dga.lpPlanning.lpId'

type TaxLine = {
  activity_id?: string
  date?: string | null
  type?: string | null
  bucket?: string | null
  symbol?: string | null
  description?: string | null
  units?: number | null
  price?: number | null
  amount?: number | null
  fee?: number | null
}

type TaxAccount = {
  fund_id?: string | null
  fund_name?: string
  assigned_as?: string
  account_id?: string | null
  account_name?: string
  brokerage?: string | null
  ira?: boolean
  realized_na?: boolean
  missing?: boolean
  dividends?: number
  substitute_dividends?: number
  stock_dividends?: number
  interest?: number
  fees?: number
  tax_withheld?: number
  sell_proceeds?: number
  rei?: number
  return_of_capital?: number
  income_total?: number
  taxable_income?: number | null
  lines?: TaxLine[]
  by_symbol?: { symbol?: string | null; dividends?: number; interest?: number; other?: number }[]
  line_count?: number
}

type TaxYtd = {
  year: number
  as_of?: string | null
  disclaimer?: string
  totals: {
    dividends?: number
    substitute_dividends?: number
    stock_dividends?: number
    interest?: number
    fees?: number
    tax_withheld?: number
    sell_proceeds?: number
    rei?: number
    return_of_capital?: number
    income_total?: number
    taxable_income?: number | null
    line_count?: number
  }
  accounts: TaxAccount[]
}

function nid(): string {
  return crypto.randomUUID().replace(/-/g, '').slice(0, 12)
}

function moneyCls(n: number | null | undefined): string {
  if (n == null || n === 0) return ''
  return n > 0 ? styles.pos : styles.neg
}

function parseNum(raw: string): number | null {
  const t = raw.trim().replace(/[$,%\s]/g, '').replace(/^\((.+)\)$/, '-$1')
  if (!t) return null
  const n = Number(t)
  return Number.isFinite(n) ? n : null
}

function rowAmount(r: PlanRow): number {
  if (r.hidden) return 0
  if (r.amount_override != null) return r.amount_override
  if (r.source !== 'manual' && r.live_amount != null) return r.live_amount
  return r.amount ?? 0
}

function cashLike(label: string): boolean {
  const s = (label || '').toLowerCase()
  return ['cash', 'checking', 'money market', 'mmf', 'spaxx'].some((k) =>
    s.includes(k),
  )
}

function isIraRow(r: PlanRow): boolean {
  if (r.realized_na) return true
  return /\b(ira|roth|401\s*\(?k\)?|sep)\b/i.test(r.label || '')
}

function rowYield(r: PlanRow): number | null {
  if (
    cashLike(r.label) &&
    r.yield_pct_live != null &&
    (r.yield_pct == null || r.yield_pct <= 1)
  ) {
    return r.yield_pct_live
  }
  if (r.yield_pct != null) return r.yield_pct
  return r.yield_pct_live ?? null
}

function rowPnlEst(r: PlanRow): number | null {
  if (r.section === 'long_term' || r.section === 'liability') return null
  if (r.section === 'income') return rowAmount(r)
  const y = rowYield(r)
  if (y == null) return null
  return rowAmount(r) * (y / 100)
}

/** Mark-to-market YTD (unrealized + dividends). Not a tax event. */
function rowYtdPerf(r: PlanRow): number | null {
  if (r.section === 'long_term' || r.section === 'liability' || r.section === 'income')
    return null
  if (r.source !== 'manual') return r.pnl_actual_live ?? null
  return null
}

type ActualParts = {
  lt: number | null
  st: number | null
  income: number | null
}

/** Taxable actual. Dividends and interest are the Tax YTD cash. Long-term
 *  and short-term gain are typed. IRA/Roth/401k are N/A. Homes have none. */
function actualParts(r: PlanRow): ActualParts {
  const empty: ActualParts = { lt: null, st: null, income: null }
  if (r.section === 'liability' || r.section === 'long_term' || isIraRow(r)) return empty
  if (r.section === 'income') return { ...empty, income: rowAmount(r) }
  return {
    lt: r.capital_gains_lt ?? null,
    st: r.capital_gains_st ?? null,
    income: r.income_actual != null ? r.income_actual : (r.income_live ?? null),
  }
}

function partsTotal(p: ActualParts): number | null {
  const vals = [p.lt, p.st, p.income].filter((v) => v != null) as number[]
  if (!vals.length) return null
  return vals.reduce((s, v) => s + v, 0)
}

function sheetCols(pct: boolean, yld: boolean, ytd: boolean): number {
  return 8 + (pct ? 1 : 0) + (yld ? 2 : 0) + (ytd ? 1 : 0)
}

function taxRollup(t: {
  lt_gain: number | null
  st_gain: number | null
  div_int: number | null
}): number | null {
  const vals = [t.lt_gain, t.st_gain, t.div_int].filter((v) => v != null) as number[]
  if (!vals.length) return null
  return vals.reduce((s, v) => s + v, 0)
}

function compute(rows: PlanRow[], expenses: number): Computed {
  let assets = 0
  let liabilities = 0
  let investable = 0
  let income = 0
  let invEst = 0
  let invAct = 0
  let capGains = 0
  let ltTot = 0
  let stTot = 0
  let incTot = 0
  let hasEst = false
  let hasAct = false
  let hasCap = false
  let hasLt = false
  let hasSt = false
  let hasInc = false
  for (const r of rows) {
    if (r.hidden) continue
    const amt = rowAmount(r)
    if (r.section === 'liability') {
      liabilities += amt
      continue
    }
    if (r.section === 'income') {
      income += amt
    } else {
      assets += amt
      if (r.include_in_investments) investable += amt
      const est = rowPnlEst(r)
      if (est != null) {
        invEst += est
        hasEst = true
      }
      const ytd = rowYtdPerf(r)
      if (ytd != null) {
        invAct += ytd
        hasAct = true
      }
    }
    const p = actualParts(r)
    const cg = partsTotal(p)
    if (cg != null) {
      capGains += cg
      hasCap = true
    }
    if (p.lt != null) {
      ltTot += p.lt
      hasLt = true
    }
    if (p.st != null) {
      stTot += p.st
      hasSt = true
    }
    if (p.income != null) {
      incTot += p.income
      hasInc = true
    }
  }
  const required = Math.max(0, expenses - income)
  const invMark = hasAct ? invAct : invEst
  return {
    total_assets: assets,
    total_liabilities: liabilities,
    net_worth: assets - liabilities,
    investable,
    other_income: income,
    pnl_estimate: hasEst || income ? invEst + income : null,
    pnl_actual: hasCap ? capGains : null,
    ytd_performance: hasAct ? invAct : null,
    capital_gains: hasCap ? capGains : null,
    lt_gain: hasLt ? ltTot : null,
    st_gain: hasSt ? stTot : null,
    div_int: hasInc ? incTot : null,
    annual_expenses: expenses,
    required_generation: required,
    total_yield: invMark + income,
    surplus: invMark + income - expenses,
    gap: required - invMark,
    covered: expenses ? required - invMark <= 0.01 : null,
  }
}

function formatShown(value: number | null | undefined, kind?: 'usd' | 'pct'): string {
  if (value == null || Number.isNaN(Number(value))) return ''
  if (kind === 'pct') {
    const n = Number(value)
    const body = Number.isInteger(n) ? String(n) : n.toFixed(2).replace(/0+$/, '').replace(/\.$/, '')
    return `${body}%`
  }
  return new Intl.NumberFormat('en-US', {
    maximumFractionDigits: 2,
    minimumFractionDigits: 0,
  }).format(Number(value))
}

function NumCell(props: {
  value: number | null | undefined
  onChange: (v: number | null) => void
  disabled?: boolean
  kind?: 'usd' | 'pct'
  placeholder?: string
}) {
  const [focus, setFocus] = useState(false)
  const [text, setText] = useState('')
  const shown = formatShown(props.value, props.kind)
  const edit = props.value == null ? '' : String(props.value)

  return (
    <input
      className={`${styles.num} ${props.kind === 'pct' ? styles.yieldNum : ''}`}
      readOnly={props.disabled}
      value={focus ? text : shown}
      placeholder={props.placeholder || ''}
      inputMode="decimal"
      onFocus={() => {
        if (props.disabled) return
        setText(edit)
        setFocus(true)
      }}
      onChange={(e) => setText(e.target.value)}
      onBlur={() => {
        setFocus(false)
        if (!props.disabled) props.onChange(parseNum(text))
      }}
    />
  )
}

export function LpPlanning() {
  const [roster, setRoster] = useState<RosterLp[]>([])
  const [lpId, setLpId] = useState(() => sessionStorage.getItem(LS_KEY) || '')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [status, setStatus] = useState('')
  const [title, setTitle] = useState('')
  const [asOf, setAsOf] = useState('')
  const [notes, setNotes] = useState('')
  const [expenses, setExpenses] = useState<number | null>(0)
  const [rows, setRows] = useState<PlanRow[]>([])
  const [dirty, setDirty] = useState(false)
  const [showHidden, setShowHidden] = useState(false)
  const [showPctTot, setShowPctTot] = useState(false)
  const [showYield, setShowYield] = useState(false)
  const [showYtd, setShowYtd] = useState(false)
  const [seeded, setSeeded] = useState(false)
  const [unmatched, setUnmatched] = useState<string[]>([])
  const [pdfBusy, setPdfBusy] = useState(false)
  const [mailBusy, setMailBusy] = useState(false)
  const [mailOpen, setMailOpen] = useState(false)
  const [mailTo, setMailTo] = useState('')
  const [taxOpen, setTaxOpen] = useState(false)
  const [taxBusy, setTaxBusy] = useState(false)
  const [tax, setTax] = useState<TaxYtd | null>(null)
  const [taxErr, setTaxErr] = useState<string | null>(null)
  const [taxExpand, setTaxExpand] = useState<Record<string, boolean>>({})
  const [updatedAt, setUpdatedAt] = useState('')
  const [updatedBy, setUpdatedBy] = useState<{
    name?: string
    email?: string
    role?: string
  } | null>(null)

  const loadRoster = useCallback(async () => {
    const d = await api<{ lps?: RosterLp[] }>('/api/v2/gp/lp-planning')
    setRoster(d.lps || [])
    return d.lps || []
  }, [])

  const loadSnap = useCallback(async (id: string) => {
    if (!id) {
      setRows([])
      setTitle('')
      setLoading(false)
      return
    }
    setErr(null)
    setLoading(true)
    try {
      const d = await api<{
        snapshot: {
          title?: string
          as_of?: string
          notes?: string
          annual_expenses?: number
          rows?: PlanRow[]
          seeded?: boolean
          updated_at?: string
          updated_by?: { name?: string; email?: string; role?: string }
        }
        live?: { unmatched_accounts?: string[] }
      }>(`/api/v2/gp/lp-planning/${encodeURIComponent(id)}`)
      const s = d.snapshot || {}
      setTitle(s.title || '')
      setAsOf(s.as_of || new Date().toISOString().slice(0, 10))
      setNotes(s.notes || '')
      setExpenses(s.annual_expenses ?? 0)
      setRows(s.rows || [])
      setSeeded(Boolean(s.seeded))
      setUnmatched(d.live?.unmatched_accounts || [])
      setUpdatedAt(s.updated_at || '')
      setUpdatedBy(s.updated_by || null)
      setDirty(false)
      setStatus('')
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not load snapshot')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      try {
        const list = await loadRoster()
        if (cancelled) return
        const saved = sessionStorage.getItem(LS_KEY) || ''
        const pick =
          (saved && list.some((x) => x.lp_id === saved) ? saved : '') ||
          list[0]?.lp_id ||
          ''
        setLpId(pick)
        if (pick) sessionStorage.setItem(LS_KEY, pick)
      } catch (e) {
        if (!cancelled) {
          setErr(e instanceof Error ? e.message : 'Could not load LP roster')
          setLoading(false)
        }
      }
    })()
    return () => {
      cancelled = true
    }
  }, [loadRoster])

  useEffect(() => {
    setMailOpen(false)
    if (!lpId) {
      setLoading(false)
      return
    }
    void loadSnap(lpId)
  }, [lpId, loadSnap])

  const lastSaved = useMemo(() => {
    if (!updatedAt && !updatedBy) return ''
    const who = updatedBy?.name || updatedBy?.email || ''
    const role = (updatedBy?.role || '').toUpperCase()
    let when = updatedAt
    try {
      if (updatedAt) {
        const raw =
          /Z$|[+-]\d\d:\d\d$/.test(updatedAt) ? updatedAt : `${updatedAt}Z`
        const d = new Date(raw)
        if (!Number.isNaN(d.getTime())) {
          when = d.toLocaleString('en-US', {
            month: 'short',
            day: 'numeric',
            hour: 'numeric',
            minute: '2-digit',
          })
        }
      }
    } catch {
      /* keep raw */
    }
    const whoBit = who ? `${who}${role ? ` (${role})` : ''}` : ''
    return [whoBit, when].filter(Boolean).join(' · ')
  }, [updatedAt, updatedBy])

  const mark = (next: PlanRow[] | ((r: PlanRow[]) => PlanRow[])) => {
    setRows(next)
    setDirty(true)
  }

  const patch = (id: string, partial: Partial<PlanRow>) => {
    mark((rs) => rs.map((r) => (r.id === id ? { ...r, ...partial } : r)))
  }

  const addRow = (section: Section) => {
    mark((rs) => {
      const n = rs.filter((r) => r.section === section && !r.hidden).length
      const labels: Record<Section, string> = {
        current: n ? `Other asset ${n}` : 'Other asset',
        long_term: n ? `Property ${n + 1} (FMV)` : 'Real estate (FMV)',
        liability: n ? `Liability ${n + 1}` : 'Mortgage / property debt',
        income: n ? `Income source ${n + 1}` : 'Social Security (annual)',
      }
      return [
        ...rs,
        {
          id: nid(),
          section,
          label: labels[section],
          amount: null,
          yield_pct: null,
          pnl_actual: null,
          notes: '',
          include_in_investments: section === 'current',
          source: 'manual' as const,
          link_id: null,
          hidden: false,
          amount_override: null,
          capital_gains: null,
          capital_gains_lt: null,
          capital_gains_st: null,
          income_actual: null,
        },
      ]
    })
  }

  const removeRow = (r: PlanRow) => {
    patch(r.id, { hidden: true })
  }

  const deleteRow = (r: PlanRow) => {
    if (r.source !== 'manual') return
    mark((rs) => rs.filter((x) => x.id !== r.id))
  }

  const save = async () => {
    if (!lpId) return
    setBusy(true)
    setErr(null)
    try {
      const body = {
        title,
        as_of: asOf,
        notes,
        annual_expenses: expenses ?? 0,
        rows: rows.map((r) => ({
          id: r.id,
          section: r.section,
          label: r.label,
          amount: r.amount,
          yield_pct: r.yield_pct,
          pnl_actual: r.pnl_actual,
          notes: r.notes,
          include_in_investments: r.include_in_investments,
          source: r.source,
          link_id: r.link_id,
          hidden: r.hidden,
          amount_override: r.amount_override,
          capital_gains: r.capital_gains,
          capital_gains_lt: r.capital_gains_lt,
          capital_gains_st: r.capital_gains_st,
          income_actual: r.income_actual,
        })),
      }
      const d = await api<{
        snapshot: {
          title?: string
          as_of?: string
          notes?: string
          annual_expenses?: number
          rows?: PlanRow[]
          updated_at?: string
          updated_by?: { name?: string; email?: string; role?: string }
        }
      }>(`/api/v2/gp/lp-planning/${encodeURIComponent(lpId)}`, {
        method: 'PUT',
        body: JSON.stringify(body),
      })
      const s = d.snapshot || {}
      setRows(s.rows || rows)
      setDirty(false)
      setSeeded(false)
      setUpdatedAt(s.updated_at || '')
      setUpdatedBy(s.updated_by || null)
      setStatus('Saved — this is the version the LP sees')
      await loadRoster()
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Save failed')
    } finally {
      setBusy(false)
    }
  }

  const flushIfDirty = async () => {
    if (!dirty) return true
    if (!confirm('Save the snapshot first so the PDF matches what you see?')) return false
    await save()
    return true
  }

  const downloadPdf = async () => {
    if (!lpId) return
    if (!(await flushIfDirty())) return
    setPdfBusy(true)
    setErr(null)
    try {
      await downloadAuth(
        `/api/v2/gp/lp-planning/${encodeURIComponent(lpId)}/pdf`,
        'DGA_Planning.pdf',
      )
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'PDF failed')
    } finally {
      setPdfBusy(false)
    }
  }

  const openTaxYtd = async () => {
    if (!lpId) return
    setTaxOpen(true)
    setTaxBusy(true)
    setTaxErr(null)
    try {
      const d = await api<TaxYtd>(
        `/api/v2/gp/lp-planning/${encodeURIComponent(lpId)}/tax-ytd`,
      )
      setTax(d)
      setRows((prev) =>
        prev.map((r) => {
          if (r.source !== 'managed' || !r.link_id) return r
          const accts = (d.accounts || []).filter((a) => a.fund_id === r.link_id)
          if (!accts.length) return r
          if (accts.some((a) => a.ira || a.realized_na)) {
            return { ...r, income_live: null, realized_na: true }
          }
          const income = accts.reduce(
            (s, a) =>
              s +
              (a.dividends || 0) +
              (a.substitute_dividends || 0) +
              (a.stock_dividends || 0) +
              (a.interest || 0),
            0,
          )
          return { ...r, income_live: Math.round(income * 100) / 100 }
        }),
      )
      setStatus(
        'Div / int is this year’s Tax YTD dividends and interest. Type long-term and short-term gain — those stay your figures.',
      )
      const expand: Record<string, boolean> = {}
      const accts = d.accounts || []
      accts.forEach((a, i) => {
        const key = a.account_id || a.fund_id || String(i)
        expand[key] = accts.length <= 4
      })
      setTaxExpand(expand)
    } catch (e) {
      setTaxErr(e instanceof Error ? e.message : 'Tax YTD failed')
      setTax(null)
    } finally {
      setTaxBusy(false)
    }
  }

  const openMail = async () => {
    if (!lpId) return
    if (mailOpen) {
      setMailOpen(false)
      return
    }
    if (!(await flushIfDirty())) return
    const def = roster.find((x) => x.lp_id === lpId)?.email || ''
    setMailTo(def)
    setMailOpen(true)
    setErr(null)
    setStatus('')
  }

  const emailPdf = async () => {
    if (!lpId) return
    const to = mailTo.trim()
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(to)) {
      setErr('Enter a recipient email address. Nothing was sent.')
      return
    }
    if (
      !confirm(
        `Send this planning snapshot PDF to ${to}?\n\nNothing will be sent unless you confirm.`,
      )
    ) {
      return
    }
    setMailBusy(true)
    setErr(null)
    try {
      await api(`/api/v2/gp/lp-planning/${encodeURIComponent(lpId)}/email`, {
        method: 'POST',
        body: JSON.stringify({ to }),
      })
      setStatus(`Emailed ${to}`)
      setMailOpen(false)
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Email failed')
    } finally {
      setMailBusy(false)
    }
  }

  const totals = useMemo(() => compute(rows, expenses ?? 0), [rows, expenses])
  const selected = roster.find((x) => x.lp_id === lpId)
  const hiddenCount = rows.filter((r) => r.hidden).length

  const pctTot = (r: PlanRow) => {
    const amt = rowAmount(r)
    if (!totals.total_assets) return null
    if (r.section !== 'current' && r.section !== 'long_term' && r.section !== 'liability')
      return null
    if (r.hidden) return null
    return (amt / totals.total_assets) * 100
  }

  if (!roster.length && !loading && !err) {
    return (
      <Empty
        title="No LPs in Settings"
        sub="Create an LP under Settings → Users, then assign managed accounts and fund memberships. The LP can edit the same worksheet; the latest save is what both of you see."
      />
    )
  }

  return (
    <div className={styles.wrap}>
      <div className={styles.toolbar}>
        <label className={styles.field}>
          <span className={styles.lbl}>Limited partner</span>
          <select
            className={styles.select}
            value={lpId}
            onChange={(e) => {
              const v = e.target.value
              if (dirty && !confirm('Discard unsaved planning changes?')) return
              setLpId(v)
              sessionStorage.setItem(LS_KEY, v)
            }}
          >
            {!lpId && <option value="">Select LP…</option>}
            {roster.map((u) => (
              <option key={u.lp_id} value={u.lp_id}>
                {u.name || u.email || u.lp_id}
                {u.role === 'gp' ? '  ·  GP' : ''}
                {u.acct_count || u.fund_count
                  ? `  ·  ${u.acct_count || 0} SMA / ${u.fund_count || 0} fund`
                  : ''}
                {u.has_snapshot ? '  ·  saved' : ''}
              </option>
            ))}
          </select>
        </label>
        <label className={styles.field}>
          <span className={styles.lbl}>Snapshot name</span>
          <input
            className={`${styles.input} ${styles.titleIn}`}
            value={title}
            onChange={(e) => {
              setTitle(e.target.value)
              setDirty(true)
            }}
            placeholder="Retirement base case"
          />
        </label>
        <label className={styles.field}>
          <span className={styles.lbl}>As of</span>
          <input
            className={`${styles.input} ${styles.dateIn}`}
            type="date"
            value={asOf}
            onChange={(e) => {
              setAsOf(e.target.value)
              setDirty(true)
            }}
          />
        </label>
        <label className={styles.field}>
          <span className={styles.lbl}>Annual expenses</span>
          <div className={styles.expIn}>
            <NumCell
              value={expenses}
              onChange={(v) => {
                setExpenses(v)
                setDirty(true)
              }}
              placeholder="200000"
            />
          </div>
        </label>
        <div className={styles.actions}>
          {hiddenCount > 0 && (
            <label className={styles.showHidden}>
              <input
                type="checkbox"
                checked={showHidden}
                onChange={(e) => setShowHidden(e.target.checked)}
              />
              Show hidden lines ({hiddenCount})
            </label>
          )}
          <Button
            size="sm"
            variant="secondary"
            disabled={!lpId || taxBusy}
            onClick={() => void openTaxYtd()}
          >
            {taxBusy ? 'Tax YTD…' : 'Tax info YTD'}
          </Button>
          <Button
            size="sm"
            variant="secondary"
            disabled={!lpId || pdfBusy}
            onClick={() => void downloadPdf()}
          >
            {pdfBusy ? 'PDF…' : 'PDF'}
          </Button>
          <Button
            size="sm"
            variant="secondary"
            disabled={!lpId || mailBusy}
            onClick={() => void openMail()}
          >
            {mailOpen ? 'Cancel email' : 'Email'}
          </Button>
          <Button
            size="sm"
            variant="primary"
            disabled={busy || !lpId || !dirty}
            onClick={() => void save()}
          >
            {busy ? 'Saving…' : 'Save snapshot'}
          </Button>
        </div>
      </div>

      {mailOpen && (
        <div className={styles.mailBar} data-print="hide">
          <label className={styles.field}>
            <span className={styles.lbl}>Send PDF to</span>
            <input
              className={styles.input}
              type="email"
              autoFocus
              autoComplete="email"
              placeholder="name@example.com"
              value={mailTo}
              onChange={(e) => setMailTo(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  void emailPdf()
                }
                if (e.key === 'Escape') setMailOpen(false)
              }}
            />
          </label>
          <p className={styles.mailNote}>
            Enter the recipient, then confirm. This does not send until you
            confirm.
          </p>
          <Button
            size="sm"
            variant="secondary"
            disabled={mailBusy}
            onClick={() => setMailOpen(false)}
          >
            Cancel
          </Button>
          <Button
            size="sm"
            variant="primary"
            disabled={mailBusy || !mailTo.trim()}
            onClick={() => void emailPdf()}
          >
            {mailBusy ? 'Sending…' : 'Send PDF'}
          </Button>
        </div>
      )}

      {err && <div className={styles.callout}>{err}</div>}
      {status && !dirty && <div className={styles.statusOk}>{status}</div>}
      {lastSaved && !dirty && (
        <p className={styles.status}>Last saved by {lastSaved}. Same version the LP sees.</p>
      )}
      {seeded && (
        <p className={styles.status}>
          Starter lines added — edit amounts or delete anything you don’t need.
          Every Settings SMA should appear under Current assets. Use{' '}
          <strong>+ Add property</strong> for each real-estate line (FMV here,
          mortgage under Liabilities).
        </p>
      )}
      {unmatched.length > 0 && (
        <div className={`${styles.callout} ${styles.calloutNeed}`}>
          Settings names with no matching SMA book:{' '}
          {unmatched.join(', ')}. Check the account name in Settings, or keep the
          line and type an amount.
        </div>
      )}

      {!lpId ? (
        <div className={styles.emptyPick}>Pick an LP to open their planning snapshot.</div>
      ) : loading ? (
        <Spinner label="Loading snapshot…" />
      ) : (
        <>
          <div
            className={`${styles.callout} ${
              totals.covered ? styles.calloutOk : styles.calloutMuted
            }`}
          >
            <span className={styles.calloutK}>Strategy number</span>
            <span className={styles.calloutV}>
              {fmtUsd(totals.required_generation)}
            </span>
            <span>
              {selected?.name ? `${selected.name}: ` : ''}
              generate this much from the investable book so household expenses
              are covered after other income
              {totals.other_income ? ` (${fmtUsd(totals.other_income)})` : ''}.
              {totals.covered
                ? ' Current yield covers the nut.'
                : totals.gap > 0
                  ? ` Short ${fmtUsd(totals.gap)}.`
                  : ''}
            </span>
          </div>

          <div className={styles.sheet}>
            <div className={styles.tableWrap}>
              <table className={styles.table}>
                <colgroup>
                  <col />
                  <col />
                  <col />
                  {showPctTot ? <col /> : null}
                  {showYield ? <col className={styles.colYield} /> : null}
                  {showYield ? <col /> : null}
                  <col className={styles.colAct} />
                  <col className={styles.colAct} />
                  <col className={styles.colAct} />
                  <col />
                  {showYtd ? <col className={styles.colYtd} /> : null}
                  <col />
                </colgroup>
                <thead>
                  <tr>
                    <th>Line</th>
                    <th>Inv</th>
                    <th>
                      Amount
                      {!showPctTot && (
                        <button
                          type="button"
                          className={styles.pctToggle}
                          onClick={() => setShowPctTot(true)}
                          title="Show % of total"
                        >
                          % Tot
                        </button>
                      )}
                      {!showYield && (
                        <button
                          type="button"
                          className={styles.pctToggle}
                          onClick={() => setShowYield(true)}
                          title="Show yield and P&L estimate"
                        >
                          Yield
                        </button>
                      )}
                      {!showYtd && (
                        <button
                          type="button"
                          className={styles.pctToggle}
                          onClick={() => setShowYtd(true)}
                          title="Show unrealized YTD performance"
                        >
                          YTD
                        </button>
                      )}
                    </th>
                    {showPctTot && (
                      <th>
                        <button
                          type="button"
                          className={styles.pctToggle}
                          onClick={() => setShowPctTot(false)}
                          title="Hide % of total"
                          aria-expanded
                        >
                          % Tot
                        </button>
                      </th>
                    )}
                    {showYield && (
                      <>
                        <th className={styles.colYield}>
                          <button
                            type="button"
                            className={styles.pctToggle}
                            onClick={() => setShowYield(false)}
                            title="Hide yield and P&L estimate"
                            aria-expanded
                          >
                            Yield %
                          </button>
                        </th>
                        <th>P&amp;L est</th>
                      </>
                    )}
                    <th className={styles.colAct}>LT gain</th>
                    <th className={styles.colAct}>ST gain</th>
                    <th className={styles.colAct}>Div / int</th>
                    <th>Notes</th>
                    {showYtd && (
                      <th className={styles.colYtd}>
                        <button
                          type="button"
                          className={styles.pctToggle}
                          onClick={() => setShowYtd(false)}
                          title="Hide unrealized YTD performance"
                          aria-expanded
                        >
                          YTD performance
                          <br />
                          (unrealized)
                        </button>
                      </th>
                    )}
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {SECTIONS.map((sec) => {
                    const list = rows.filter(
                      (r) => r.section === sec.key && (showHidden || !r.hidden),
                    )
                    const sub = list.reduce(
                      (s, r) => s + (r.hidden ? 0 : rowAmount(r)),
                      0,
                    )
                    return (
                      <SectionBlock
                        key={sec.key}
                        sec={sec}
                        rows={list}
                        subtotal={sub}
                        pctTot={pctTot}
                        showPctTot={showPctTot}
                        showYield={showYield}
                        showYtd={showYtd}
                        onAdd={() => addRow(sec.key)}
                        onPatch={patch}
                        onRemove={removeRow}
                        onDelete={deleteRow}
                      />
                    )
                  })}
                  <tr className={styles.tot}>
                    <td>Total assets</td>
                    <td />
                    <td style={{ textAlign: 'right' }}>{fmtUsd(totals.total_assets)}</td>
                    {showPctTot && <td className={styles.cellMuted}>100%</td>}
                    {showYield && <td />}
                    {showYield && (
                      <td className={styles.numAlign}>{fmtUsd(totals.pnl_estimate)}</td>
                    )}
                    <td className={`${styles.numAlign} ${styles.colAct}`}>
                      {fmtUsd(totals.lt_gain)}
                    </td>
                    <td className={`${styles.numAlign} ${styles.colAct}`}>
                      {fmtUsd(totals.st_gain)}
                    </td>
                    <td className={`${styles.numAlign} ${styles.colAct}`}>
                      {fmtUsd(totals.div_int)}
                    </td>
                    <td className={styles.numAlign}>
                      {taxRollup(totals) != null && (
                        <span
                          className={styles.taxRoll}
                          title="Long-term gain + short-term gain + dividends and interest"
                        >
                          {fmtUsd(taxRollup(totals))}
                        </span>
                      )}
                      {totals.other_income ? (
                        <span className={styles.cellMuted}> (Income ytd)</span>
                      ) : null}
                    </td>
                    {showYtd && (
                      <td className={styles.numAlign}>{fmtUsd(totals.ytd_performance)}</td>
                    )}
                    <td />
                  </tr>
                  <tr className={styles.tot}>
                    <td>Total liabilities</td>
                    <td />
                    <td style={{ textAlign: 'right' }}>
                      {fmtUsd(totals.total_liabilities)}
                    </td>
                    {showPctTot && <td />}
                    {showYield && <td />}
                    {showYield && <td />}
                    <td className={styles.colAct} />
                    <td className={styles.colAct} />
                    <td className={styles.colAct} />
                    <td />
                    {showYtd && <td />}
                    <td />
                  </tr>
                  <tr className={styles.eq}>
                    <td>Equity / net worth</td>
                    <td />
                    <td style={{ textAlign: 'right' }}>{fmtUsd(totals.net_worth)}</td>
                    <td
                      colSpan={sheetCols(showPctTot, showYield, showYtd) - 3}
                      className={styles.cellMuted}
                      style={{ textAlign: 'left' }}
                    >
                      Investable {fmtUsd(totals.investable)} · other income{' '}
                      {fmtUsd(totals.other_income)} · expenses{' '}
                      {fmtUsd(totals.annual_expenses)}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <label className={styles.strategy}>
            <span className={styles.lbl}>Planning notes (shared with the LP)</span>
            <textarea
              value={notes}
              onChange={(e) => {
                setNotes(e.target.value)
                setDirty(true)
              }}
              placeholder="Shared worksheet — growth vs income sleeve, liquidity needs, when Social Security starts, property details, tax lots to avoid. Latest save is what both of you see."
            />
          </label>
        </>
      )}

      {taxOpen && (
        <TaxYtdModal
          name={selected?.name || lpId}
          tax={tax}
          busy={taxBusy}
          err={taxErr}
          expand={taxExpand}
          onToggle={(key) =>
            setTaxExpand((prev) => ({ ...prev, [key]: !prev[key] }))
          }
          onClose={() => setTaxOpen(false)}
        />
      )}
    </div>
  )
}

function TaxYtdModal(props: {
  name: string
  tax: TaxYtd | null
  busy: boolean
  err: string | null
  expand: Record<string, boolean>
  onToggle: (key: string) => void
  onClose: () => void
}) {
  const t = props.tax
  const tot = t?.totals
  return (
    <div
      className={styles.overlay}
      role="presentation"
      onClick={props.onClose}
    >
      <div
        className={styles.taxModal}
        role="dialog"
        aria-modal="true"
        aria-label="Tax info YTD"
        onClick={(e) => e.stopPropagation()}
      >
        <header className={styles.taxHead}>
          <div>
            <h3>Tax info YTD</h3>
            <p>
              {props.name}
              {t ? `  ·  ${t.year}` : ''}
              {t?.as_of
                ? `  ·  synced ${t.as_of.slice(0, 10)}`
                : ''}
            </p>
          </div>
          <button
            type="button"
            className={styles.modalClose}
            onClick={props.onClose}
            aria-label="Close"
          >
            ×
          </button>
        </header>
        {props.busy ? (
          <Spinner label="Loading Fidelity tax YTD…" />
        ) : props.err ? (
          <div className={styles.callout}>{props.err}</div>
        ) : !t ? (
          <p className={styles.hint}>No tax YTD yet.</p>
        ) : (
          <>
            <p className={styles.taxDisc}>{t.disclaimer}</p>
            <div className={styles.taxKpis}>
              <div className={styles.kpi}>
                <div className={styles.kpiLabel}>Taxable income</div>
                <div className={`${styles.kpiVal} ${moneyCls(tot?.taxable_income)}`}>
                  {tot?.taxable_income == null ? 'N/A' : fmtUsd(tot.taxable_income, 0)}
                </div>
                <div className={styles.kpiHint}>Div + interest, excluding IRA</div>
              </div>
              <div className={styles.kpi}>
                <div className={styles.kpiLabel}>Dividends</div>
                <div className={`${styles.kpiVal} ${moneyCls(tot?.dividends)}`}>
                  {fmtUsd(tot?.dividends ?? 0, 0)}
                </div>
                <div className={styles.kpiHint}>
                  {tot?.substitute_dividends
                    ? `incl. PIL ${fmtUsd(tot.substitute_dividends, 0)}`
                    : 'Cash + stock + PIL'}
                </div>
              </div>
              <div className={styles.kpi}>
                <div className={styles.kpiLabel}>Interest</div>
                <div className={`${styles.kpiVal} ${moneyCls(tot?.interest)}`}>
                  {fmtUsd(tot?.interest ?? 0, 0)}
                </div>
              </div>
              <div className={styles.kpi}>
                <div className={styles.kpiLabel}>Fees / tax withheld</div>
                <div className={styles.kpiVal}>
                  {fmtUsd(tot?.fees ?? 0, 0)}
                  <span className={styles.kpiHint}>
                    {' '}
                    / {fmtUsd(tot?.tax_withheld ?? 0, 0)}
                  </span>
                </div>
              </div>
              <div className={styles.kpi}>
                <div className={styles.kpiLabel}>Sell proceeds</div>
                <div className={styles.kpiVal}>
                  {fmtUsd(tot?.sell_proceeds ?? 0, 0)}
                </div>
                <div className={styles.kpiHint}>Gross cash in — not gain vs cost</div>
              </div>
            </div>
            {(t.accounts || []).map((a, i) => {
              const key = a.account_id || a.fund_id || String(i)
              const open = !!props.expand[key]
              const title =
                a.assigned_as || a.account_name || a.fund_name || 'Account'
              return (
                <section key={key} className={styles.taxAcct}>
                  <button
                    type="button"
                    className={styles.taxAcctHead}
                    onClick={() => props.onToggle(key)}
                  >
                    <span>
                      {title}
                      {a.ira ? (
                        <span className={styles.badgeIra}>IRA · N/A</span>
                      ) : null}
                      {a.missing ? (
                        <span className={styles.badgeMiss}>no SnapTrade</span>
                      ) : null}
                    </span>
                    <span className={styles.taxAcctSum}>
                      {a.ira
                        ? 'Not currently taxable'
                        : fmtUsd(a.income_total ?? 0, 0)}
                      <span className={styles.chev}>{open ? '▾' : '▸'}</span>
                    </span>
                  </button>
                  {open && (
                    <div className={styles.taxAcctBody}>
                      {a.missing ? (
                        <p className={styles.hint}>
                          This SMA is on the planning sheet but has no Fidelity
                          activity through SnapTrade yet.
                        </p>
                      ) : (
                        <>
                          <div className={styles.taxMini}>
                            <span>Div {fmtUsd(a.dividends ?? 0, 2)}</span>
                            <span>Int {fmtUsd(a.interest ?? 0, 2)}</span>
                            <span>Fees {fmtUsd(a.fees ?? 0, 2)}</span>
                            <span>Tax {fmtUsd(a.tax_withheld ?? 0, 2)}</span>
                            <span>Sells {fmtUsd(a.sell_proceeds ?? 0, 0)}</span>
                            {(a.rei ?? 0) !== 0 && (
                              <span>Reinvested {fmtUsd(a.rei ?? 0, 2)}</span>
                            )}
                            {(a.return_of_capital ?? 0) !== 0 && (
                              <span>ROC {fmtUsd(a.return_of_capital ?? 0, 2)}</span>
                            )}
                          </div>
                          {(a.by_symbol || []).length > 0 && (
                            <p className={styles.taxSyms}>
                              {(a.by_symbol || []).slice(0, 8).map((s) => (
                                <span key={s.symbol || 'none'}>
                                  {s.symbol || '—'}{' '}
                                  {fmtUsd(
                                    (s.dividends || 0) + (s.interest || 0) + (s.other || 0),
                                    0,
                                  )}
                                </span>
                              ))}
                            </p>
                          )}
                          <div className={styles.taxLinesWrap}>
                            <table className={styles.taxLines}>
                              <thead>
                                <tr>
                                  <th>Date</th>
                                  <th>Type</th>
                                  <th>Symbol</th>
                                  <th>Description</th>
                                  <th>Amount</th>
                                </tr>
                              </thead>
                              <tbody>
                                {(a.lines || []).length === 0 ? (
                                  <tr>
                                    <td colSpan={5} className={styles.cellMuted}>
                                      No dividend, interest, fee, tax, or sell
                                      activity this year.
                                    </td>
                                  </tr>
                                ) : (
                                  (a.lines || []).map((ln) => (
                                    <tr key={ln.activity_id || `${ln.date}-${ln.symbol}-${ln.type}`}>
                                      <td>{ln.date || ''}</td>
                                      <td>{ln.type || ln.bucket || ''}</td>
                                      <td>{ln.symbol || ''}</td>
                                      <td>{ln.description || ''}</td>
                                      <td className={`${styles.numAlign} ${moneyCls(ln.amount)}`}>
                                        {fmtUsdSigned(ln.amount, 2)}
                                      </td>
                                    </tr>
                                  ))
                                )}
                              </tbody>
                            </table>
                          </div>
                        </>
                      )}
                    </div>
                  )}
                </section>
              )
            })}
            {(!t.accounts || t.accounts.length === 0) && (
              <p className={styles.hint}>
                No SnapTrade SMAs on this planning snapshot. Morning sync
                fills tax YTD after Fidelity accounts are assigned.
              </p>
            )}
          </>
        )}
      </div>
    </div>
  )
}

function TaxEdit(props: {
  shown: number | null
  live: number | null
  overridden: boolean
  onChange: (v: number | null) => void
  liveLabel?: string
}) {
  return (
    <>
      <NumCell
        value={props.shown}
        onChange={(v) => {
          if (props.live != null && v != null && Math.abs(v - props.live) < 0.005) props.onChange(null)
          else props.onChange(v)
        }}
      />
      {props.overridden && props.live != null && (
        <button type="button" className={styles.ovHint} onClick={() => props.onChange(null)}>
          {props.liveLabel || 'Tax YTD'} {fmtUsd(props.live)}
        </button>
      )}
    </>
  )
}

function SectionBlock(props: {
  sec: { key: Section; label: string; add: string; cls: string }
  rows: PlanRow[]
  subtotal: number
  pctTot: (r: PlanRow) => number | null
  showPctTot: boolean
  showYield: boolean
  showYtd: boolean
  onAdd: () => void
  onPatch: (id: string, p: Partial<PlanRow>) => void
  onRemove: (r: PlanRow) => void
  onDelete: (r: PlanRow) => void
}) {
  return (
    <>
      <tr className={`${styles.secRow} ${props.sec.cls}`}>
        <td colSpan={sheetCols(props.showPctTot, props.showYield, props.showYtd)}>
          {props.sec.label}
          <span style={{ fontWeight: 600, marginLeft: 10, textTransform: 'none' }}>
            {fmtUsd(props.subtotal)}
          </span>
          <button type="button" className={styles.secAdd} onClick={props.onAdd}>
            {props.sec.add}
          </button>
          {props.sec.key === 'long_term' && (
            <span style={{ fontWeight: 500, marginLeft: 8, textTransform: 'none', letterSpacing: 0 }}>
              one line per property
            </span>
          )}
        </td>
      </tr>
      {props.rows.map((r) => {
        const linked = r.source !== 'manual'
        const amtLocked = linked && r.amount_override == null
        const badge =
          r.stale
            ? { cls: styles.badgeStale, text: 'stale' }
            : r.source === 'managed'
              ? { cls: styles.badge, text: 'SMA' }
              : r.source === 'fund'
                ? { cls: `${styles.badge} ${styles.badgeFund}`, text: 'FUND' }
                : null
        const ytdPerf = rowYtdPerf(r)
        const parts = actualParts(r)
        const est = rowPnlEst(r)
        return (
          <tr key={r.id} className={r.hidden ? styles.hiddenRow : undefined}>
            <td>
              <div className={styles.line}>
                {badge && <span className={badge.cls}>{badge.text}</span>}
                <input
                  className={styles.lineIn}
                  value={r.label}
                  onChange={(e) => props.onPatch(r.id, { label: e.target.value })}
                />
              </div>
            </td>
            <td>
              {r.section !== 'income' && r.section !== 'liability' ? (
                <input
                  className={styles.check}
                  type="checkbox"
                  title="Count in investable book"
                  checked={r.include_in_investments}
                  onChange={(e) =>
                    props.onPatch(r.id, { include_in_investments: e.target.checked })
                  }
                />
              ) : null}
            </td>
            <td>
              <NumCell
                value={
                  amtLocked
                    ? r.live_amount ?? r.amount
                    : r.amount_override ?? r.amount
                }
                disabled={amtLocked}
                onChange={(v) => {
                  if (linked) props.onPatch(r.id, { amount_override: v })
                  else props.onPatch(r.id, { amount: v })
                }}
                placeholder={linked ? 'live' : '0'}
              />
              {linked && r.amount_override != null && (
                <span className={styles.ovHint}>
                  live {fmtUsd(r.live_amount)} — click lock to revert
                </span>
              )}
            </td>
            {props.showPctTot && (
              <td className={`${styles.cellMuted} ${styles.numAlign}`}>
                {props.pctTot(r) == null ? '' : fmtPct(props.pctTot(r), 1).replace('+', '')}
              </td>
            )}
            {props.showYield && (
              <td className={styles.colYield}>
                {r.section === 'income' || r.section === 'long_term' || r.section === 'liability' ? (
                  <span className={styles.cellMuted}>
                    {r.section === 'income' ? 'n/a' : ''}
                  </span>
                ) : (
                  <NumCell
                    kind="pct"
                    value={rowYield(r)}
                    onChange={(v) => props.onPatch(r.id, { yield_pct: v })}
                    placeholder="%"
                  />
                )}
              </td>
            )}
            {props.showYield && (
              <td className={styles.numAlign}>{est == null ? '' : fmtUsd(est)}</td>
            )}
            <td
              className={`${styles.numAlign} ${styles.colAct}`}
              title="Type the net long-term realized gain. SnapTrade does not send that Fidelity total."
            >
              {r.section === 'liability' || r.section === 'long_term' || r.section === 'income' ? (
                ''
              ) : isIraRow(r) ? (
                <span className={styles.cellMuted} title="IRA/Roth — not a taxable event">
                  N/A
                </span>
              ) : (
                <TaxEdit
                  shown={r.capital_gains_lt ?? null}
                  live={null}
                  overridden={false}
                  onChange={(v) => props.onPatch(r.id, { capital_gains_lt: v })}
                />
              )}
            </td>
            <td
              className={`${styles.numAlign} ${styles.colAct}`}
              title="Type the net short-term realized gain. SnapTrade does not send that Fidelity total."
            >
              {r.section === 'liability' ||
              r.section === 'long_term' ||
              r.section === 'income' ||
              isIraRow(r) ? (
                ''
              ) : (
                <TaxEdit
                  shown={r.capital_gains_st ?? null}
                  live={null}
                  overridden={false}
                  onChange={(v) => props.onPatch(r.id, { capital_gains_st: v })}
                />
              )}
            </td>
            <td
              className={`${styles.numAlign} ${styles.colAct}`}
              title="Dividends and interest from Tax YTD. Type a figure to override it."
            >
              {r.section === 'liability' || r.section === 'long_term' || isIraRow(r) ? (
                ''
              ) : r.section === 'income' ? (
                <span className={styles.actFig}>
                  {parts.income == null ? '' : fmtUsd(parts.income)}
                </span>
              ) : (
                <TaxEdit
                  shown={r.income_actual != null ? r.income_actual : (r.income_live ?? null)}
                  live={r.income_live ?? null}
                  overridden={r.income_actual != null}
                  onChange={(v) => props.onPatch(r.id, { income_actual: v })}
                />
              )}
            </td>
            <td>
              <input
                className={styles.notesIn}
                value={r.notes}
                onChange={(e) => props.onPatch(r.id, { notes: e.target.value })}
              />
            </td>
            {props.showYtd && (
              <td className={styles.numAlign}>
                {ytdPerf == null ? (
                  ''
                ) : (
                  <span className={styles.cellMuted} style={{ whiteSpace: 'nowrap' }}>
                    {fmtUsd(ytdPerf)}
                    {r.ytd_pct != null ? ` (${fmtPct(r.ytd_pct)} YTD)` : ''}
                  </span>
                )}
              </td>
            )}
            <td>
              {linked && (
                <button
                  type="button"
                  className={styles.iconBtn}
                  title={
                    r.amount_override != null
                      ? 'Use live NAV'
                      : 'Override amount for planning'
                  }
                  onClick={() =>
                    props.onPatch(r.id, {
                      amount_override:
                        r.amount_override == null ? r.live_amount ?? 0 : null,
                    })
                  }
                >
                  {r.amount_override != null ? '↺' : '✎'}
                </button>
              )}
              {r.hidden ? (
                <>
                  <button
                    type="button"
                    className={styles.hideLine}
                    title="Show this line"
                    onClick={() => props.onPatch(r.id, { hidden: false })}
                  >
                    Show
                  </button>
                  {r.source === 'manual' && (
                    <button
                      type="button"
                      className={styles.iconBtnDanger}
                      title="Delete this line"
                      onClick={() => props.onDelete(r)}
                    >
                      ×
                    </button>
                  )}
                </>
              ) : (
                <button
                  type="button"
                  className={styles.hideLine}
                  title="Hide this line"
                  onClick={() => props.onRemove(r)}
                >
                  Hide
                </button>
              )}
            </td>
          </tr>
        )
      })}
    </>
  )
}
