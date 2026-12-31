import { useEffect, useMemo, useState, type MouseEvent } from 'react'
import { useLocation, useSearchParams } from 'react-router-dom'
import { SupportFab } from '@/components/support/SupportFab'
import {
  api,
  downloadAuth,
  type Quote,
  type ReportDelta,
  type ReportDetail,
  type ReportHistory,
  type ReportHistoryVersion,
} from '@/lib/api'
import { getCachedUser } from '@/lib/auth'
import { publishQuotes } from '@/lib/quoteBook'
import { filedCoverPrice, impliedUpside, reportDay } from '@/lib/coverPrice'
import { fmtPct, fmtPx, pctClass, printEngineName, relativeTime, scrubPrintEngineNames } from '@/lib/format'
import { shortModelLabel } from '@/lib/localOllama'
import { grokEarningsHref } from '@/lib/grokEarnings'
import { renderMd, reportMarkdown } from '@/lib/md'
import { PrintLetterhead } from '@/components/brand/PrintLetterhead'
import { CompanyDashboard } from './financials/CompanyDashboard'
import { ReportFlow } from './ReportFlow'
import styles from './ReportPage.module.css'

function fmtTarget(v: number | null | undefined) {
  if (v == null || Number.isNaN(Number(v))) return '—'
  const n = Number(v)
  return `$${n >= 100 ? n.toFixed(0) : n.toFixed(2)}`
}

function deltaBits(dlt: ReportDelta | null | undefined): string[] {
  if (!dlt) return []
  const bits: string[] = []
  if (dlt.rating_changed) {
    bits.push(
      `Rating ${(dlt.rating?.from || '—')} → ${(dlt.rating?.to || '—')}`,
    )
  }
  if (dlt.pt_changed || dlt.price_target?.from != null) {
    const ch = dlt.price_target?.chg_pct
    bits.push(
      `Target ${fmtTarget(dlt.price_target?.from)} → ${fmtTarget(dlt.price_target?.to)}` +
        (ch != null ? ` (${ch >= 0 ? '+' : ''}${Number(ch).toFixed(1)}%)` : ''),
    )
  }
  if (dlt.upside_pct?.chg_pp != null) {
    const pp = Number(dlt.upside_pct.chg_pp)
    bits.push(`Upside ${pp >= 0 ? '+' : ''}${pp.toFixed(1)} pp`)
  }
  const pxFrom = dlt.current_price?.from
  const pxTo = dlt.current_price?.to
  if (pxFrom != null && pxTo != null && Math.abs(Number(pxTo) - Number(pxFrom)) >= 0.01) {
    bits.push(`Report price ${fmtPx(pxFrom)} → ${fmtPx(pxTo)}`)
  }
  if (dlt.days_since_prior != null) {
    bits.push(`${dlt.days_since_prior}d since prior`)
  }
  return bits
}

