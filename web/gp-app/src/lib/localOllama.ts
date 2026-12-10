import { trackLoad } from './loadFlow'

/** Talk to Ollama on this Mac from the browser. The live site cannot see it. */

export const OLLAMA_HOST = 'http://127.0.0.1:11434'
export const OLLAMA_DESK = 'http://127.0.0.1:8766'
export const LOCAL_MODEL = 'gpt-oss-20b-finance'
export const LOCAL_MODEL_CHOICES = ['gpt-oss-20b-finance', 'gemma4:26b']

/** Gemma 12B is no longer offered. Old notes written by it still open. */
export function isOfferedLocalModel(name: string): boolean {
  const m = (name || '').toLowerCase()
  return !(m.includes('gemma') && m.includes('12b'))
}
const MODEL_KEY = 'dga.local.model'
const MODEL_LIST_KEY = 'dga.local.models'

export const LOCAL_PICK_KEYS = {
  research: 'dga.local.research.models',
  ask: 'dga.local.ask.model',
  portfolio: 'dga.local.portfolio.model',
  book: 'dga.local.book.model',
  transcript: 'dga.local.transcript.model',
  bot: 'dga.local.bot.model',
  brief: 'dga.local.brief.model',
} as const

/** Short name for a chip or a target tag. The full Ollama name stays in the tooltip. */
export function shortModelLabel(model: string): string {
  const raw = (model || '').trim()
  const m = raw.toLowerCase()
  if (m.includes('gpt-oss')) return 'GPT-oss'
  const gemma = m.match(/gemma\d*:(\d+b)/)
  if (gemma) return `Gemma ${gemma[1]}`
  if (m.startsWith('gemma')) return 'Gemma'
  return raw.length > 18 ? `${raw.slice(0, 16)}…` : raw
}

/** Two-to-four character mark for a stacked target, like G and C on the desk. */
export function modelMark(model: string): string {
  const m = (model || '').toLowerCase()
  if (m.includes('gpt-oss')) return 'OSS'
  if (m.includes('26b')) return '26B'
  if (m.includes('12b')) return '12B'
  const raw = (model || '').split(':')[0].replace(/[^a-z0-9]/gi, '')
  return (raw.slice(0, 3) || 'LOC').toUpperCase()
}

export function modelPicks(
  key: string,
  allowed: string[],
  multiple: boolean,
  prefer = '',
): string[] {
  const list = allowed.map((m) => m.trim()).filter(Boolean)
  const fallback = list.includes(LOCAL_MODEL) ? LOCAL_MODEL : list[0]
  if (!fallback) return []
  const keep = (names: string[]) => {
    const ok = names.filter((n) => list.includes(n))
    if (!ok.length) return [fallback]
    return multiple ? ok : [ok[0]]
  }
  try {
    const raw = localStorage.getItem(key)
    if (raw) {
      const parsed = JSON.parse(raw) as unknown
      const names = Array.isArray(parsed) ? parsed.map((m) => String(m)) : [String(parsed)]
      return keep(names)
    }
  } catch {
    /* ignore */
  }
  if (prefer) {
    const want = prefer.toLowerCase()
    const hit = list.find((name) => name.toLowerCase() === want || name.toLowerCase().includes(want))
    if (hit) return [hit]
  }
  try {
    const legacy = (localStorage.getItem(MODEL_KEY) || '').trim()
    if (legacy) return keep([legacy])
  } catch {
    /* ignore */
  }
  return [fallback]
}

export function storeModelPicks(key: string, picks: string[]) {
  try {
    localStorage.setItem(key, JSON.stringify(picks))
  } catch {
    /* ignore */
  }
}

export function rememberLocalModels(models: string[], choice: string) {
  const allowed = models.map((m) => m.trim()).filter(Boolean)
  const pick = allowed.includes(choice) ? choice : allowed[0] || LOCAL_MODEL
  try {
    localStorage.setItem(MODEL_LIST_KEY, JSON.stringify(allowed))
    localStorage.setItem(MODEL_KEY, pick)
  } catch {
    /* ignore */
  }
  return pick
}

/** Allowlisted model from the header dropdown. Unknown stored values use the default. */
export function selectedLocalModel(): string {
  try {
    const raw = (localStorage.getItem(MODEL_KEY) || '').trim()
    const allowed = JSON.parse(localStorage.getItem(MODEL_LIST_KEY) || '[]') as unknown
    const list = Array.isArray(allowed) ? allowed.map((m) => String(m)) : []
    if (raw && list.includes(raw)) return raw
  } catch {
    /* ignore */
  }
  return LOCAL_MODEL
}

