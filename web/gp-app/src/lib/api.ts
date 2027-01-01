import { clearSession, getToken } from './auth'
import { trackLoad } from './loadFlow'

export class ApiError extends Error {
  status: number
  body: unknown
  constructor(status: number, message: string, body?: unknown) {
    super(message)
    this.status = status
    this.body = body
  }
}

async function tracked<T>(path: string, run: () => Promise<T>): Promise<T> {
  const done = trackLoad(path)
  try {
    const value = await run()
    done('ok')
    return value
  } catch (err) {
    const message = err instanceof Error ? err.message : 'failed'
    done('fail', message)
    throw err
  }
}

export async function api<T = unknown>(
  path: string,
  opts: RequestInit = {},
): Promise<T> {
  return tracked(path, async () => {
    const headers = new Headers(opts.headers || {})
    const token = getToken()
    if (token) headers.set('x-auth-v2-token', token)
    if (opts.body && !(opts.body instanceof FormData) && !headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json')
    }
    const res = await fetch(path, { ...opts, headers })
    if (res.status === 401 && path.startsWith('/api/')) {
      clearSession()
      window.location.replace('/')
      throw new ApiError(401, 'Unauthorized')
    }
    const text = await res.text()
    let data: unknown = null
    try {
      data = text ? JSON.parse(text) : null
    } catch {
      data = text
    }
    if (!res.ok) {
      const msg =
        (data && typeof data === 'object' && 'detail' in data
          ? String((data as { detail: unknown }).detail)
          : null) ||
        (data && typeof data === 'object' && 'error' in data
          ? String((data as { error: unknown }).error)
          : null) ||
        `HTTP ${res.status}`
      throw new ApiError(res.status, msg, data)
    }
    return data as T
  })
}

/** A dashboard fetch can fail once even when the filing is already stored. */
export async function apiRetry<T = unknown>(path: string, tries = 3): Promise<T> {
  let last: unknown
  for (let attempt = 0; attempt < tries; attempt++) {
    try {
      return await api<T>(path)
    } catch (err) {
      last = err
      const message = err instanceof Error ? err.message : ''
      const status = err instanceof ApiError ? err.status : 0
      const transient =
        /Failed to fetch|NetworkError|Load failed|HTTP 502|HTTP 503|HTTP 504/i.test(message) ||
        status === 502 ||
        status === 503 ||
        status === 504
      if (!transient || attempt === tries - 1) throw err
      await new Promise((resolve) => setTimeout(resolve, 400 * (attempt + 1)))
    }
  }
  throw last
}

