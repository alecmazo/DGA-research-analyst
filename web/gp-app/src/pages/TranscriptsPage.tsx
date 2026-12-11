import { useCallback, useEffect, useState } from 'react'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { Empty, Spinner } from '@/components/ui/Empty'
import { api } from '@/lib/api'
import { LibraryTree, type OpenTranscript } from '@/components/transcripts/LibraryTree'
import { ShowFinder } from '@/components/transcripts/ShowFinder'
import { PodcastCleanup } from '@/components/transcripts/PodcastCleanup'
import { TranscriptAsk } from '@/components/transcripts/TranscriptAsk'
import page from './page.module.css'
import styles from './TranscriptsPage.module.css'

type CoverageRow = {
  ticker?: string
  quarters?: number
  chunks?: number
  latest_call?: string
  freshness?: string
  freshness_label?: string
  days_since_latest?: number | null
  latest_source?: string
  sources?: string[]
}

type Coverage = {
  ok?: boolean
  error?: string
  freshness_summary?: Record<string, number>
  source_summary?: Record<string, { transcripts?: number; chunks?: number }>
  needs_topup_count?: number
  needs_topup?: string[]
  universe?:
    | number
    | {
        saved_reports?: number
        indexed?: number
        missing?: number
        missing_tickers?: string[]
      }
  note?: string
  coverage?: CoverageRow[]
  cost_hint?: string | { text?: string; note?: string }
  mode?: string
}

type YtRow = {
  id?: string
  title?: string
  url?: string
  person?: string
  created_at?: string
  company_count?: number
}