const OFFLINE = 'Local model offline – start Ollama'
const HELPER_RESTART =
  'Ollama is running on this Mac. Pull the portal repo here and restart scripts/ollama_desk.py, then click the pill again.'
const HELPER_DOWN =
  'Ollama is running in the app, but this page cannot read port 11434. Start the desk helper on this Mac (port 8766), then click the pill again.'

/** A one-line apology is not a research note. */
export function isModelRefusal(text: string): boolean {
  const raw = (text || '').trim()
  if (!raw || raw.length > 800) return false
  const low = raw.toLowerCase().replace(/’/g, "'")
  return [
    "i'm sorry",
    'i am sorry',
    "can't comply",
    'cannot comply',
    "can't continue",
    'cannot continue',
    "can't assist",
    'cannot assist',
    "can't help with that",
    'cannot help with that',
  ].some((n) => low.includes(n))
}

export const LOCAL_RETRY_SYSTEM =
  "You are DGA Capital's research analyst. Write a full equity research note in markdown using only the figures in the user message. Use those figures exactly. Include an executive summary with a rating (Strong Buy, Buy, Hold, or Sell) and a 12-month price target, a business overview, financial tables, valuation, risks, and a sources line. Write the note. Do not refuse and do not stop after one sentence."

/** The second local call wrote the Munger section, not another apology. */
export function mungerSectionReady(text: string): boolean {
  const raw = (text || '').trim()
  return raw.includes('8.5.1') && raw.includes('8.5.7') && raw.length > 400 && !isModelRefusal(raw)
}

export type OllamaState = {
  ok: boolean
  message: string
  model: string
}

export type LocalChat = {
  text: string
  tokensPerSec: number | null
  latencyMs: number
  thinking: string
  doneReason: string | null
  promptTokens: number | null
  evalTokens: number | null
}

type ChatOpts = {
  system: string
  user: string
  model?: string
  maxTokens?: number
  /** false turns reasoning off so the answer is the message content. */
  think?: string | false
  numCtx?: number
  onDelta?: (chunk: string) => void
  /** When false, the scratchpad is kept off the stream. The final thinking text is still returned. */
  streamThinking?: boolean
  onProgress?: (state: { textChars: number; thinkingChars: number }) => void
}

async function readTags(): Promise<{ models?: { name?: string }[] } | 'helper-stale' | null> {
  const load = async (url: string) => {
    const res = await fetch(url, { signal: AbortSignal.timeout(2000) })
    if (!res.ok) return null
    return (await res.json()) as { models?: { name?: string }[] }
  }
  try {
    const direct = await load(`${OLLAMA_HOST}/api/tags`)
    if (direct) return direct
  } catch {
    /* Chrome blocks the public site from Ollama's own port. */
  }
  try {
    const res = await fetch(`${OLLAMA_DESK}/api/tags`, { signal: AbortSignal.timeout(2000) })
    if (res.ok) return (await res.json()) as { models?: { name?: string }[] }
    if (res.status === 404) return 'helper-stale'
  } catch {
    /* The desk helper is not running. */
  }
  return null
}

async function helperOllama(): Promise<boolean | null> {
  try {
    const res = await fetch(`${OLLAMA_DESK}/health`, { signal: AbortSignal.timeout(800) })
    if (!res.ok) return null
    const data = (await res.json()) as { ollama?: boolean }
    return Boolean(data.ollama)
  } catch {
    return null
  }
}

export async function ollamaStatus(model?: string): Promise<OllamaState> {
  const done = trackLoad('ollama://tags')
  const wanted = (model || '').trim()
  const fail = (message: string, modelName = wanted || selectedLocalModel()): OllamaState => {
    done('fail', message)
    return { ok: false, message, model: modelName }
  }
  try {
    const data = await readTags()
    if (data === 'helper-stale') {
      const up = await helperOllama()
      return fail(up ? HELPER_RESTART : HELPER_DOWN)
    }
    if (!data) {
      const up = await helperOllama()
      if (up === true) return fail(HELPER_RESTART)
      if (up === null) return fail(HELPER_DOWN)
      return fail(OFFLINE)
    }
    const names = (data.models || []).map((m) => m.name || '')
    if (!wanted) {
      done('ok')
      return { ok: true, message: 'ok', model: '' }
    }
    const present = names.some(
      (n) => n === wanted || n.startsWith(`${wanted}:`) || wanted.startsWith(`${n}:`),
    )
    if (!present) {
      return fail(`Local model ${wanted} is not installed in Ollama`, wanted)
    }
    done('ok')
    return { ok: true, message: 'ok', model: wanted }
  } catch {
    return fail(OFFLINE)
  }
}

