import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, type SavedReport } from '@/lib/api'
import { openPortfolioReport, openReportWindow } from '@/lib/openWindows'
import {
  ensureOllama,
  isModelRefusal,
  LOCAL_MODEL,
  LOCAL_PICK_KEYS,
  mungerSectionReady,
  ollamaChat,
  refusalDiagnosis,
  ollamaStatus,
  parseToolCall,
  HELPER_COMMAND,
  shortModelLabel,
  type OllamaStart,
} from '@/lib/localOllama'
import { LocalBook } from '@/components/local/LocalBook'
import { LocalModelGuide } from '@/components/local/LocalModelGuide'
import { LocalCompare } from '@/components/local/LocalCompare'
import { LocalDcf } from '@/components/local/LocalDcf'
import { LocalModelPick, useLocalModelChoice } from '@/components/local/LocalModelPick'
import {
  clearDeskMemory,
  DEFAULT_RESUME_HOURS,
  deskTickers,
  obviousUsListed,
  pendingQueue,
  readDeskMemory,
  readListRun,
  readResumeHours,
  rememberDeskSave,
  rememberListRun,
  RESUME_HOUR_CHOICES,
  resumeWindowLabel,
  resumeWindowMs,
  writeResumeHours,
} from '@/lib/deskResume'
import { relativeTime } from '@/lib/format'

async function onlyUsListed(tickers: string[]): Promise<{ kept: string[]; skipped: string[] }> {
  const unique = [...new Set(tickers.map((tk) => tk.trim().toUpperCase()).filter(Boolean))]
  if (!unique.length) return { kept: [], skipped: [] }
  try {
    const res = await api<{ tickers?: string[]; skipped?: string[] }>('/api/local/us-listed', {
      method: 'POST',
      body: JSON.stringify({ tickers: unique }),
    })
    const kept = (res.tickers || []).map((tk) => String(tk).trim().toUpperCase()).filter(Boolean)
    const skipped = (res.skipped || []).map((tk) => String(tk).trim().toUpperCase()).filter(Boolean)
    if (kept.length || skipped.length) return { kept, skipped }
  } catch {
    /* A missing listing file still drops an obvious foreign symbol. */
  }
  return obviousUsListed(unique)
}

function foreignAside(skipped: number): string {
  if (!skipped) return ''
  return skipped === 1 ? ' 1 foreign listing is left out.' : ` ${skipped} foreign listings are left out.`
}
import { renderMd } from '@/lib/md'
import { Button } from '@/components/ui/Button'
import { Panel } from '@/components/ui/Panel'
import { SavedReports } from '@/components/desk/SavedReports'
import page from './page.module.css'
import styles from './LocalPage.module.css'

type Status = {
  ok?: boolean
  message?: string
  model?: string
  host?: string
  worktree?: string
  branch?: string
  agent_system?: string
  portfolio_system?: string
}

type Portfolio = {
  name?: string
  short_name?: string
  holdings?: number
  market_value?: number
}

type Answer = {
  ok?: boolean
  answer?: string
  error?: string
  steps?: { tool?: string; ticker?: string }[]
}

type PortfolioReview = {
  id: string
  portfolio?: string
  created_at?: string
}

type ListKind = 'gurufocus' | 'boards'

type PickList = {
  id: string
  name?: string
  stock_count?: number
  is_overview?: boolean
}

type PickStock = {
  symbol: string
  company?: string
}