function asText(v: unknown): string {
  if (v == null) return '—'
  if (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean')
    return String(v)
  if (typeof v === 'object' && v && 'text' in v)
    return String((v as { text: unknown }).text)
  if (typeof v === 'object' && v && 'note' in v)
    return String((v as { note: unknown }).note)
  try {
    return JSON.stringify(v)
  } catch {
    return '—'
  }
}

export function TranscriptsPage() {
  const [data, setData] = useState<Coverage | null>(null)
  const [ytList, setYtList] = useState<YtRow[]>([])
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState<string | null>(null)
  const [status, setStatus] = useState<string | null>(null)

  const [ytUrl, setYtUrl] = useState('')
  const [ytPerson, setYtPerson] = useState('')
  const [ytBusy, setYtBusy] = useState(false)

  const [openDoc, setOpenDoc] = useState<OpenTranscript | null>(null)
  const [focus, setFocus] = useState<{ id: string; nonce: number } | null>(null)
  const [cleanupOpen, setCleanupOpen] = useState(false)
  const [libraryReload, setLibraryReload] = useState(0)
  const [refreshing, setRefreshing] = useState(false)

  const load = useCallback(async () => {
    setErr(null)
    try {
      const [cov, list] = await Promise.all([
        api<Coverage>('/api/transcripts/calls/coverage'),
        api<{ transcripts?: YtRow[] } | YtRow[]>('/api/transcripts').catch(
          () => [],
        ),
      ])
      setData(cov)
      const rows = Array.isArray(list)
        ? list
        : Array.isArray((list as { transcripts?: YtRow[] }).transcripts)
          ? (list as { transcripts: YtRow[] }).transcripts
          : []
      setYtList(rows)
      return true
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Failed to load transcripts')
      return false
    } finally {
      setLoading(false)
    }
  }, [])

  const refreshPage = async () => {
    if (refreshing) return
    setRefreshing(true)
    setStatus(
      'Refreshing the transcript library and the call-coverage table. This reloads stored interviews and indexed calls. It does not download new transcripts.',
    )
    try {
      const ok = await load()
      if (ok) {
        setLibraryReload((n) => n + 1)
        setStatus('Refreshed the transcript library and the call-coverage table.')
      } else {
        setStatus(null)
      }
    } finally {
      setRefreshing(false)
    }
  }

  useEffect(() => {
    void load()
  }, [load])

  const pollJob = async (jobId: string, pathPrefix: string) => {
    // 58-name top-up can run 20–40 min. Old 5-minute cap claimed "finished"
    // while the worker was still on ticker 8.
    for (let i = 0; i < 480; i++) {
      await new Promise((r) => setTimeout(r, 5000))
      try {
        const j = await api<{
          status?: string
          label?: string
          error?: string
          progress?: { label?: string; pct?: number }
        }>(`${pathPrefix}/${encodeURIComponent(jobId)}`)
        const st = j.status || ''
        setStatus(j.progress?.label || j.label || st || 'Working…')
        if (st === 'done' || st === 'failed' || st === 'error' || st === 'canceled') {
          if (st !== 'done') {
            setErr(j.error || j.label || 'Job failed')
          }
          return st
        }
      } catch {
        /* keep */
      }
    }
    setStatus('Still running on the server — tap Refresh in a few minutes.')
    return 'timeout'
  }

  const ingestYt = async () => {
    if (!ytUrl.trim()) {
      setErr('Paste a YouTube URL first.')
      return
    }
    setYtBusy(true)
    setErr(null)
    setStatus('Starting YouTube ingest…')
    try {
      const j = await api<{ job_id?: string; ok?: boolean; error?: string }>(
        '/api/transcripts/youtube',
        {
          method: 'POST',
          body: JSON.stringify({
            url: ytUrl.trim(),
            person: ytPerson.trim() || null,
          }),
        },
      )
      if (j.job_id) {
        const st = await pollJob(j.job_id, '/api/transcripts/jobs')
        if (st === 'timeout') return
      }
      setStatus('✓ Ingest finished — refreshing…')
      setYtUrl('')
      await load()
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Ingest failed')
    } finally {
      setYtBusy(false)
    }
  }

  const fresh = data?.freshness_summary || {}
  const uni =
    data?.universe && typeof data.universe === 'object'
      ? data.universe
      : null

  const coverage = Array.isArray(data?.coverage) ? data!.coverage! : []

  return (
    <div className={page.page}>
      <header className={page.hero}>
        <div>
          <p className={page.kicker}>Research</p>
          <h1 className={page.h1}>Transcripts</h1>
          <p className={page.sub}>
            One library for interviews and earnings calls. Shows, speakers,
            tickers, and quarters are labeled in the folder tree.
          </p>
        </div>
        <div className={page.heroActions}>
          <Button
            size="sm"
            variant="secondary"
            aria-expanded={cleanupOpen}
            onClick={() => setCleanupOpen((open) => !open)}
          >
            Clean up
          </Button>
          <Button
            size="sm"
            variant="secondary"
            disabled={refreshing}
            aria-busy={refreshing}
            title="Reload the transcript library and the call-coverage table. This does not download new calls."
            onClick={() => void refreshPage()}
          >
            {refreshing ? 'Refreshing…' : 'Refresh'}
          </Button>
        </div>
      </header>

      {err && <div className={page.bannerErr}>{err}</div>}
      {status && <div className={styles.status}>{status}</div>}

      {loading ? (
        <Spinner label="Loading transcript coverage…" />
      ) : (
        <>
          {cleanupOpen && (
            <PodcastCleanup
              onChanged={() => {
                setLibraryReload((n) => n + 1)
                setOpenDoc(null)
              }}
            />
          )}

          <ShowFinder
            onOpen={(id) => setFocus({ id, nonce: Date.now() })}
          />

          <Panel title="Transcript library" badge="Interviews · Earnings calls" flush>
            <LibraryTree
              onOpen={setOpenDoc}
              focusId={focus?.id}
              focusNonce={focus?.nonce || 0}
              reloadKey={libraryReload}
            />
          </Panel>

          <TranscriptAsk openDoc={openDoc} />

          <Panel title="Ingest a YouTube transcript" badge="~$0.02–0.05">
              <p className={styles.hint}>
                Paste a YouTube URL (interview, keynote, fireside). We pull the
                transcript and extract companies mentioned.
              </p>
              <input
                className={styles.input}
                placeholder="https://www.youtube.com/watch?v=…"
                value={ytUrl}
                onChange={(e) => setYtUrl(e.target.value)}
              />
              <div className={styles.row}>
                <input
                  className={styles.input}
                  placeholder="Speaker (optional)"
                  value={ytPerson}
                  onChange={(e) => setYtPerson(e.target.value)}
                />
                <Button
                  variant="primary"
                  size="sm"
                  disabled={ytBusy}
                  onClick={() => void ingestYt()}
                >
                  {ytBusy ? '…' : 'Ingest ▶'}
                </Button>
              </div>
              {ytList.length > 0 && (
                <ul className={styles.ytList}>
                  {ytList.slice(0, 12).map((t, i) => (
                    <li key={t.id || i}>
                      <strong>{t.title || t.url || 'Transcript'}</strong>
                      {t.person && <span> · {t.person}</span>}
                    </li>
                  ))}
                </ul>
              )}
          </Panel>

          <div className={styles.kpiRow}>
            {Object.entries(fresh).map(([k, v]) => (
              <div key={k} className={styles.kpi}>
                <div className={styles.kpiLabel}>{k}</div>
                <div className={styles.kpiVal}>
                  {typeof v === 'number' ? v : asText(v)}
                </div>
              </div>
            ))}
            <div className={styles.kpi}>
              <div className={styles.kpiLabel}>Needs top-up</div>
              <div className={styles.kpiVal}>
                {data?.needs_topup_count ?? '—'}
              </div>
            </div>
            {uni && (
              <div className={styles.kpi}>
                <div className={styles.kpiLabel}>Missing</div>
                <div className={styles.kpiVal}>{uni.missing ?? '—'}</div>
              </div>
            )}
          </div>

          <Panel title="Call index coverage" badge={coverage.length || '0'} flush>
            {!coverage.length ? (
              <Empty
                title="No call chunks indexed yet"
                sub="Refresh all, beside the desk watchlist and saved reports, fills calls from 2023 on."
              />
            ) : (
              <div className={styles.tableWrap}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      <th>Ticker</th>
                      <th>Freshness</th>
                      <th>Latest call</th>
                      <th className="tabular">Days</th>
                      <th className="tabular">Qtrs</th>
                      <th>Source</th>
                    </tr>
                  </thead>
                  <tbody>
                    {coverage.slice(0, 120).map((c, i) => (
                      <tr key={`${c.ticker}-${i}`}>
                        <td className={styles.tk}>{c.ticker || '—'}</td>
                        <td>
                          <span
                            className={`${styles.fresh} ${
                              styles[`f_${c.freshness || ''}`] || ''
                            }`}
                          >
                            {c.freshness_label || c.freshness || '—'}
                          </span>
                        </td>
                        <td>{c.latest_call || '—'}</td>
                        <td className="tabular">
                          {c.days_since_latest ?? '—'}
                        </td>
                        <td className="tabular">{c.quarters ?? '—'}</td>
                        <td className={styles.src}>
                          {c.latest_source ||
                            (c.sources && c.sources[0]) ||
                            '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </>
      )}
    </div>
  )
}