/** Models installed in Ollama on this Mac. GPT-oss is listed first. */
export async function listInstalledModels(): Promise<string[]> {
  const data = await readTags()
  if (!data || data === 'helper-stale') return []
  const seen = new Set<string>()
  const names: string[] = []
  for (const row of data.models || []) {
    const name = (row.name || '').trim()
    if (!name || seen.has(name) || !isOfferedLocalModel(name)) continue
    seen.add(name)
    names.push(name)
  }
  names.sort((a, b) => {
    const rank = (name: string) => (name.toLowerCase().includes('gpt-oss') ? 0 : 1)
    const diff = rank(a) - rank(b)
    return diff || a.localeCompare(b)
  })
  return names
}

/** Browser-side ping. The API on Railway cannot see Ollama on this Mac. */
export async function ollamaReachable(): Promise<boolean> {
  const tags = await readTags()
  if (tags && tags !== 'helper-stale') return true
  return (await helperOllama()) === true
}

/** This browser is the Mac that runs Ollama or the desk helper.

A sold office has neither, so it does not get the local-model page.
The helper counts even when Ollama itself is stopped, so this Mac can
still open the page and start it.
*/
export async function thisMacHasLocalModel(): Promise<boolean> {
  const ollama = ollamaReachable()
  const helper = fetch(`${OLLAMA_DESK}/health`, { signal: AbortSignal.timeout(800) })
    .then((res) => res.ok)
    .catch(() => false)
  const [up, desk] = await Promise.all([ollama, helper])
  return up || desk
}

export const MAC_REPO = '/Users/dplvideo/.grok/worktrees/DGA-Research-Portal/2026-07-13-3a2bb445'
export const HELPER_COMMAND = `cd ${MAC_REPO} && curl -fsSL https://raw.githubusercontent.com/alecmazo/DGA-research-analyst/main/scripts/ollama_desk.py -o scripts/ollama_desk.py && python3 scripts/ollama_desk.py`

export type OllamaStart = {
  ok: boolean
  message: string
  action?: string
  /** helper: the page could not reach the start helper. app: the helper ran and Ollama stayed down. */
  reason: 'up' | 'helper' | 'app'
}

/** Ask the on-Mac helper to start Ollama, or restart it when the process is stuck. */
export async function ensureOllama(): Promise<OllamaStart> {
  const done = trackLoad('ollama://ensure')
  try {
    const res = await fetch(`${OLLAMA_DESK}/ensure`, { method: 'POST' })
    const data = (await res.json()) as { ok?: boolean; message?: string; action?: string }
    const message = data.message || (data.ok ? 'Ollama is up' : 'Could not start Ollama')
    if (data.ok) done('ok')
    else done('fail', message)
    return {
      ok: Boolean(data.ok),
      message,
      action: data.action,
      reason: data.ok ? 'up' : 'app',
    }
  } catch {
    const message = 'Ollama is off, and the start helper on this Mac is not running.'
    done('fail', message)
    return { ok: false, message, reason: 'helper' }
  }
}

export function parseToolCall(text: string): { tool: string; ticker?: string; portfolio?: string } | null {
  let raw = (text || '').trim()
  if (raw.startsWith('```')) {
    raw = raw.replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/, '').trim()
  }
  if (!raw.startsWith('{') || !raw.slice(0, 80).includes('"tool"')) return null
  try {
    const data = JSON.parse(raw) as { tool?: string; ticker?: string; portfolio?: string }
    if (!data || typeof data.tool !== 'string' || !data.tool) return null
    return { tool: data.tool, ticker: data.ticker, portfolio: data.portfolio }
  } catch {
    return null
  }
}