export function LocalPage() {
  const [status, setStatus] = useState<Status | null>(null)
  const [ticker, setTicker] = useState('AAPL')
  const [running, setRunning] = useState(false)
  const [batching, setBatching] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [resumeHours, setResumeHours] = useState(DEFAULT_RESUME_HOURS)
  const [runOpen, setRunOpen] = useState(false)
  const [listKind, setListKind] = useState<ListKind | null>(null)
  const [pickLists, setPickLists] = useState<PickList[]>([])
  const [pickListId, setPickListId] = useState('')
  const [pickStocks, setPickStocks] = useState<PickStock[]>([])
  const [pickLoading, setPickLoading] = useState(false)
  const [pickErr, setPickErr] = useState<string | null>(null)
  const [pickQuery, setPickQuery] = useState('')
  const [pickChecked, setPickChecked] = useState<string[]>([])
  const pickKind = useRef<ListKind | null>(null)
  const pickCache = useRef<Partial<Record<ListKind, PickList[]>>>({})
  const stopDesk = useRef(false)
  const [progress, setProgress] = useState('')
  const [runErr, setRunErr] = useState<string | null>(null)
  const [doneTicker, setDoneTicker] = useState<string | null>(null)
  const [question, setQuestion] = useState('')
  const [asking, setAsking] = useState(false)
  const [ask, setAsk] = useState<Answer | null>(null)
  const [asked, setAsked] = useState('')
  const [draft, setDraft] = useState('')
  const [askStatus, setAskStatus] = useState('')
  const [books, setBooks] = useState<Portfolio[]>([])
  const [book, setBook] = useState('')
  const [reviewing, setReviewing] = useState(false)
  const [reviewErr, setReviewErr] = useState<string | null>(null)
  const [reviewNote, setReviewNote] = useState('')
  const [reviews, setReviews] = useState<PortfolioReview[]>([])
  const [reviewsErr, setReviewsErr] = useState<string | null>(null)
  const [reportsKey, setReportsKey] = useState(0)
  const [launching, setLaunching] = useState(false)
  const [deskMsg, setDeskMsg] = useState<string | null>(null)
  const [guide, setGuide] = useState<OllamaStart['reason'] | null>(null)
  const [copied, setCopied] = useState(false)
  const [libraryCount, setLibraryCount] = useState<string | null>(null)
  const researchModels = useLocalModelChoice(LOCAL_PICK_KEYS.research, true)
  const askModel = useLocalModelChoice(LOCAL_PICK_KEYS.ask)
  const bookModel = useLocalModelChoice(LOCAL_PICK_KEYS.portfolio)
  const navigate = useNavigate()

  useEffect(() => {
    setResumeHours(readResumeHours(window.localStorage))
  }, [])

  const chooseResumeHours = (hours: number) => {
    setResumeHours(hours)
    writeResumeHours(hours, window.localStorage)
  }

  useEffect(() => {
    if (!listKind || !pickListId) return
    const kind = listKind
    const id = pickListId
    let alive = true
    setPickLoading(true)
    setPickErr(null)
    setPickQuery('')
    setPickChecked([])
    const path =
      kind === 'gurufocus'
        ? `/api/v2/builder/gurufocus/${encodeURIComponent(id)}`
        : `/api/v2/builder/lists/${encodeURIComponent(id)}?members=1`
    void api<{
      list?: { stocks?: { symbol?: string; company?: string }[] }
      rows?: { ticker?: string; name?: string }[]
    }>(path)
      .then((data) => {
        if (!alive) return
        const incoming =
          kind === 'gurufocus'
            ? (data.list?.stocks || []).map((row) => ({ symbol: row.symbol, company: row.company }))
            : (data.rows || []).map((row) => ({ symbol: row.ticker, company: row.name }))
        const seen = new Set<string>()
        const stocks: PickStock[] = []
        for (const row of incoming) {
          const symbol = (row.symbol || '').trim().toUpperCase()
          if (!symbol || seen.has(symbol)) continue
          seen.add(symbol)
          stocks.push({ symbol, company: row.company })
        }
        stocks.sort((a, b) => a.symbol.localeCompare(b.symbol))
        setPickStocks(stocks)
      })
      .catch((e) => {
        if (!alive) return
        setPickStocks([])
        setPickErr(e instanceof Error ? e.message : 'Could not load that list')
      })
      .finally(() => {
        if (alive) setPickLoading(false)
      })
    return () => {
      alive = false
    }
  }, [listKind, pickListId])

  const loadStatus = useCallback(() => {
    void Promise.all([
      ollamaStatus(),
      api<Status>('/api/local/status').catch(() => ({}) as Status),
    ]).then(([ollama, meta]) => {
      setStatus({
        ...meta,
        ok: ollama.ok,
        message: ollama.ok ? meta.message : ollama.message,
        model: meta.model,
      })
      if (ollama.ok) setGuide(null)
    })
  }, [])

  useEffect(() => {
    loadStatus()
    const id = window.setInterval(loadStatus, 20000)
    return () => window.clearInterval(id)
  }, [loadStatus])

  useEffect(() => {
    void api<{
      interviews?: { count?: number }[]
      calls?: { count?: number }[]
    }>('/api/transcripts/library')
      .then((data) => {
        const interviews = (data.interviews || []).reduce((n, f) => n + (f.count || 0), 0)
        const calls = (data.calls || []).reduce((n, f) => n + (f.count || 0), 0)
        setLibraryCount(`${interviews} interviews · ${calls} earnings calls`)
      })
      .catch(() => setLibraryCount(null))
  }, [])

  useEffect(() => {
    void api<{ portfolios?: Portfolio[] }>('/api/local/portfolios')
      .then((d) => {
        const rows = d.portfolios || []
        setBooks(rows)
        setBook((cur) => cur || rows[0]?.short_name || rows[0]?.name || '')
      })
      .catch(() => setBooks([]))
  }, [])

  const loadReviews = useCallback(() => {
    void api<{ reports?: PortfolioReview[] }>('/api/local/portfolio-reports')
      .then((d) => {
        setReviews(d.reports || [])
        setReviewsErr(null)
      })
      .catch((e) => {
        setReviews([])
        setReviewsErr(e instanceof Error ? e.message : 'Could not load saved recommendations')
      })
  }, [])

  useEffect(() => {
    loadReviews()
  }, [loadReviews])

  const online = Boolean(status?.ok)

  const startOllama = async () => {
    setLaunching(true)
    setDeskMsg(null)
    setCopied(false)
    try {
      const result = await ensureOllama()
      const again = await ollamaStatus()
      loadStatus()
      if (again.ok) {
        setGuide(null)
        setDeskMsg(result.message)
        return
      }
      setGuide(result.reason === 'up' ? 'helper' : result.reason)
      setDeskMsg(null)
    } finally {
      setLaunching(false)
    }
  }

  const copyHelper = async () => {
    try {
      await navigator.clipboard.writeText(HELPER_COMMAND)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }

  const researchModelList = () =>
    researchModels.picked.length ? researchModels.picked : [LOCAL_MODEL]

  const writeLocalNote = async (tk: string, model: string, where: string) => {
    const name = shortModelLabel(model)
    const place = where ? `${where} · ${name}` : name
    const health = await ollamaStatus(model)
    if (!health.ok) throw new Error(health.message)
    setProgress(`${place} · gathering the filing and Yahoo news…`)
    const prep = await api<{
      ok?: boolean
      system?: string
      user?: string
      munger_system?: string
      detail?: string
    }>(
      '/api/local/research-prompt',
      { method: 'POST', body: JSON.stringify({ ticker: tk, model }) },
    )
    if (!prep.system || !prep.user || !prep.munger_system) {
      throw new Error(prep.detail || 'Could not build the prompt')
    }
    setProgress(`${place} · writing the note on this Mac…`)
    let chat = await ollamaChat({
      system: prep.system,
      user: prep.user,
      model,
    })
    if (isModelRefusal(chat.text)) {
      setProgress(`${place} · writing the note again…`)
      chat = await ollamaChat({
        system: prep.system,
        user: prep.user,
        model,
      })
    }
    if (!chat.text || isModelRefusal(chat.text)) {
      throw new Error(
        `${name} refused this run. Earlier notes were kept. ${refusalDiagnosis(chat)}`,
      )
    }
    setProgress(`${place} · writing the Munger section…`)
    const mungerUser =
      `The equity note is below. Write only Section 8.5 from it. Do not repeat the note.\n\n${chat.text}`
    let munger = await ollamaChat({
      system: prep.munger_system,
      user: mungerUser,
      model,
    })
    if (!mungerSectionReady(munger.text)) {
      setProgress(`${place} · writing the Munger section again…`)
      munger = await ollamaChat({
        system: prep.munger_system,
        user: mungerUser,
        model,
      })
    }
    if (!mungerSectionReady(munger.text)) {
      throw new Error(
        `${name} wrote the note, but not the Munger section, so that model was not saved. ${refusalDiagnosis(munger)}`,
      )
    }
    const full = `${chat.text.trim()}\n\n${munger.text.trim()}\n`
    setProgress(`${place} · saving…`)
    const latency = chat.latencyMs + munger.latencyMs
    const speedSrc = munger.tokensPerSec ?? chat.tokensPerSec
    await api('/api/local/save', {
      method: 'POST',
      body: JSON.stringify({
        ticker: tk,
        text: full,
        model,
        tokens_per_sec: speedSrc,
        latency_ms: latency,
      }),
    })
    setReportsKey((n) => n + 1)
    const speed = speedSrc != null ? ` · ${speedSrc.toFixed(1)} tok/s` : ''
    setProgress(`${place} saved · ${Math.round(latency / 1000)}s${speed} · cost: $0`)
  }

  const runResearch = async () => {
    const tk = ticker.trim().toUpperCase()
    if (!tk || running) return
    const models = researchModelList()
    setRunning(true)
    setRunErr(null)
    setDoneTicker(null)
    let saved = 0
    let lastSaved = models[0]
    try {
      for (const model of models) {
        await writeLocalNote(tk, model, '')
        saved += 1
        lastSaved = model
      }
      setDoneTicker(tk)
      openReportWindow(tk, 'local', lastSaved)
    } catch (e) {
      const msg = e instanceof Error ? e.message : 'Could not start'
      setRunErr(saved ? `${msg} ${saved} model${saved === 1 ? '' : 's'} already saved.` : msg)
      if (saved) openReportWindow(tk, 'local', lastSaved)
    } finally {
      setRunning(false)
    }
  }

  const requestStop = () => {
    stopDesk.current = true
    setStopping(true)
  }

  const runTickerQueue = async (queue: { tk: string; models: string[] }[]) => {
    let saved = 0
    const failed: string[] = []
    for (let i = 0; i < queue.length; i++) {
      if (stopDesk.current) break
      const step = queue[i]
      const where = `${i + 1} of ${queue.length} · ${step.tk}`
      for (const model of step.models) {
        try {
          await writeLocalNote(step.tk, model, where)
          rememberDeskSave(step.tk, model, Date.now(), window.localStorage)
          saved += 1
        } catch (e) {
          const msg = e instanceof Error ? e.message : 'This company stopped'
          failed.push(`${step.tk} · ${shortModelLabel(model)}: ${msg}`)
        }
      }
    }
    const notes = `${saved} note${saved === 1 ? '' : 's'} saved`
    setProgress(stopDesk.current ? `Stopped. ${notes}.` : `Finished ${queue.length} companies. ${notes}.`)
    if (failed.length) {
      setRunErr(`${failed.length} did not save. ${failed.slice(0, 3).join(' ')}`)
    }
  }

  const runDeskReports = async () => {
    if (running) return
    const models = researchModelList()
    setRunning(true)
    setBatching(false)
    setStopping(false)
    stopDesk.current = false
    setRunErr(null)
    setDoneTicker(null)
    setProgress('Loading the desk saved reports…')
    try {
      const list = await api<SavedReport[]>('/api/reports')
      const all = deskTickers(list)
      if (!all.length) {
        setRunErr('The desk has no saved reports.')
        setProgress('')
        return
      }
      const { kept, skipped } = await onlyUsListed(all)
      if (!kept.length) {
        setRunErr('None of those companies are listed in the US. Type a ticker to run one.')
        setProgress('')
        return
      }
      const modelNames = models.map((model) => shortModelLabel(model)).join(', ')
      const go = window.confirm(
        `Run ${modelNames} on ${kept.length} US-listed desk companies, one company at a time? Each company finishes before the next starts.${foreignAside(skipped.length)}`,
      )
      if (!go) {
        setProgress('')
        return
      }
      clearDeskMemory(window.localStorage)
      setBatching(true)
      await runTickerQueue(kept.map((tk) => ({ tk, models })))
    } catch (e) {
      setRunErr(e instanceof Error ? e.message : 'Could not load the desk reports')
    } finally {
      setRunning(false)
      setBatching(false)
      setStopping(false)
      stopDesk.current = false
    }
  }

  const resumeDeskReports = async () => {
    if (running) return
    const models = researchModelList()
    setRunning(true)
    setBatching(false)
    setStopping(false)
    stopDesk.current = false
    setRunErr(null)
    setDoneTicker(null)
    setProgress('Checking which desk companies already have a local note…')
    try {
      const [desk, local] = await Promise.all([
        api<SavedReport[]>('/api/reports'),
        api<SavedReport[]>('/api/local/reports'),
      ])
      const all = deskTickers(desk)
      if (!all.length) {
        setRunErr('The desk has no saved reports.')
        setProgress('')
        return
      }
      const { kept, skipped: foreign } = await onlyUsListed(all)
      if (!kept.length) {
        setRunErr('None of those companies are listed in the US. Type a ticker to run one.')
        setProgress('')
        return
      }
      const tickers = kept
      const now = Date.now()
      const windowLabel = resumeWindowLabel(resumeHours)
      const { queue, skipped } = pendingQueue(
        tickers,
        models,
        Array.isArray(local) ? local : [],
        readDeskMemory(now, window.localStorage),
        now,
        resumeWindowMs(resumeHours),
      )
      if (!queue.length) {
        setProgress(`Every desk company already has a local note from the last ${windowLabel}.`)
        return
      }
      const modelNames = models.map((model) => shortModelLabel(model)).join(', ')
      const noteWord = skipped === 1 ? 'note' : 'notes'
      const go = window.confirm(
        `Resume ${modelNames} on ${queue.length} US-listed desk companies. ${skipped} local ${noteWord} from the last ${windowLabel} will be skipped. Each remaining company finishes before the next starts.${foreignAside(foreign.length)}`,
      )
      if (!go) {
        setProgress('')
        return
      }
      setBatching(true)
      await runTickerQueue(queue)
    } catch (e) {
      setRunErr(e instanceof Error ? e.message : 'Could not load the desk reports')
    } finally {
      setRunning(false)
      setBatching(false)
      setStopping(false)
      stopDesk.current = false
    }
  }

  const continueUnfinished = async () => {
    if (running) return
    const models = researchModelList()
    setRunning(true)
    setBatching(false)
    setStopping(false)
    stopDesk.current = false
    setRunErr(null)
    setDoneTicker(null)
    setProgress('Finding companies that do not have a fresh local note…')
    try {
      const stored = readListRun(window.localStorage)
      let tickers: string[] = []
      let name = 'GuruFocus overview'
      if (stored?.tickers.length) {
        tickers = stored.tickers
        name = stored.listName || name
      } else {
        const data = await api<{ list?: { stocks?: { symbol?: string }[] } }>(
          '/api/v2/builder/gurufocus/overview',
        )
        const seen = new Set<string>()
        for (const row of data.list?.stocks || []) {
          const symbol = (row.symbol || '').trim().toUpperCase()
          if (!symbol || seen.has(symbol)) continue
          seen.add(symbol)
          tickers.push(symbol)
        }
      }
      if (!tickers.length) {
        setRunErr('No GuruFocus companies are on the desk.')
        setProgress('')
        return
      }
      const listed = await onlyUsListed(tickers)
      if (!listed.kept.length) {
        setRunErr('None of those companies are listed in the US. Type a ticker to run one.')
        setProgress('')
        return
      }
      tickers = listed.kept
      const foreign = listed.skipped
      const local = await api<SavedReport[]>('/api/local/reports')
      const now = Date.now()
      const windowLabel = resumeWindowLabel(resumeHours)
      const { queue, skipped } = pendingQueue(
        tickers,
        models,
        Array.isArray(local) ? local : [],
        new Set(),
        now,
        resumeWindowMs(resumeHours),
      )
      if (!queue.length) {
        setProgress(`Every company in ${name} already has a local note from the last ${windowLabel}.`)
        return
      }
      const modelNames = models.map((model) => shortModelLabel(model)).join(', ')
      const go = window.confirm(
        `Continue ${modelNames} on ${queue.length} unfinished US-listed companies in ${name}. ${skipped} already have a local note from the last ${windowLabel} and will be skipped. Each remaining company finishes before the next starts.${foreignAside(foreign.length)}`,
      )
      if (!go) {
        setProgress('')
        return
      }
      setBatching(true)
      await runTickerQueue(queue)
    } catch (e) {
      setRunErr(e instanceof Error ? e.message : 'Could not continue the unfinished companies')
    } finally {
      setRunning(false)
      setBatching(false)
      setStopping(false)
      stopDesk.current = false
    }
  }

  const askQuestion = async () => {
    const q = question.trim()
    if (!q) return
    const model = askModel.picked[0] || LOCAL_MODEL
    setAsking(true)
    setAsk(null)
    setAsked(q)
    setDraft('')
    setAskStatus(`Loading ${shortModelLabel(model)}. The first words can take a minute.`)
    const system = status?.agent_system || 'You are the local finance analyst. Do not invent figures.'
    let transcript = q
    const steps: { tool?: string; ticker?: string }[] = []
    const stream = {
      streamThinking: false,
      onDelta: (chunk: string) => setDraft((prev) => prev + chunk),
      onProgress: (state: { textChars: number; thinkingChars: number }) => {
        if (state.textChars) {
          setAskStatus(`Writing… ${state.textChars.toLocaleString()} characters`)
          return
        }
        if (state.thinkingChars) {
          setAskStatus(`Reasoning… ${state.thinkingChars.toLocaleString()} characters`)
        }
      },
    }
    try {
      let answer = ''
      let lastThink = ''
      for (let i = 0; i < 4; i++) {
        setDraft('')
        const chat = await ollamaChat({ system, user: transcript, maxTokens: 3500, model, ...stream })
        lastThink = chat.thinking || lastThink
        const call = parseToolCall(chat.text)
        if (!call) {
          answer = chat.text
          break
        }
        setDraft('')
        setAskStatus(`Looking up ${call.tool}${call.ticker ? ` ${call.ticker}` : ''}…`)
        const tool = await api<{ result?: string }>('/api/local/tool', {
          method: 'POST',
          body: JSON.stringify(call),
        })
        steps.push({ tool: call.tool, ticker: call.ticker || call.portfolio })
        transcript += `\n\nTOOL ${call.tool} RESULT:\n${tool.result || ''}\n\nUse this. Ask for another tool as JSON, or write the markdown answer.`
      }
      if (!answer) {
        setDraft('')
        setAskStatus('Writing the answer…')
        const chat = await ollamaChat({
          system,
          user: `${transcript}\n\nWrite the markdown answer now. Do not call a tool.`,
          maxTokens: 3500,
          model,
          ...stream,
        })
        answer = chat.text
        lastThink = chat.thinking || lastThink
      }
      if (!answer.trim() && lastThink.trim()) {
        answer = lastThink
      }
      if (!answer.trim()) {
        throw new Error(`${shortModelLabel(model)} returned no answer. Ollama is up. Ask again.`)
      }
      setDraft('')
      setAskStatus('')
      setAsk({ ok: true, answer, steps })
    } catch (e) {
      setAskStatus('')
      setAsk({ ok: false, error: e instanceof Error ? e.message : 'Ask failed', steps })
    } finally {
      setAsking(false)
    }
  }

  const emptyPickMessage = (kind: ListKind) =>
    kind === 'boards' ? 'No track boards are on the desk.' : 'No GuruFocus watchlists are on the desk.'

  const loadPickLists = async (kind: ListKind): Promise<PickList[]> => {
    if (kind === 'gurufocus') {
      const data = await api<{ lists?: PickList[] }>('/api/v2/builder/gurufocus')
      return Array.isArray(data.lists) ? data.lists : []
    }
    const data = await api<{ lists?: { id?: string; name?: string; n_tickers?: number }[] }>(
      '/api/v2/builder/lists',
    )
    return (data.lists || [])
      .filter((row) => row.id)
      .map((row) => ({
        id: row.id as string,
        name: row.name || 'Board',
        stock_count: row.n_tickers,
      }))
  }

  const openPick = async (kind: ListKind) => {
    pickKind.current = kind
    setRunOpen(false)
    setListKind(kind)
    setPickErr(null)
    const cached = pickCache.current[kind]
    if (cached) {
      setPickLists(cached)
      const keep = kind === listKind && cached.some((row) => row.id === pickListId)
      const next = keep
        ? pickListId
        : (cached.find((row) => !row.is_overview) || cached[0])?.id || ''
      if (next !== pickListId) {
        setPickStocks([])
        setPickChecked([])
        setPickQuery('')
      }
      setPickListId(next)
      if (!cached.length) {
        setPickErr(emptyPickMessage(kind))
        setPickLoading(false)
      }
      return
    }
    setPickLoading(true)
    setPickLists([])
    setPickStocks([])
    setPickChecked([])
    setPickQuery('')
    setPickListId('')
    try {
      const lists = await loadPickLists(kind)
      if (pickKind.current !== kind) return
      pickCache.current[kind] = lists
      setPickLists(lists)
      const first = lists.find((row) => !row.is_overview) || lists[0]
      if (first) setPickListId(first.id)
      else {
        setPickErr(emptyPickMessage(kind))
        setPickLoading(false)
      }
    } catch (e) {
      if (pickKind.current !== kind) return
      setPickErr(e instanceof Error ? e.message : 'Could not load the lists')
      setPickLoading(false)
    }
  }

  const runPicked = async (tickers: string[]) => {
    if (running) return
    const unique = [...new Set(tickers.map((tk) => tk.trim().toUpperCase()).filter(Boolean))]
    if (!unique.length) {
      setRunErr('Choose at least one company.')
      return
    }
    const listed = await onlyUsListed(unique)
    if (!listed.kept.length) {
      setRunErr('None of those companies are listed in the US. Type a ticker to run one.')
      return
    }
    const models = researchModelList()
    const modelNames = models.map((model) => shortModelLabel(model)).join(', ')
    const board = listKind === 'boards'
    const listName =
      pickLists.find((row) => row.id === pickListId)?.name || (board ? 'that board' : 'that watchlist')
    const every = listed.kept.length === pickStocks.length
    const scope = every
      ? `every US-listed company in ${listName}`
      : `${listed.kept.length} selected US-listed ${listed.kept.length === 1 ? 'company' : 'companies'} from ${listName}`
    const go = window.confirm(
      `Run ${modelNames} on ${scope} (${listed.kept.length} ${listed.kept.length === 1 ? 'company' : 'companies'}), one company at a time? Each company finishes before the next starts.${foreignAside(listed.skipped.length)}`,
    )
    if (!go) return
    setRunning(true)
    setBatching(true)
    setStopping(false)
    stopDesk.current = false
    setRunErr(null)
    setDoneTicker(null)
    setProgress('')
    rememberListRun(
      {
        kind: board ? 'boards' : 'gurufocus',
        listId: pickListId,
        listName,
        tickers: listed.kept,
        startedAt: Date.now(),
      },
      window.localStorage,
    )
    try {
      await runTickerQueue(listed.kept.map((tk) => ({ tk, models })))
    } finally {
      setRunning(false)
      setBatching(false)
      setStopping(false)
      stopDesk.current = false
    }
  }

  const reviewBook = async () => {
    if (!book) return
    const model = bookModel.picked[0] || LOCAL_MODEL
    setReviewing(true)
    setReviewErr(null)
    setReviewNote('Writing the recommendation…')
    try {
      const prep = await api<{ ok?: boolean; system?: string; user?: string; error?: string }>(
        '/api/local/portfolio-prompt',
        { method: 'POST', body: JSON.stringify({ portfolio: book }) },
      )
      if (!prep.ok || !prep.user) throw new Error(prep.error || 'Could not load the portfolio')
      const chat = await ollamaChat({
        system: prep.system || status?.portfolio_system || 'You are the local portfolio analyst.',
        user: prep.user,
        maxTokens: 4000,
        model,
      })
      if (!chat.text || isModelRefusal(chat.text)) {
        throw new Error(
          `The local model refused this review. Nothing was saved. ${refusalDiagnosis(chat)}`,
        )
      }
      setReviewNote('Saving…')
      const saved = await api<{ id?: string }>('/api/local/portfolio-save', {
        method: 'POST',
        body: JSON.stringify({ portfolio: book, text: chat.text }),
      })
      if (!saved.id) throw new Error('Could not save the recommendation')
      setReviewNote('Saved. Opened in a new window.')
      loadReviews()
      openPortfolioReport(saved.id)
    } catch (e) {
      setReviewNote('')
      setReviewErr(e instanceof Error ? e.message : 'Review failed')
    } finally {
      setReviewing(false)
    }
  }

  const pickNeedle = pickQuery.trim().toUpperCase()
  const pickVisible = pickNeedle
    ? pickStocks.filter(
        (row) =>
          row.symbol.includes(pickNeedle) || (row.company || '').toUpperCase().includes(pickNeedle),
      )
    : pickStocks
  const pickListName = pickLists.find((row) => row.id === pickListId)?.name || (listKind === 'boards' ? 'Board' : 'Watchlist')
  const pickBoards = listKind === 'boards'

  return (
    <div className={page.page}>
      <header className={styles.head}>
        <div>
          <p className={page.kicker}>This Mac only</p>
          <h1 className={page.h1}>Local</h1>
        </div>
        {online ? (
          <div className={styles.status} title={status?.message || ''}>
            <span className={`${styles.dot} ${styles.up}`} />
            <div>
              <strong>Ollama running</strong>
              <span>{status?.branch ? status.branch : 'Ready on this Mac'}</span>
            </div>
          </div>
        ) : (
          <button
            type="button"
            className={`${styles.status} ${styles.statusBtn}`}
            title="Start Ollama on this Mac, or restart it if it is stuck"
            disabled={launching}
            onClick={() => void startOllama()}
          >
            <span className={`${styles.dot} ${styles.down}`} />
            <div>
              <strong>{launching ? 'Starting Ollama…' : 'Ollama offline'}</strong>
              <span>
                {launching
                  ? 'Launching on this Mac'
                  : guide
                    ? 'Steps are under this pill'
                    : 'Click to start or restart'}
              </span>
            </div>
          </button>
        )}
      </header>
      <p className={styles.lead}>
        Research runs on this Mac and opens in the same report window as the desk.
        Filings come from the financial store. Recent developments come from Yahoo Finance.
        The Word file is saved to Dropbox under Apps / DGA Research / Local_Reports.
      </p>
      {!online && !guide && (deskMsg || status?.message) && (
        <p className={styles.warn}>{deskMsg || status?.message}</p>
      )}
      {!online && guide && (
        <section className={styles.guide} aria-label="Restart Ollama">
          <h2>Ollama did not start from the click</h2>
          <p>Do these in order. The red pill checks again at the end.</p>
          <ol>
            <li>Press Command-Space, type Ollama, and press Return. Wait for the llama in the menu bar.</li>
            <li>If the llama is already there and this pill is still red, click the llama, choose Quit Ollama, then open Ollama again.</li>
            <li>
              Ollama is still off because an old helper is stuck on port 8766. Paste this in Terminal, press Return, and leave that window open. Then click the red pill.
              <code>{HELPER_COMMAND}</code>
              <button type="button" onClick={() => void copyHelper()}>
                {copied ? 'Copied' : 'Copy command'}
              </button>
            </li>
            <li>Click the red Ollama pill again.</li>
          </ol>
        </section>
      )}

      <div className={styles.grid}>
      <div className={styles.stack}>
      <section className={`${styles.card} ${styles.tight}`}>
        <div className={styles.row}>
          <h2>Podcast Intel</h2>
          {libraryCount && <span className={styles.meta}>{libraryCount}</span>}
          <Button size="sm" variant="primary" onClick={() => navigate('/transcripts')}>
            Library
          </Button>
        </div>
      </section>

      <section className={`${styles.card} ${styles.tight}`}>
        <h2>Research</h2>
        <div className={styles.row}>
          <LocalModelPick
            label="Models"
            multiple
            choices={researchModels.choices}
            picked={researchModels.picked}
            disabled={running}
            onToggle={researchModels.toggle}
          />
          <input
            value={ticker}
            onChange={(e) => setTicker(e.target.value.toUpperCase())}
            aria-label="Ticker"
            disabled={running}
          />
          <label className={styles.cutoff}>
            <span>Cutoff</span>
            <select
              aria-label="Resume cutoff"
              value={resumeHours}
              disabled={running || stopping}
              onChange={(e) => chooseResumeHours(Number(e.target.value))}
            >
              {RESUME_HOUR_CHOICES.map((hours) => (
                <option key={hours} value={hours}>
                  {resumeWindowLabel(hours)}
                </option>
              ))}
            </select>
          </label>
          {batching ? (
            <Button size="sm" disabled={stopping} onClick={() => requestStop()}>
              {stopping ? 'Stopping…' : 'Stop after this company'}
            </Button>
          ) : (
            <details
              className={styles.runMenu}
              open={runOpen}
              onToggle={(e) => setRunOpen((e.currentTarget as HTMLDetailsElement).open)}
            >
              <summary aria-haspopup="menu">
                Run
                <span className={styles.runCaret} aria-hidden="true" />
              </summary>
              <div className={styles.runList} role="menu" aria-label="Research runs">
                <button
                  type="button"
                  role="menuitem"
                  disabled={running || !online}
                  onClick={() => {
                    setRunOpen(false)
                    void runResearch()
                  }}
                >
                  {running ? 'Running…' : 'Run local analysis'}
                </button>
                <button
                  type="button"
                  role="menuitem"
                  disabled={!online || running || stopping}
                  onClick={() => {
                    setRunOpen(false)
                    void runDeskReports()
                  }}
                >
                  Run desk reports
                </button>
                <button
                  type="button"
                  role="menuitem"
                  disabled={!online || running || stopping}
                  onClick={() => {
                    setRunOpen(false)
                    void resumeDeskReports()
                  }}
                >
                  Resume desk reports
                </button>
                <button
                  type="button"
                  role="menuitem"
                  disabled={!online || running || stopping}
                  onClick={() => {
                    setRunOpen(false)
                    void continueUnfinished()
                  }}
                >
                  Continue unfinished
                </button>
                <button
                  type="button"
                  role="menuitem"
                  disabled={!online || running || stopping}
                  onClick={() => void openPick('gurufocus')}
                >
                  GuruFocus watchlist
                </button>
                <button
                  type="button"
                  role="menuitem"
                  disabled={!online || running || stopping}
                  onClick={() => void openPick('boards')}
                >
                  Track boards
                </button>
              </div>
            </details>
          )}
        </div>
        {listKind && (
          <div className={styles.gfPick}>
            <div className={styles.row}>
              <strong>{pickBoards ? 'Track boards' : 'GuruFocus watchlists'}</strong>
              <Button
                size="sm"
                onClick={() => {
                  pickKind.current = null
                  setListKind(null)
                }}
              >
                Close
              </Button>
            </div>
            <select
              aria-label={pickBoards ? 'Track board' : 'GuruFocus watchlist'}
              value={pickListId}
              disabled={pickLoading || running}
              onChange={(e) => setPickListId(e.target.value)}
            >
              {pickLists.length === 0 && <option value="">{pickBoards ? 'Loading boards…' : 'Loading watchlists…'}</option>}
              {pickLists.map((row) => (
                <option key={row.id} value={row.id}>
                  {row.name || (pickBoards ? 'Board' : 'Watchlist')}
                  {row.stock_count != null ? ` · ${row.stock_count}` : ''}
                </option>
              ))}
            </select>
            <input
              className={styles.gfSearch}
              value={pickQuery}
              aria-label="Find a company"
              placeholder="Find a ticker or company"
              onChange={(e) => setPickQuery(e.target.value)}
            />
            <div className={styles.gfStocks}>
              {pickVisible.length === 0 && (
                <p className={styles.meta}>{pickLoading ? 'Loading companies…' : 'No companies match.'}</p>
              )}
              {pickVisible.map((row) => (
                <label key={row.symbol}>
                  <input
                    type="checkbox"
                    checked={pickChecked.includes(row.symbol)}
                    disabled={running}
                    onChange={() =>
                      setPickChecked((prev) =>
                        prev.includes(row.symbol)
                          ? prev.filter((symbol) => symbol !== row.symbol)
                          : [...prev, row.symbol],
                      )
                    }
                  />
                  <strong>{row.symbol}</strong>
                  <span>{row.company || ''}</span>
                </label>
              ))}
            </div>
            <div className={styles.row}>
              <Button
                size="sm"
                variant="primary"
                disabled={!online || running || pickLoading || pickStocks.length === 0}
                onClick={() => void runPicked(pickStocks.map((row) => row.symbol))}
              >
                {pickBoards ? `Run this board (${pickStocks.length})` : `Run this watchlist (${pickStocks.length})`}
              </Button>
              <Button
                size="sm"
                disabled={!online || running || pickChecked.length === 0}
                onClick={() => void runPicked(pickChecked)}
              >
                {`Run selected (${pickChecked.length})`}
              </Button>
              <Button
                size="sm"
                disabled={running || pickVisible.length === 0}
                onClick={() =>
                  setPickChecked((prev) => [...new Set([...prev, ...pickVisible.map((row) => row.symbol)])])
                }
              >
                Select visible
              </Button>
              <Button size="sm" disabled={running || pickChecked.length === 0} onClick={() => setPickChecked([])}>
                Clear
              </Button>
            </div>
            <p className={styles.meta}>
              {pickListName} runs one company at a time on the models picked above. Select visible checks the
              companies in the filter. Run selected runs only the checks.
            </p>
            {pickErr && <p className={styles.warn}>{pickErr}</p>}
          </div>
        )}
        <p className={styles.meta}>
          Menu runs stay on companies listed in the US. A ticker typed above still runs.
          Run desk reports uses the US-listed companies on the desk saved-reports list, one company at a time.
          Resume desk reports skips a local note newer than the cutoff and continues with the rest.
          Continue unfinished picks up the last GuruFocus or track-board run, and otherwise the full GuruFocus overview, skipping companies that already have a local note inside the cutoff.
        </p>
        {progress && <p className={styles.meta}>{progress}</p>}
        {runErr && <p className={styles.warn}>{runErr}</p>}
        {doneTicker && (
          <p className={styles.meta}>
            {doneTicker} saved · cost: $0
          </p>
        )}
      </section>

      <LocalCompare
        ticker={ticker}
        online={online}
        model={askModel.picked[0] || LOCAL_MODEL}
      />
      <LocalBook online={online} />
      <LocalModelGuide />
      </div>
      <div className={`${styles.pair} ${styles.saved}`}>
        <Panel title="Desk saved reports" badge="frontier" flush collapsible className={styles.saved}>
          <SavedReports
            embed
            refreshKey={reportsKey}
            onAnalyze={(tk) => setTicker(tk)}
          />
        </Panel>
        <Panel title="Saved Local Reports" badge="local" flush collapsible className={styles.saved}>
          <SavedReports
            provider="local"
            embed
            refreshKey={reportsKey}
            onAnalyze={(tk) => setTicker(tk)}
          />
        </Panel>
      </div>
      </div>

      <section className={styles.card}>
        <h2>DCF</h2>
        <p>
          Two-stage free cash flow to the firm. Load a ticker to fill the base year
          from the financials store, then change any input. The value updates here.
        </p>
        <LocalDcf />
      </section>

      <div className={styles.pair}>
        <section className={styles.card}>
          <h2>Portfolio</h2>
          <p>
            Recommendations from the account’s holdings, the financial store, and Yahoo updates.
            A finished review opens in its own window.
          </p>
          <LocalModelPick
            choices={bookModel.choices}
            picked={bookModel.picked}
            disabled={reviewing}
            onToggle={bookModel.toggle}
          />
          <div className={styles.row}>
            <select
              value={book}
              onChange={(e) => setBook(e.target.value)}
              aria-label="Portfolio"
              disabled={reviewing}
            >
              {books.length === 0 && <option value="">No portfolios loaded</option>}
              {books.map((b) => {
                const label = b.short_name || b.name || 'Account'
                return (
                  <option key={label} value={label}>
                    {label}
                    {b.market_value != null ? ` · $${Math.round(b.market_value).toLocaleString()}` : ''}
                  </option>
                )
              })}
            </select>
            <Button variant="primary" disabled={reviewing || !online || !book} onClick={() => void reviewBook()}>
              {reviewing ? 'Reviewing…' : 'Recommend'}
            </Button>
          </div>
          {reviewNote && <p className={styles.meta}>{reviewNote}</p>}
          {reviewErr && <p className={styles.warn}>{reviewErr}</p>}
        </section>

        <section className={styles.card}>
          <h2>Portfolio recommendations</h2>
          <p>Saved reviews for this sign-in. Open one to read it. The table stays out of this card.</p>
          {reviewsErr && <p className={styles.warn}>{reviewsErr}</p>}
          {!reviewsErr && reviews.length === 0 && (
            <p className={styles.meta}>No saved recommendations yet.</p>
          )}
          {reviews.length > 0 && (
            <ul className={styles.reviews}>
              {reviews.map((row) => (
                <li key={row.id}>
                  <div>
                    <strong>{row.portfolio || 'Portfolio'}</strong>
                    <span>{relativeTime(row.created_at) || 'Saved'}</span>
                  </div>
                  <button type="button" className={styles.openBtn} onClick={() => openPortfolioReport(row.id)}>
                    Open
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <section className={`${styles.card} ${styles.tight}`}>
        <h2>Ask</h2>
        <LocalModelPick
          compact
          choices={askModel.choices}
          picked={askModel.picked}
          disabled={asking}
          onToggle={askModel.toggle}
        />
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          rows={2}
          placeholder="What changed recently at AAPL, and do the stored financials support it?"
          disabled={asking}
        />
        <div className={styles.row}>
          <Button size="sm" variant="primary" disabled={asking || !online || !question.trim()} onClick={() => void askQuestion()}>
            {asking ? 'Thinking…' : 'Ask'}
          </Button>
        </div>
      </section>
      {(asking || ask || draft) && (
        <section className={styles.note} aria-live="polite">
          {asked && <div className={styles.noteQ}>{asked}</div>}
          {askStatus && <p className={styles.meta}>{askStatus}</p>}
          {ask?.error && <p className={styles.warn}>{ask.error}</p>}
          {ask?.steps && ask.steps.length > 0 && (
            <p className={styles.meta}>
              Looked up {ask.steps.map((s) => s.tool).filter(Boolean).join(', ')}
            </p>
          )}
          {(draft || ask?.answer) && (
            <article
              className={styles.noteBody}
              dangerouslySetInnerHTML={{ __html: renderMd(draft || ask?.answer || '') }}
            />
          )}
        </section>
      )}
    </div>
  )
}
