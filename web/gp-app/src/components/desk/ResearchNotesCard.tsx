import { useCallback, useEffect, useMemo, useState } from 'react'
import { Button } from '@/components/ui/Button'
import { api, apiRetry } from '@/lib/api'
import { getCachedUser } from '@/lib/auth'
import { delayAfterWatchlist } from '@/lib/deskBoot'
import { renderMd } from '@/lib/md'
import widgetStyles from './deskWidgets.module.css'
import styles from './ResearchNotesCard.module.css'

type NoteSummary = {
  id: string
  title: string
  date_str?: string
  updated_at?: string
  url?: string | null
  has_html?: boolean
}

type NoteDetail = NoteSummary & {
  markdown?: string
  html?: string | null
  created_at?: string
}

type ListResponse = {
  notes?: NoteSummary[]
}

type Props = {
  refreshKey?: number
}

function noteDate(note: { date_str?: string; updated_at?: string }): string {
  const raw = (note.date_str || '').trim()
  if (raw) return raw
  const stamp = (note.updated_at || '').trim()
  if (!stamp) return ''
  const day = stamp.slice(0, 10)
  return /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : stamp
}

function printableGraphic(html: string): string {
  const cleaned = html.replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '')
  const printCss =
    '<style>@media print{html,body{-webkit-print-color-adjust:exact;print-color-adjust:exact;}}</style>'
  if (/<\/head>/i.test(cleaned)) return cleaned.replace(/<\/head>/i, `${printCss}</head>`)
  return `${printCss}${cleaned}`
}

async function loadNote(noteId: string): Promise<NoteDetail> {
  return apiRetry<NoteDetail>(`/api/finance-manager/notes/${encodeURIComponent(noteId)}`)
}

async function printGraphicNote(noteId: string, htmlReady?: string): Promise<void> {
  const win = window.open('', '_blank')
  if (!win) throw new Error('Pop-up blocked. Allow windows for this site, then print again.')
  try {
    win.document.write('<p style="font-family:sans-serif;padding:20px;color:#64748b;">Preparing the graphic note…</p>')
    const html = (htmlReady || '').trim() || String((await loadNote(noteId)).html || '').trim()
    if (!html) throw new Error('This note has no graphic page to print.')
    win.document.open()
    win.document.write(printableGraphic(html))
    win.document.close()
    win.focus()
    window.setTimeout(() => {
      try {
        win.print()
      } catch {
        /* the opened page can still be printed from the browser */
      }
    }, 300)
  } catch (e) {
    try {
      win.close()
    } catch {
      /* */
    }
    throw e
  }
}

async function emailGraphicNote(noteId: string): Promise<string | null> {
  const def = getCachedUser()?.email || ''
  const to = window.prompt('Email this graphic research note to:', def)
  if (!to) return null
  const sent = await api<{ ok?: boolean; detail?: string; sent_to?: string }>(
    `/api/finance-manager/notes/${encodeURIComponent(noteId)}/email`,
    { method: 'POST', body: JSON.stringify({ to }) },
  )
  if (!sent.ok) throw new Error(sent.detail || 'Email failed')
  return sent.sent_to || to
}