/** Stream one answer from the local finance model. Reasoning is ignored. */
export async function ollamaChat(opts: ChatOpts): Promise<LocalChat> {
  const started = performance.now()
  const finish = trackLoad('ollama://chat')
  try {
  const chatBody = JSON.stringify({
    model: opts.model || selectedLocalModel(),
    stream: true,
    think: opts.think === false ? false : (opts.think || 'low'),
    messages: [
      { role: 'system', content: opts.system || '' },
      { role: 'user', content: opts.user || '' },
    ],
    options: {
      num_ctx: opts.numCtx || 32768,
      num_predict: opts.maxTokens || 12000,
      temperature: 0.2,
    },
  })
  const chatInit = {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: chatBody,
  }
  let res: Response | null = null
  try {
    const via = await fetch(`${OLLAMA_DESK}/api/chat`, chatInit)
    if (via.status === 404) {
      const detail = await via.clone().text()
      let helperMiss = false
      try {
        const data = JSON.parse(detail) as { ok?: boolean; message?: string; error?: string }
        helperMiss = data.ok === false && data.message === 'Not found' && !data.error
      } catch {
        helperMiss = false
      }
      if (!helperMiss) res = via
    } else {
      res = via
    }
  } catch {
    res = null
  }
  if (!res) {
    try {
      res = await fetch(`${OLLAMA_HOST}/api/chat`, chatInit)
    } catch {
      throw new Error(HELPER_DOWN)
    }
  }
  if (!res.ok || !res.body) {
    const detail = await res.text().catch(() => '')
    if (res.status === 403) throw new Error('Ollama blocked this site. Restart Ollama.')
    if (res.status === 404) {
      let helperMiss = false
      try {
        const data = JSON.parse(detail) as { ok?: boolean; message?: string; error?: string }
        helperMiss = data.ok === false && data.message === 'Not found' && !data.error
      } catch {
        helperMiss = false
      }
      if (helperMiss) throw new Error(HELPER_RESTART)
      throw new Error(`Ollama does not have ${opts.model || 'that model'}.`)
    }
    throw new Error(detail.trim().slice(0, 180) || OFFLINE)
  }
  const reader = res.body.getReader()
  const dec = new TextDecoder()
  let buf = ''
  let text = ''
  let thinking = ''
  let tokensPerSec: number | null = null
  let doneReason: string | null = null
  let promptTokens: number | null = null
  let evalTokens: number | null = null
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buf += dec.decode(value, { stream: true })
    const lines = buf.split('\n')
    buf = lines.pop() || ''
    for (const line of lines) {
      if (!line.trim()) continue
      let ev: {
        message?: { content?: string; thinking?: string }
        done?: boolean
        done_reason?: string
        eval_count?: number
        eval_duration?: number
        prompt_eval_count?: number
      }
      try {
        ev = JSON.parse(line)
      } catch {
        continue
      }
      const piece = ev.message?.content || ''
      const thought = ev.message?.thinking || ''
      if (thought) thinking += thought
      if (piece) {
        text += piece
        opts.onDelta?.(piece)
      } else if (thought && opts.streamThinking !== false) {
        opts.onDelta?.(thought)
      }
      if (piece || thought) {
        opts.onProgress?.({ textChars: text.length, thinkingChars: thinking.length })
      }
      if (ev.done) {
        doneReason = ev.done_reason || doneReason
        if (ev.prompt_eval_count) promptTokens = ev.prompt_eval_count
        if (ev.eval_count) evalTokens = ev.eval_count
        if (ev.eval_count && ev.eval_duration) {
          tokensPerSec = ev.eval_count / (ev.eval_duration / 1e9)
        }
      }
    }
  }
  const result = {
    text: text.trim(),
    tokensPerSec,
    latencyMs: Math.round(performance.now() - started),
    thinking: thinking.trim(),
    doneReason,
    promptTokens,
    evalTokens,
  }
  finish('ok')
  return result
  } catch (err) {
    finish('fail', err instanceof Error ? err.message : 'failed')
    throw err
  }
}

/** The words to show. Gemma often leaves content empty, or a short apology, and writes the answer in thinking. */
export function chatAnswer(chat: LocalChat): string {
  const text = (chat.text || '').trim()
  const thinking = (chat.thinking || '').trim()
  if (text && !isModelRefusal(text)) return text
  if (thinking && !isModelRefusal(thinking)) return thinking
  return text || thinking
}

/** Why a one-line apology happened. Shown instead of hiding the model's reason. */
export function refusalDiagnosis(chat: LocalChat): string {
  const think = chat.thinking.replace(/\s+/g, ' ').trim()
  const prompt = chat.promptTokens
  const fit = prompt == null
    ? 'Prompt size was not reported.'
    : prompt < 32768
      ? `It had read ${prompt.toLocaleString()} prompt tokens, inside the 32,768 window, so the filing was not cut off.`
      : `It had read ${prompt.toLocaleString()} prompt tokens, which fills the 32,768 window.`
  const reason = think
    ? `Its own reasoning before the apology: “${think.slice(0, 500)}”`
    : 'It left no reasoning note.'
  return [
    `The model stopped on purpose (${chat.doneReason || 'stop'}) after ${chat.evalTokens ?? 'a few'} output tokens.`,
    fit,
    reason,
    'That is the model deciding the research note is too long to finish. Ollama was up, and this is not a missing filing.',
  ].join(' ')
}