/** Authenticated blob fetch (audio samples, etc.). */
export async function apiBlob(path: string): Promise<Blob> {
  return tracked(path, async () => {
    const headers = new Headers()
    const token = getToken()
    if (token) headers.set('x-auth-v2-token', token)
    const res = await fetch(path, { headers })
    if (res.status === 401) {
      clearSession()
      window.location.replace('/')
      throw new ApiError(401, 'Unauthorized')
    }
    if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`)
    return res.blob()
  })
}

/** Authenticated blob download (Excel/PDF exports). */
type DownloadAuthOpts = {
  /** Replace the same filename on disk (File System Access) instead of ` (1)`. */
  overwrite?: boolean
  /** After Dropbox has the file, launch it in Excel (or the Dropbox page). */
  openAfter?: boolean
  /** JSON body. Sends POST instead of GET. */
  body?: unknown
}

type DgaWritable = {
  write: (data: Blob) => Promise<void>
  close: () => Promise<void>
}

type DgaFileHandle = {
  name: string
  createWritable: (opts?: { keepExistingData?: boolean }) => Promise<DgaWritable>
  queryPermission?: (opts: { mode: 'readwrite' }) => Promise<PermissionState>
  requestPermission?: (opts: { mode: 'readwrite' }) => Promise<PermissionState>
}

type SavePickerWindow = Window & {
  showSaveFilePicker?: (opts: {
    suggestedName?: string
    id?: string
    types?: Array<{ description: string; accept: Record<string, string[]> }>
  }) => Promise<DgaFileHandle>
}

const HANDLE_DB = 'dga-save-handles'
const HANDLE_STORE = 'handles'

function openHandleDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(HANDLE_DB, 1)
    req.onupgradeneeded = () => {
      if (!req.result.objectStoreNames.contains(HANDLE_STORE)) {
        req.result.createObjectStore(HANDLE_STORE)
      }
    }
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

async function loadSaveHandle(key: string): Promise<DgaFileHandle | null> {
  try {
    const db = await openHandleDb()
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(HANDLE_STORE, 'readonly')
      const r = tx.objectStore(HANDLE_STORE).get(key)
      r.onsuccess = () => resolve((r.result as DgaFileHandle) || null)
      r.onerror = () => reject(r.error)
    })
  } catch {
    return null
  }
}

async function storeSaveHandle(key: string, handle: DgaFileHandle): Promise<void> {
  try {
    const db = await openHandleDb()
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(HANDLE_STORE, 'readwrite')
      tx.objectStore(HANDLE_STORE).put(handle, key)
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error)
    })
  } catch {
    /* private mode */
  }
}

async function handleCanWrite(handle: DgaFileHandle): Promise<boolean> {
  try {
    if (typeof handle.queryPermission === 'function') {
      let perm = await handle.queryPermission({ mode: 'readwrite' })
      if (perm === 'prompt' && typeof handle.requestPermission === 'function') {
        perm = await handle.requestPermission({ mode: 'readwrite' })
      }
      return perm === 'granted'
    }
    return true
  } catch {
    return false
  }
}

async function writeBlobToHandle(handle: DgaFileHandle, blob: Blob): Promise<void> {
  const w = await handle.createWritable({ keepExistingData: false })
  await w.write(blob)
  await w.close()
}

function xlsxPickerTypes() {
  return [
    {
      description: 'Excel workbook',
      accept: {
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'],
      },
    },
  ]
}

function fileBaseName(name: string): string {
  return name.replace(/\\/g, '/').split('/').pop() || name
}

function launchExcelDesktop(fileUrl: string) {
  const uri = `ms-excel:ofe|u|${fileUrl}`
  const a = document.createElement('a')
  a.href = uri
  a.rel = 'noopener'
  document.body.appendChild(a)
  a.click()
  a.remove()
}

/** Excel names the download from the last path segment. No .xlsx → "file". */
export function urlHasXlsxFilename(url: string): boolean {
  try {
    const last =
      decodeURIComponent(new URL(url).pathname)
        .split('/')
        .filter(Boolean)
        .pop() || ''
    return last.toLowerCase().endsWith('.xlsx')
  } catch {
    return false
  }
}

function triggerNamedDownload(blob: Blob, name: string) {
  const fname = name.toLowerCase().endsWith('.xlsx') ? name : `${name}.xlsx`
  const typed =
    blob.type && /spreadsheet|excel|zip/i.test(blob.type)
      ? blob
      : new Blob([blob], {
          type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        })
  const url = URL.createObjectURL(typed)
  const a = document.createElement('a')
  a.href = url
  a.download = fname
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

export type DownloadResult = { name: string; webUrl: string }

export async function downloadAuth(
  path: string,
  fallbackName = 'download',
  opts: DownloadAuthOpts = {},
): Promise<DownloadResult> {
  const headers = new Headers()
  const token = getToken()
  if (token) headers.set('x-auth-v2-token', token)

  const fileName = fileBaseName(fallbackName)
  const win = window as SavePickerWindow
  let destHandle: DgaFileHandle | null = null
  // Open the helper tab in the click gesture so popup blockers allow it
  // after the (slow) Dropbox upload.
  const helper =
    opts.openAfter && typeof window.open === 'function'
      ? window.open('about:blank', 'dga-excel-open')
      : null

  if (opts.overwrite && !opts.openAfter) {
    const stored = await loadSaveHandle(fileName)
    if (stored && (await handleCanWrite(stored))) {
      destHandle = stored
    } else if (typeof win.showSaveFilePicker === 'function') {
      try {
        destHandle = await win.showSaveFilePicker({
          suggestedName: fileName,
          id: 'dga-xlsx-models',
          types: fileName.toLowerCase().endsWith('.xlsx') ? xlsxPickerTypes() : undefined,
        })
      } catch (e) {
        const name = e instanceof Error ? e.name : ''
        if (name === 'AbortError') {
          try {
            helper?.close()
          } catch {
            /* */
          }
          const err = new Error('cancelled')
          err.name = 'AbortError'
          throw err
        }
        destHandle = null
      }
    }
  } else if (opts.overwrite && opts.openAfter) {
    const stored = await loadSaveHandle(fileName)
    if (stored && (await handleCanWrite(stored))) destHandle = stored
  }

  const done = trackLoad(path)
  let res: Response
  const init: RequestInit = { headers }
  if (opts.body !== undefined) {
    headers.set('content-type', 'application/json')
    init.method = 'POST'
    init.body = JSON.stringify(opts.body)
  }
  try {
    res = await fetch(path, init)
  } catch (err) {
    done('fail', err instanceof Error ? err.message : 'failed')
    throw err
  }
  if (res.status === 401) {
    done('fail', 'Unauthorized')
    try {
      helper?.close()
    } catch {
      /* */
    }
    clearSession()
    window.location.replace('/')
    throw new ApiError(401, 'Unauthorized')
  }
  if (!res.ok) {
    let detail = `Download failed (${res.status})`
    try {
      const text = (await res.text()).trim()
      if (text.startsWith('{') && text.length < 500) {
        const body = JSON.parse(text) as { detail?: unknown; error?: unknown }
        const msg = body.detail ?? body.error
        if (typeof msg === 'string' && msg.trim()) detail = msg.trim()
      }
    } catch {
      /* the status line is enough */
    }
    done('fail', detail)
    try {
      helper?.close()
    } catch {
      /* */
    }
    throw new ApiError(res.status, detail)
  }
  let blob: Blob
  try {
    blob = await res.blob()
  } catch (err) {
    done('fail', err instanceof Error ? err.message : 'failed')
    throw err
  }
  done('ok')
  const cd = res.headers.get('content-disposition') || ''
  const m = /filename\*?=(?:UTF-8''|")?([^\";]+)/i.exec(cd)
  const name = fileBaseName(
    m ? decodeURIComponent(m[1].replace(/"/g, '')) : fallbackName,
  )
  const openUrl =
    res.headers.get('X-Dropbox-Open-Url') || res.headers.get('x-dropbox-open-url') || ''
  const webUrl =
    res.headers.get('X-Dropbox-Web-Url') || res.headers.get('x-dropbox-web-url') || ''

  if (destHandle) {
    try {
      await writeBlobToHandle(destHandle, blob)
      await storeSaveHandle(name, destHandle)
    } catch {
      if (!opts.openAfter) {
        throw new Error(
          `Could not replace ${name}. Close it in Excel if it is open, then click Excel again.`,
        )
      }
    }
  }

  const ofeOk = Boolean(openUrl && urlHasXlsxFilename(openUrl))
  if (opts.openAfter && (ofeOk || webUrl)) {
    if (ofeOk) launchExcelDesktop(openUrl)
    const dest = ofeOk ? `ms-excel:ofe|u|${openUrl}` : webUrl
    if (helper && !helper.closed) {
      try {
        helper.location.href = dest
      } catch {
        helper.location.href = webUrl || openUrl
      }
      if (ofeOk) {
        window.setTimeout(() => {
          try {
            helper.close()
          } catch {
            /* */
          }
        }, 1500)
      }
    }
    // Dropbox temp links have no .xlsx name — never hand those to Excel
    // (Mac warns "format and extension of 'file' don't match"). Save the
    // workbook under its real name instead.
    if (!ofeOk) triggerNamedDownload(blob, name)
    return { name, webUrl }
  }

  try {
    helper?.close()
  } catch {
    /* */
  }

  if (destHandle) return { name, webUrl }

  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
  return { name, webUrl }
}

export type Quote = {
  price?: number | null
  pct?: number | null
  pct_change?: number | null
  /** Calendar year-to-date % (first close of year → live last). */
  ytd?: number | null
  ytd_pct?: number | null
  /** ``ipo`` when the name listed this calendar year — show IPO, not a dash. */
  ytd_status?: 'ok' | 'ipo' | string | null
  ytd_label?: string | null
  /** First listed date (ISO) when ytd_status is ipo. */
  ytd_since?: string | null
  as_of?: string | null
  prev?: number | null
}

/** Per-ticker earnings highlight from GET /api/watchlist */
export type WatchlistEarning = {
  days_until?: number | null
  session?: string | null
  label?: string | null
  date?: string | null
  fiscal_quarter?: string | null
  eps_forecast?: string | number | null
  has_report?: boolean
}

export type WatchlistResponse = {
  tickers: string[]
  /** Followed names that are open in any live account. */
  owned_tickers?: string[]
  quotes: Record<string, Quote>
  earnings?: Record<string, WatchlistEarning>
  reports?: Record<string, boolean>
  timing_ms?: number
  diag?: {
    ms?: number
    n?: number
    quotes?: number
    priced?: number
    ytd?: number
    earn?: number
    phases?: Record<string, number>
    missing?: string[]
  }
}

export type EarningsCardPayload = {
  ok?: boolean
  error?: string
  status?: string
  source?: string
  has_report?: boolean
  event?: {
    name?: string
    date?: string
    days_until?: number | null
    session?: string
    fiscal_quarter?: string
  }
  result?: {
    beat?: string | null
    eps_actual?: number | null
    eps_estimate?: number | null
    surprise_pct?: number | null
    revenue_actual?: number | null
    revenue_estimate?: number | null
    revenue_surprise_pct?: number | null
    revenue_beat?: string | null
  }
  quote?: Quote & { pct_change?: number | null }
  history?: Array<{
    fiscal_quarter?: string
    date_reported?: string
    eps_actual?: number | null
    eps_estimate?: number | null
    surprise_pct?: number | null
    beat?: string | null
  }>
  notes?: {
    tone?: string
    vs_analysts?: string
    bullets?: string[]
  }
  call_highlights?: {
    quarter?: string
    call_date?: string
    stale?: boolean
    note?: string
    highlights?: Array<{
      theme?: string
      themes?: string[]
      quote?: string
      quarter?: string
      call_date?: string
    }>
  }
  /** Company IR site (Yahoo free profile) — open for full earnings release. */
  investor_relations_url?: string | null
  website_url?: string | null
  /** Latest Item 2.02 8-K exhibit when available (SEC EDGAR). */
  press_release_url?: string | null
  filing_url?: string | null
}

export type IndexRow = {
  symbol?: string
  name?: string
  label?: string
  price?: number | null
  pct?: number | null
  pct_change?: number | null
}

export type DailyBrief = {
  ok?: boolean
  markdown?: string
  generated_at?: string
  date_str?: string
  provider?: string
  model?: string
  source?: string
  finance_manager?: boolean
  filed_today?: boolean
  exists?: boolean
}

/** GET /api/market/movers — Yahoo gainers/losers, no LLM. */
export type MarketMover = {
  ticker: string
  name?: string
  price?: number | null
  pct_change?: number | null
  market_cap?: number | null
  session_date?: string | null
  quote_type?: string | null
}

export type MarketMoversResponse = {
  ok?: boolean
  as_of?: string
  session_date?: string
  stale?: boolean
  error?: string
  min_market_cap?: number
  movers?: MarketMover[]
}

/** GET /api/market/pulse — newest public headline per ticker, no LLM. */
export type PulseNewsItem = {
  title?: string
  url?: string
  publisher?: string
  pub_ts?: number | null
  source?: string
}

export type PulseHeadline = {
  headline?: string
  url?: string
  publisher?: string
  pub_ts?: number | null
  source?: string
  items?: PulseNewsItem[]
}

export type MarketPulseResponse = {
  ok?: boolean
  as_of?: string
  ttl_seconds?: number
  count?: number
  results?: Record<string, PulseHeadline>
}

export type BuildInfo = { build?: string }

export type MeResponse = {
  lp_id?: string
  email?: string
  name?: string
  role?: string
  must_change_password?: boolean
  demo_mode?: boolean
}

export type LlmProvider = 'grok' | 'claude' | 'deepseek' | 'kimi' | 'astra' | 'local'

export type ReportDelta = {
  has_change?: boolean
  rating_changed?: boolean
  pt_changed?: boolean
  days_since_prior?: number | null
  prior_generated_at?: string | null
  prior_report_date?: string | null
  version_index?: number
  rating?: { from?: string | null; to?: string | null }
  price_target?: {
    from?: number | null
    to?: number | null
    chg_pct?: number | null
  }
  upside_pct?: {
    from?: number | null
    to?: number | null
    chg_pp?: number | null
  }
  current_price?: {
    from?: number | null
    to?: number | null
  }
}

export type SavedReport = {
  ticker: string
  price_target?: number | null
  upside_pct?: number | null
  current_price?: number | null
  pct_change?: number | null
  generated_at?: string | null
  report_date?: string | null
  claude_generated_at?: string | null
  kimi_generated_at?: string | null
  deepseek_generated_at?: string | null
  astra_generated_at?: string | null
  last_attempt_at?: string | null
  last_attempt_status?: string | null
  last_attempt_error?: string | null
  has_docx?: boolean
  has_pptx?: boolean
  pptx_stale?: boolean
  /** Gamma deck for this ticker, when one has been generated. */
  gamma_url?: string | null
  /** Morgan Stanley's published 12-month target. Local saved-report card. */
  ms_price_target?: number | null
  ms_rating?: string | null
  ms_date?: string | null
  providers?: string[]
  grok_price_target?: number | null
  claude_price_target?: number | null
  grok_upside_pct?: number | null
  claude_upside_pct?: number | null
  version_count?: number
  grok_version_count?: number
  claude_version_count?: number
  rating?: string | null
  /** Per-provider or flat delta vs prior Analyze (from archive). */
  delta_from_prior?: ReportDelta | null
  claude_rating?: string | null
  kimi_rating?: string | null
  deepseek_rating?: string | null
  astra_rating?: string | null
  kimi_price_target?: number | null
  deepseek_price_target?: number | null
  astra_price_target?: number | null
  /** DGA Score 0–100 from stored annuals, the live last, and DGA Value. */
  dga_score?: number | null
  dga_value?: number | null
  kimi_upside_pct?: number | null
  deepseek_upside_pct?: number | null
  astra_upside_pct?: number | null
  /** Desk style: value | growth | garp | expensive | core */
  stock_style?: string | null
  stock_style_note?: string | null
  dcf_value?: number | null
  fwd_rev_growth?: number | null
  fwd_eps_growth?: number | null
  valuation_approaches?: ValuationApproach[]
  dcf_user_multiple?: number | null
  dcf_user_value?: number | null
  dcf_user_fcf?: number | null
  /** Local page only. One target per model that has written this ticker. */
  local_views?: {
    model: string
    price_target?: number | null
    upside_pct?: number | null
    generated_at?: string | null
    rating?: string | null
    value_basis?: string | null
    bull_price?: number | null
    bear_price?: number | null
  }[]
}

export type ValuationApproach = {
  id?: string
  name?: string
  value?: number | null
  verdict?: string | null
  tone?: string | null
  gap?: number | null
  intensity?: number | null
  last?: number | null
  note?: string
}

export type JobStatus = {
  job_id?: string
  ticker?: string
  status?: string
  llm_provider?: string
  providers?: Record<string, string> | null
  created_at?: string
  progress?: { pct?: number | null; label?: string | null; step?: string | null; elapsed_s?: number | null }
  engine_progress?: Record<
    string,
    {
      status?: string | null
      pct?: number | null
      step?: string | null
      stage?: string | null
      stage_label?: string | null
      label?: string | null
    }
  > | null
  trace?: { elapsed_s?: number; step?: string; pct?: number; label?: string }[]
  result?: {
    cost_usd?: number
    cost_estimated?: boolean
    input_tokens?: number | null
    output_tokens?: number | null
    tokens_per_sec?: number | null
    latency_ms?: number | null
    model?: string
    provider?: string
    price_target?: number | null
    markdown?: string
    providers?: Record<string, string>
    persisted_to_db?: boolean
    has_report?: boolean
  }
  error?: string
  detail?: string
  warning?: string
  model?: string
  provider?: string
}

export type ReportHistoryVersion = {
  id: number | string
  provider?: string
  generated_at?: string | null
  report_date?: string | null
  rating?: string | null
  price_target?: number | null
  upside_pct?: number | null
  current_price?: number | null
  has_md?: boolean
  is_current?: boolean
  version_count?: number
  delta_from_prior?: ReportDelta | null
  delta_to_next?: ReportDelta | null
}

export type ReportHistory = {
  versions?: ReportHistoryVersion[]
  current?: ReportHistoryVersion | null
  version_count?: number
  delta_from_prior?: ReportDelta | null
}

export type ReportDetail = {
  ticker?: string
  /** Primary field from GET /api/report/{ticker} */
  report_md?: string
  markdown?: string
  content?: string
  body_md?: string
  report_date?: string
  generated_at?: string
  price_target?: number | null
  upside_pct?: number | null
  current_price?: number | null
  pct_change?: number | null
  rating?: string | null
  provider?: string
  gamma_url?: string | null
  has_docx?: boolean
  has_pptx?: boolean
  note?: string
  version_count?: number
  delta_from_prior?: ReportDelta | null
  providers?: string[]
  /** Local window only. Exact model that wrote the note. */
  model?: string
  /** Other local models saved for this ticker. */
  local_models?: { model: string; generated_at?: string | null }[]
}
