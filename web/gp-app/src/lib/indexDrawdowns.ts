/**
 * Desk index drawdown refresh. POST starts a background job and returns
 * immediately. Listeners poll status; the Desk Refresh never waits on it.
 */
import { api } from './api'

export type DrawdownName = {
  ticker: string
  company: string
  sector: string
  pct_off: number
  high_date: string
  close: number
  high_close: number
}

export type DrawdownBucket = { bucket: string; count: number; pct: number | null }

export type DrawdownSector = {
  sector: string
  members: number
  in_20_60: number
  share_of_sector_pct: number
  over_60: number
}

export type DrawdownIndex = {
  index: string
  index_name: string
  as_of: string
  generated_at?: string
  summary: {
    constituents: number
    analyzed: number
    in_20_60: number
    pct_in_20_60: number | null
    over_60: number
    pct_over_60: number | null
    at_least_20: number
    pct_at_least_20: number | null
    median_pct_off: number | null
  }
  buckets: DrawdownBucket[]
  sectors: DrawdownSector[]
  names_20_60: DrawdownName[]
  names_over_60?: DrawdownName[]
  failures?: { symbol: string; name?: string; reason?: string }[]
  excluded?: { symbol: string; name?: string; reason?: string }[]
  notes?: string[]
}

export type DrawdownLatest = {
  exists: boolean
  indexes?: Record<string, DrawdownIndex>
  as_of?: Record<string, string | null>
}

export type DrawdownStatus = {
  running: boolean
  started?: boolean
  index?: string | null
  done?: string[]
  error?: string | null
  as_of?: Record<string, string | null>
  started_at?: string | null
  finished_at?: string | null
}

type Listener = () => void

const listeners = new Set<Listener>()

export function requestIndexDrawdownPoll() {
  listeners.forEach((fn) => {
    try {
      fn()
    } catch {
      /* ignore one bad subscriber */
    }
  })
}

export function subscribeIndexDrawdownPoll(fn: Listener): () => void {
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
  }
}

/** Kick the background recompute. Safe to call from Desk Refresh. */
export async function kickIndexDrawdownRefresh(): Promise<DrawdownStatus | null> {
  try {
    const st = await api<DrawdownStatus>('/api/index-drawdowns/refresh', {
      method: 'POST',
    })
    requestIndexDrawdownPoll()
    return st
  } catch {
    requestIndexDrawdownPoll()
    return null
  }
}