function ResearchNoteModal({
  noteId,
  onClose,
}: {
  noteId: string
  onClose: () => void
}) {
  const [note, setNote] = useState<NoteDetail | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState<'print' | 'email' | null>(null)
  const [shareNote, setShareNote] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    ;(async () => {
      setLoading(true)
      setErr(null)
      setNote(null)
      try {
        const data = await loadNote(noteId)
        if (!alive) return
        setNote(data)
      } catch (e) {
        if (!alive) return
        setErr(e instanceof Error ? e.message : 'Could not load this note')
      } finally {
        if (alive) setLoading(false)
      }
    })()
    return () => {
      alive = false
    }
  }, [noteId])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    document.body.style.overflow = 'hidden'
    return () => {
      window.removeEventListener('keydown', onKey)
      document.body.style.overflow = ''
    }
  }, [onClose])

  const html = typeof note?.html === 'string' ? note.html : ''
  const hasHtml = html.trim().length > 0
  const mdHtml = useMemo(
    () => (!hasHtml && note?.markdown ? renderMd(note.markdown) : ''),
    [hasHtml, note?.markdown],
  )
  const reportUrl =
    typeof note?.url === 'string' &&
    (note.url.startsWith('http://') || note.url.startsWith('https://'))
      ? note.url
      : ''

  return (
    <div
      className={styles.overlay}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
      role="presentation"
    >
      <div
        className={styles.modal}
        role="dialog"
        aria-modal="true"
        aria-label={note?.title || 'Research note'}
      >
        <header className={styles.head}>
          <div className={styles.headText}>
            <strong className={styles.title}>{note?.title || 'Research note'}</strong>
            {noteDate(note || {}) ? (
              <span className={styles.date}>{noteDate(note || {})}</span>
            ) : null}
          </div>
          <div className={styles.actions}>
            {hasHtml ? (
              <>
                <Button
                  size="sm"
                  disabled={!!busy || loading}
                  onClick={() => {
                    setBusy('print')
                    setShareNote(null)
                    void printGraphicNote(noteId, typeof note?.html === 'string' ? note.html : '')
                      .catch((e) => setErr(e instanceof Error ? e.message : 'Could not print this note'))
                      .finally(() => setBusy(null))
                  }}
                >
                  {busy === 'print' ? 'Printing…' : 'Print'}
                </Button>
                <Button
                  size="sm"
                  disabled={!!busy || loading}
                  onClick={() => {
                    setBusy('email')
                    setShareNote(null)
                    void emailGraphicNote(noteId)
                      .then((to) => {
                        if (to) setShareNote(`Sent to ${to}`)
                      })
                      .catch((e) => setErr(e instanceof Error ? e.message : 'Could not email this note'))
                      .finally(() => setBusy(null))
                  }}
                >
                  {busy === 'email' ? 'Sending…' : 'Email'}
                </Button>
              </>
            ) : null}
            {reportUrl ? (
              <a
                href={reportUrl}
                target="_blank"
                rel="noopener noreferrer"
                className={styles.fullLink}
              >
                View full report
              </a>
            ) : null}
            <Button size="sm" variant="ghost" onClick={onClose}>
              Close
            </Button>
          </div>
        </header>
        {shareNote ? <div className={styles.shareNote}>{shareNote}</div> : null}
        <div className={hasHtml ? styles.bodyFrame : styles.body}>
          {loading && <div className={styles.empty}>Loading note…</div>}
          {err && <div className={styles.error}>{err}</div>}
          {!loading && !err && hasHtml && (
            <iframe
              className={styles.frame}
              title={note?.title || 'Research note'}
              srcDoc={html}
              sandbox=""
            />
          )}
          {!loading && !err && !hasHtml && mdHtml && (
            <article
              className={widgetStyles.reportMd}
              dangerouslySetInnerHTML={{ __html: mdHtml }}
            />
          )}
          {!loading && !err && !hasHtml && !mdHtml && (
            <div className={styles.empty}>This note has no content.</div>
          )}
        </div>
      </div>
    </div>
  )
}

export function ResearchNotesCard({ refreshKey = 0 }: Props) {
  const [notes, setNotes] = useState<NoteSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState<string | null>(null)
  const [openId, setOpenId] = useState<string | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [shareNote, setShareNote] = useState<string | null>(null)
  const [shareErr, setShareErr] = useState<string | null>(null)

  const load = useCallback(async () => {
    setErr(null)
    setLoading(true)
    try {
      const data = await apiRetry<ListResponse>('/api/finance-manager/notes')
      const rows = Array.isArray(data?.notes) ? data.notes : []
      setNotes(rows.filter((row) => row && row.id))
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not load research notes')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    return delayAfterWatchlist(refreshKey ? 0 : 700, () => void load())
  }, [load, refreshKey])

  return (
    <div className={styles.wrap}>
      {loading && notes.length === 0 && !err ? (
        <p className={styles.empty}>Loading research notes…</p>
      ) : null}
      {err ? (
        <p className={styles.error}>
          Could not load research notes.{' '}
          <button type="button" className={styles.retry} onClick={() => void load()}>
            Retry
          </button>
        </p>
      ) : null}
      {shareErr ? <p className={styles.error}>{shareErr}</p> : null}
      {!loading && !err && notes.length === 0 ? (
        <p className={styles.empty}>No research notes yet.</p>
      ) : null}
      {shareNote ? <p className={styles.shareNote}>{shareNote}</p> : null}
      {notes.length > 0 ? (
        <ul className={styles.list}>
          {notes.map((note) => (
            <li key={note.id} className={styles.item}>
              <button
                type="button"
                className={styles.row}
                onClick={() => setOpenId(note.id)}
              >
                <span className={styles.rowTitle}>{note.title || note.id}</span>
                <span className={styles.rowDate}>{noteDate(note) || '—'}</span>
              </button>
              {note.has_html ? (
                <div className={styles.rowActions}>
                  <Button
                    size="sm"
                    disabled={busyId === note.id}
                    onClick={() => {
                      setBusyId(note.id)
                      setShareNote(null)
                      setShareErr(null)
                      void printGraphicNote(note.id)
                        .catch((e) =>
                          setShareErr(e instanceof Error ? e.message : 'Could not print this note'),
                        )
                        .finally(() => setBusyId(null))
                    }}
                  >
                    Print
                  </Button>
                  <Button
                    size="sm"
                    disabled={busyId === note.id}
                    onClick={() => {
                      setBusyId(note.id)
                      setShareNote(null)
                      setShareErr(null)
                      void emailGraphicNote(note.id)
                        .then((to) => {
                          if (to) setShareNote(`Sent to ${to}`)
                        })
                        .catch((e) =>
                          setShareErr(e instanceof Error ? e.message : 'Could not email this note'),
                        )
                        .finally(() => setBusyId(null))
                    }}
                  >
                    Email
                  </Button>
                </div>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {openId ? (
        <ResearchNoteModal noteId={openId} onClose={() => setOpenId(null)} />
      ) : null}
    </div>
  )
}