export function ReportPage() {
  const loc = useLocation()
  const [params, setParams] = useSearchParams()
  const ticker = (params.get('ticker') || '').toUpperCase()
  const isolated = loc.pathname.replace(/\/$/, '').endsWith('/local-report')
  const provider = isolated ? 'local' : (params.get('provider') || 'grok').toLowerCase()
  const localModelQuery = isolated ? (params.get('model') || '') : ''

  const [data, setData] = useState<ReportDetail | null>(null)
  const [quote, setQuote] = useState<Quote | null>(null)
  const [history, setHistory] = useState<ReportHistory | null>(null)
  const [viewId, setViewId] = useState<string | number>('current')
  const [viewMd, setViewMd] = useState<string | null>(null)
  const [viewSnap, setViewSnap] = useState<ReportHistoryVersion | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [histBusy, setHistBusy] = useState(false)
  const [sharing, setSharing] = useState(false)
  const [excelBusy, setExcelBusy] = useState(false)
  const [docBusy, setDocBusy] = useState(false)
  const [pptBusy, setPptBusy] = useState(false)
  const [menu, setMenu] = useState<{ x: number; y: number; id: string | number } | null>(null)
  const [deleting, setDeleting] = useState(false)
  const canDelete = (() => {
    const role = getCachedUser()?.role
    return role === 'gp' || role === 'admin'
  })()

  useEffect(() => {
    if (isolated || provider !== 'local' || !ticker) return
    const url = `/gp/local-report?ticker=${encodeURIComponent(ticker)}`
    window.location.replace(url)
  }, [isolated, provider, ticker])

  useEffect(() => {
    const engine = isolated ? 'local' : printEngineName(provider)
    document.title = ticker ? `${ticker} · ${engine} report · DGA` : 'Report · DGA'
  }, [ticker, provider, isolated])

  useEffect(() => {
    if (!ticker) {
      setErr('Missing ticker')
      setLoading(false)
      return
    }
    let alive = true
    ;(async () => {
      setLoading(true)
      setErr(null)
      setViewId('current')
      setViewMd(null)
      setViewSnap(null)
      setQuote(null)
      try {
        const modelBit = localModelQuery
          ? `&model=${encodeURIComponent(localModelQuery)}`
          : ''
        const reportPath =
          `/api/report/${encodeURIComponent(ticker)}?provider=${encodeURIComponent(provider)}&as_stored=1${modelBit}`
        const loadReport = async () => {
          try {
            return await api<ReportDetail>(reportPath)
          } catch (e) {
            const msg = e instanceof Error ? e.message : ''
            if (!/Failed to fetch|NetworkError|Load failed/i.test(msg)) throw e
            await new Promise((resolve) => setTimeout(resolve, 500))
            return await api<ReportDetail>(reportPath)
          }
        }
        const [r, h] = await Promise.all([
          loadReport(),
          api<ReportHistory>(
            `/api/report/${encodeURIComponent(ticker)}/history?provider=${encodeURIComponent(provider)}`,
          ).catch(() => null),
        ])
        if (!alive) return
        setData(r)
        setHistory(h)
        if (h?.current) setViewSnap(h.current)
        api<Quote>(`/api/quote/${encodeURIComponent(ticker)}`)
          .then((q) => {
            if (!alive || q?.price == null) return
            setQuote(q)
            publishQuotes({
              [ticker]: { price: q.price, pct: q.pct ?? q.pct_change ?? null },
            })
          })
          .catch(() => {})
      } catch (e) {
        if (alive) setErr(e instanceof Error ? e.message : 'Failed to load report')
      } finally {
        if (alive) setLoading(false)
      }
    })()
    return () => {
      alive = false
    }
  }, [ticker, provider, localModelQuery])

  useEffect(() => {
    if (!menu) return
    const close = () => setMenu(null)
    window.addEventListener('click', close)
    window.addEventListener('scroll', close, true)
    return () => {
      window.removeEventListener('click', close)
      window.removeEventListener('scroll', close, true)
    }
  }, [menu])

  const loadVersion = async (id: string | number) => {
    if (!ticker) return
    setHistBusy(true)
    try {
      if (id === 'current') {
        setViewId('current')
        setViewMd(null)
        setViewSnap(history?.current || null)
        return
      }
      const v = await api<{
        report_md?: string
        rating?: string | null
        price_target?: number | null
        upside_pct?: number | null
        generated_at?: string | null
        id?: number
      }>(
        `/api/report/${encodeURIComponent(ticker)}/version/${encodeURIComponent(String(id))}`,
      )
      setViewId(id)
      setViewMd(v.report_md || '')
      setViewSnap({
        id: v.id ?? id,
        rating: v.rating,
        price_target: v.price_target,
        upside_pct: v.upside_pct,
        generated_at: v.generated_at,
        is_current: false,
      })
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not load version')
    } finally {
      setHistBusy(false)
    }
  }

  const openVersionMenu = (event: MouseEvent, id: string | number) => {
    if (!canDelete) return
    event.preventDefault()
    event.stopPropagation()
    setMenu({ x: event.clientX, y: event.clientY, id })
  }

  const deleteVersion = async (id: string | number) => {
    if (!ticker || deleting) return
    setMenu(null)
    const ok = window.confirm(
      id === 'current'
        ? `Delete the current ${ticker} report? It is removed from the desk, Dropbox, and the database. Older versions stay.`
        : `Delete this older ${ticker} version? It is removed from the database. The current report stays.`,
    )
    if (!ok) return
    setDeleting(true)
    setErr(null)
    try {
      await api(
        `/api/report/${encodeURIComponent(ticker)}/version/${encodeURIComponent(String(id))}?provider=${encodeURIComponent(provider)}`,
        { method: 'DELETE' },
      )
      const h = await api<ReportHistory>(
        `/api/report/${encodeURIComponent(ticker)}/history?provider=${encodeURIComponent(provider)}`,
      ).catch(() => null)
      setHistory(h)
      const showArchived = async (snap: ReportHistoryVersion | undefined) => {
        if (!snap) {
          setViewId('current')
          setViewMd(null)
          setViewSnap(null)
          setData(null)
          setErr('This version was deleted.')
          return
        }
        const v = await api<{
          report_md?: string
          rating?: string | null
          price_target?: number | null
          upside_pct?: number | null
          generated_at?: string | null
          id?: number
        }>(
          `/api/report/${encodeURIComponent(ticker)}/version/${encodeURIComponent(String(snap.id))}`,
        )
        setViewId(snap.id)
        setViewMd(v.report_md || '')
        setViewSnap({
          id: v.id ?? snap.id,
          rating: v.rating,
          price_target: v.price_target,
          upside_pct: v.upside_pct,
          generated_at: v.generated_at,
          is_current: false,
        })
      }
      if (String(id) === 'current') {
        try {
          const modelBit = localModelQuery
            ? `&model=${encodeURIComponent(localModelQuery)}`
            : ''
          const r = await api<ReportDetail>(
            `/api/report/${encodeURIComponent(ticker)}?provider=${encodeURIComponent(provider)}&as_stored=1${modelBit}`,
          )
          const same = (r.provider || provider).toLowerCase() === provider
            && !String(r.note || '').toLowerCase().includes('not found')
          if (same && reportMarkdown(r)) {
            setData(r)
            setViewId('current')
            setViewMd(null)
            setViewSnap(h?.current || null)
          } else {
            setData(r)
            await showArchived(h?.versions?.[0])
          }
        } catch {
          await showArchived(h?.versions?.[0])
        }
      } else if (String(viewId) === String(id)) {
        if (h?.current) {
          setViewId('current')
          setViewMd(null)
          setViewSnap(h.current)
        } else {
          await showArchived(h?.versions?.[0])
        }
      }
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not delete this version')
    } finally {
      setDeleting(false)
    }
  }

  const currentMd = reportMarkdown(data)
  const md = viewId === 'current' ? currentMd : viewMd || ''
  const pct = quote?.pct ?? quote?.pct_change ?? data?.pct_change ?? null
  const shownMd = md
  const shownProvider = isolated ? 'local' : (data?.provider || provider).toLowerCase()
  const showRail = !!ticker
  const localModel = (data?.model || 'gpt-oss-20b-finance').trim()
  const localLabel = `local · ${localModel}`
  const printName = isolated || shownProvider === 'local' ? localLabel : printEngineName(shownProvider)
  const html = useMemo(() => {
    if (!shownMd) return ''
    const rendered = renderMd(shownMd)
    if (isolated || shownProvider === 'local') return rendered
    return scrubPrintEngineNames(rendered)
  }, [shownMd, isolated, shownProvider])
  const engines = new Set(
    (data?.providers || []).map((p) => String(p || '').toLowerCase()),
  )
  if (shownProvider) engines.add(shownProvider)
  const switchGrok = engines.has('grok')
  const switchClaude = engines.has('claude')
  const switchAstra = engines.has('astra')
  const switchDeepseek = engines.has('deepseek')
  const switchLocal = !isolated && engines.has('local')
  const showEngineSwitch =
    !isolated &&
    [switchGrok, switchClaude, switchAstra, switchDeepseek].filter(Boolean).length > 1

  const switchEngine = (pv: string) => {
    if (!ticker || pv === shownProvider) return
    setParams({ ticker, provider: pv })
  }

  const dlt =
    data?.delta_from_prior ||
    history?.current?.delta_from_prior ||
    history?.delta_from_prior ||
    null
  const vc = isolated
    ? history?.current?.version_count || history?.version_count || 1
    : data?.version_count ||
      history?.current?.version_count ||
      history?.version_count ||
      1
  const bits = deltaBits(dlt)
  const showDelta =
    viewId === 'current' &&
    dlt &&
    (dlt.rating_changed ||
      dlt.pt_changed ||
      dlt.upside_pct?.chg_pp != null ||
      (vc > 1 && dlt.days_since_prior != null) ||
      dlt.has_change ||
      bits.length > 0)

  const versions = history?.versions || []
  const showTimeline = Boolean(history?.current || versions.length)

  const displayRating = viewSnap?.rating ?? data?.rating
  const displayTarget = viewSnap?.price_target ?? data?.price_target
  const storedUpside = viewSnap?.upside_pct ?? data?.upside_pct
  const filed = filedCoverPrice(md)
  const reportPrice =
    filed?.price ??
    (viewId === 'current' ? data?.current_price : viewSnap?.current_price) ??
    null
  const displayUpside =
    impliedUpside(displayTarget == null ? null : Number(displayTarget), reportPrice) ??
    storedUpside
  const displayWhen =
    viewId === 'current'
      ? data?.generated_at || data?.report_date
      : viewSnap?.generated_at || viewSnap?.report_date
  const reportWhen = filed?.asOf || displayWhen

  const downloadExcel = async () => {
    if (!ticker) return
    setExcelBusy(true)
    try {
      await downloadAuth(
        `/api/download/${encodeURIComponent(ticker)}/xlsx?provider=${encodeURIComponent(shownProvider)}`,
        `${ticker}_DGA_Model.xlsx`,
        { overwrite: true, openAfter: true },
      )
    } catch (e) {
      if (e instanceof Error && e.name === 'AbortError') return
      alert('Excel export failed: ' + (e instanceof Error ? e.message : e))
    } finally {
      setExcelBusy(false)
    }
  }

  const downloadDocx = async () => {
    if (!ticker) return
    setDocBusy(true)
    try {
      await downloadAuth(
        `/api/download/${encodeURIComponent(ticker)}/docx?provider=${encodeURIComponent(shownProvider)}`,
        shownProvider === 'local'
          ? `${ticker}_DGA_Report_local.docx`
          : `${ticker}_DGA_Report.docx`,
      )
    } catch (e) {
      alert('Word download failed: ' + (e instanceof Error ? e.message : e))
    } finally {
      setDocBusy(false)
    }
  }

  const downloadPptx = async () => {
    if (!ticker) return
    setPptBusy(true)
    try {
      await downloadAuth(
        `/api/download/${encodeURIComponent(ticker)}/pptx?provider=${encodeURIComponent(shownProvider)}`,
        shownProvider === 'local'
          ? `${ticker}_DGA_Presentation_local.pptx`
          : `${ticker}_DGA_Presentation.pptx`,
      )
    } catch (e) {
      alert(
        'PowerPoint download failed: ' +
          (e instanceof Error ? e.message : e) +
          ' — run Analyze with Presentation on if no deck is stored yet.',
      )
    } finally {
      setPptBusy(false)
    }
  }

  const exportBusy = pptBusy || docBusy || excelBusy || sharing
  const exportLabel = pptBusy
    ? 'PowerPoint…'
    : docBusy
      ? 'Word…'
      : excelBusy
        ? 'Excel…'
        : sharing
          ? 'Sending…'
          : 'Export'

  const onExportAction = (v: string) => {
    if (v === 'gamma') {
      if (data?.gamma_url) {
        window.open(data.gamma_url, '_blank', 'noopener,noreferrer')
      } else if (shownProvider === 'local' && ticker) {
        void (async () => {
          setSharing(true)
          try {
            const d = await api<{ gamma_url?: string; detail?: string }>(
              '/api/local/gamma',
              { method: 'POST', body: JSON.stringify({ ticker }) },
            )
            if (!d.gamma_url) throw new Error(d.detail || 'Gamma did not return a link')
            setData((prev) => (prev ? { ...prev, gamma_url: d.gamma_url } : prev))
            window.open(d.gamma_url, '_blank', 'noopener,noreferrer')
          } catch (e) {
            alert('Gamma failed: ' + (e instanceof Error ? e.message : e))
          } finally {
            setSharing(false)
          }
        })()
      }
    } else if (v === 'ppt') void downloadPptx()
    else if (v === 'word') void downloadDocx()
    else if (v === 'excel') void downloadExcel()
    else if (v === 'print') window.print()
    else if (v === 'share') void sharePdf()
  }

  const sharePdf = async () => {
    if (!html || !ticker) return
    const def = getCachedUser()?.email || ''
    const to = window.prompt('Email this report PDF to:', def)
    if (!to) return
    setSharing(true)
    try {
      const d = await api<{ ok?: boolean; detail?: string }>(
        `/api/report/${encodeURIComponent(ticker)}/email`,
        {
          method: 'POST',
          body: JSON.stringify({
            to,
            provider: shownProvider,
            version_id: viewId === 'current' ? undefined : String(viewId),
            html,
            price: fmtPx(reportPrice),
            day: fmtPct(pct),
            rating: displayRating || '—',
            target: fmtTarget(displayTarget),
            upside: fmtPct(displayUpside),
            when:
              (viewId === 'current' ? '' : 'prior · ') +
              (displayWhen ? relativeTime(displayWhen) : ''),
            version_label: vc > 1 ? `v${vc}` : '',
            note: data?.note || '',
            day_tone: pctClass(pct) || '',
            upside_tone: pctClass(displayUpside) || '',
            delta_title: showDelta
              ? `Δ since prior Analyze ${vc > 1 ? `(v${vc})` : ''}`
              : '',
            delta_bits: showDelta
              ? bits.length
                ? bits.join(' · ')
                : 'Thesis re-run archived (headline numbers similar)'
              : '',
            delta_note: showDelta
              ? 'Each Analyze is a timestamped snapshot. Priors are kept. New reports include a Thesis Continuity section when a prior exists.'
              : '',
          }),
        },
      )
      if (!d.ok) throw new Error(d.detail || 'Send failed')
      alert('Sent to ' + to)
    } catch (e) {
      alert('Email failed: ' + (e instanceof Error ? e.message : e))
    } finally {
      setSharing(false)
    }
  }

  return (
    <div className={isolated ? `${styles.page} ${styles.pageLocal}` : styles.page}>
      <PrintLetterhead
        doc="Research Report"
        meta={[
          ticker,
          printName,
          displayWhen ? relativeTime(displayWhen) : '',
        ]}
      />
      <header className={styles.head}>
        <div className={styles.title}>
          <strong>{ticker || '—'}</strong>
          <span className={styles.prov} data-p={shownProvider}>
            {isolated || shownProvider === 'local' ? localLabel : printName.toUpperCase()}
          </span>
          {vc >= 1 && (
            <span className={styles.verBadge} title="This engine's run count">
              v{vc}
            </span>
          )}
          {displayWhen && (
            <span className={styles.meta}>
              {viewId === 'current' ? '' : 'prior · '}
              {relativeTime(displayWhen)}
            </span>
          )}
          {data?.note && <span className={styles.note}>{data.note}</span>}
        </div>
        <div className={`${styles.actions} ${styles.noPrint}`}>
          {isolated && (data?.local_models || []).length > 1 && (
            <div className={styles.engineSwitch} role="tablist" aria-label="Local model">
              {(data?.local_models || []).map((row) => (
                <button
                  key={row.model}
                  type="button"
                  role="tab"
                  title={row.model}
                  aria-selected={data?.model === row.model}
                  className={`${styles.engineBtn} ${data?.model === row.model ? styles.engineOn : ''}`}
                  disabled={loading}
                  onClick={() => setParams({ ticker, model: row.model })}
                >
                  {shortModelLabel(row.model)}
                </button>
              ))}
            </div>
          )}
          {showEngineSwitch && (
            <div className={styles.engineSwitch} role="tablist" aria-label="Report engine">
              {switchGrok && (
              <button
                type="button"
                role="tab"
                aria-selected={shownProvider === 'grok'}
                className={`${styles.engineBtn} ${shownProvider === 'grok' ? styles.engineOn : ''}`}
                data-p="grok"
                disabled={loading}
                onClick={() => switchEngine('grok')}
                title="Show Grok report"
              >
                Grok
              </button>
              )}
              {switchClaude && (
              <button
                type="button"
                role="tab"
                aria-selected={shownProvider === 'claude'}
                className={`${styles.engineBtn} ${shownProvider === 'claude' ? styles.engineOn : ''}`}
                data-p="claude"
                disabled={loading}
                onClick={() => switchEngine('claude')}
                title="Show Claude report"
              >
                Claude
              </button>
              )}
              {switchAstra && (
              <button
                type="button"
                role="tab"
                aria-selected={shownProvider === 'astra'}
                className={`${styles.engineBtn} ${shownProvider === 'astra' ? styles.engineOn : ''}`}
                data-p="astra"
                disabled={loading}
                onClick={() => switchEngine('astra')}
                title="Show GPT 6.3 Astra report"
              >
                GPT-Astra
              </button>
              )}
              {switchDeepseek && (
              <button
                type="button"
                role="tab"
                aria-selected={shownProvider === 'deepseek'}
                className={`${styles.engineBtn} ${shownProvider === 'deepseek' ? styles.engineOn : ''}`}
                data-p="deepseek"
                disabled={loading}
                onClick={() => switchEngine('deepseek')}
                title="Show DeepSeek report"
              >
                DeepSeek
              </button>
              )}
              {switchLocal && (
                <button
                  type="button"
                  role="tab"
                  aria-selected={shownProvider === 'local'}
                  className={`${styles.engineBtn} ${shownProvider === 'local' ? styles.engineOn : ''}`}
                  data-p="local"
                  disabled={loading}
                  onClick={() => switchEngine('local')}
                  title="Show the local finance model report"
                >
                  Local
                </button>
              )}
            </div>
          )}
          {ticker && (
            <a
              className={styles.grokOut}
              href={grokEarningsHref(ticker)}
              target="_blank"
              rel="noopener noreferrer"
              title="Opens grok.com on this computer and asks the free Grok to dissect this company's latest earnings release."
            >
              Dissect on Grok
            </a>
          )}
          <select
            className={styles.exportPull}
            value=""
            disabled={loading || exportBusy || !ticker}
            aria-label="Export and share"
            aria-busy={exportBusy || undefined}
            title="Gamma, PowerPoint, Word, Excel, print, or email"
            onChange={(e) => {
              const v = e.target.value
              e.currentTarget.value = ''
              if (exportBusy) return
              onExportAction(v)
            }}
          >
            <option value="" disabled>
              {exportLabel}
            </option>
            {data?.gamma_url || shownProvider === 'local' ? (
              <option value="gamma">Gamma deck</option>
            ) : null}
            <option value="ppt">PowerPoint</option>
            <option value="word" disabled={data?.has_docx === false}>
              Word
            </option>
            <option value="excel">Excel</option>
            <option value="print" disabled={!html}>
              Print
            </option>
            <option value="share" disabled={!html}>
              Share
            </option>
          </select>
        </div>
      </header>

      <div className={styles.metrics}>
        <div>
          <span>Report Price</span>
          <strong>{fmtPx(reportPrice)}</strong>
          {reportWhen && <em className={styles.metricDate}>{reportDay(reportWhen)}</em>}
        </div>
        <div>
          <span>Day</span>
          <strong className={pctClass(pct)}>{fmtPct(pct)}</strong>
        </div>
        <div>
          <span>Rating</span>
          <strong>{displayRating || '—'}</strong>
        </div>
        <div>
          <span>Target</span>
          <strong>{fmtTarget(displayTarget)}</strong>
        </div>
        <div>
          <span>Upside</span>
          <strong className={pctClass(displayUpside)}>{fmtPct(displayUpside)}</strong>
        </div>
      </div>

      {showDelta && (
        <div className={styles.deltaBanner} role="status">
          <div className={styles.deltaTitle}>
            Δ since prior Analyze {vc > 1 ? `(v${vc})` : ''}
          </div>
          <div className={styles.deltaBits}>
            {bits.length ? bits.join(' · ') : 'Thesis re-run archived (headline numbers similar)'}
          </div>
          <div className={styles.deltaNote}>
            Each Analyze is a timestamped snapshot. Priors are kept — pick a version below to re-read
            the old thesis. New reports include a <strong>Thesis Continuity</strong> section when a
            prior exists.
          </div>
        </div>
      )}

      {showTimeline && (
        <div className={`${styles.timeline} ${styles.noPrint}`}>
          <div className={styles.timelineLabel}>
            Thesis timeline · {(history?.current ? 1 : 0) + versions.length} snapshot
            {(history?.current ? 1 : 0) + versions.length === 1 ? '' : 's'}
            {histBusy ? ' · loading…' : ''}
            {deleting ? ' · deleting…' : ''}
          </div>
          {canDelete ? (
            <div className={styles.timelineHint}>Right-click a version to delete it.</div>
          ) : null}
          <div className={styles.timelineChips}>
            {history?.current && (
              <button
                type="button"
                className={`${styles.histChip} ${viewId === 'current' ? styles.histChipOn : ''}`}
                onClick={() => void loadVersion('current')}
                onContextMenu={(event) => openVersionMenu(event, 'current')}
              >
                Current
                {history.current.generated_at
                  ? ` · ${relativeTime(history.current.generated_at)}`
                  : ''}
                {history.current.rating ? ` · ${history.current.rating}` : ''}
                {history.current.price_target != null
                  ? ` · ${fmtTarget(history.current.price_target)}`
                  : ''}
              </button>
            )}
            {versions.slice(0, 12).map((v) => (
              <button
                key={String(v.id)}
                type="button"
                className={`${styles.histChip} ${viewId === v.id ? styles.histChipOn : ''}`}
                onClick={() => void loadVersion(v.id)}
                onContextMenu={(event) => openVersionMenu(event, v.id)}
              >
                {v.generated_at ? relativeTime(v.generated_at) : `#${v.id}`}
                {v.rating ? ` · ${v.rating}` : ''}
                {v.price_target != null ? ` · ${fmtTarget(v.price_target)}` : ''}
              </button>
            ))}
          </div>
        </div>
      )}

      {menu && (
        <div
          className={styles.versionMenu}
          style={{ left: menu.x, top: menu.y }}
          onClick={(event) => event.stopPropagation()}
          onContextMenu={(event) => event.preventDefault()}
        >
          <button
            type="button"
            className={styles.versionMenuItem}
            onClick={() => void deleteVersion(menu.id)}
          >
            Delete report
          </button>
        </div>
      )}

      <div className={showRail ? `${styles.body} ${styles.bodySplit}` : styles.body}>
        <div className={showRail ? styles.stageMain : undefined}>
          {loading && <div className={styles.empty}>Loading report…</div>}
          {err && <div className={styles.err}>{err}</div>}
          {!loading && !err && shownMd && (
            <ReportFlow
              ticker={ticker}
              markdown={shownMd}
              scrub={!(isolated || shownProvider === 'local')}
            />
          )}
          {!loading && !err && !shownMd && (
            <div className={styles.empty}>
              Report loaded but has no text content. Try another engine or re-run Analyze.
            </div>
          )}
        </div>
        {showRail && (
          <aside className={styles.stageRail} aria-label="Financials">
            <CompanyDashboard
              ticker={ticker}
              snapshot
              rail
              reportPrice={reportPrice}
              reportTarget={displayTarget == null ? null : Number(displayTarget)}
            />
          </aside>
        )}
      </div>
      <div className={styles.noPrint}>
        <SupportFab />
      </div>
    </div>
  )
}

export { openReportWindow } from '@/lib/openWindows'
