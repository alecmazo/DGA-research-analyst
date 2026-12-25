import { useCallback, useEffect, useMemo, useState } from 'react'
import { Button } from '@/components/ui/Button'
import { api } from '@/lib/api'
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

  useEffect(() => {
    let alive = true
    ;(async () => {
      setLoading(true)
      setErr(null)
      setNote(null)
      try {
        const data = await api<NoteDetail>(
          `/api/finance-manager/notes/${encodeURIComponent(noteId)}`,
        )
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

  const load = useCallback(async () => {
    setErr(null)
    try {
      const data = await api<ListResponse>('/api/finance-manager/notes')
      const rows = Array.isArray(data?.notes) ? data.notes : []
      setNotes(rows.filter((row) => row && row.id))
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not load research notes')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load, refreshKey])

  return (
    <div className={styles.wrap}>
      {loading && notes.length === 0 && !err ? (
        <p className={styles.empty}>Loading research notes…</p>
      ) : null}
      {err ? <p className={styles.error}>Could not load research notes.</p> : null}
      {!loading && !err && notes.length === 0 ? (
        <p className={styles.empty}>No research notes yet.</p>
      ) : null}
      {notes.length > 0 ? (
        <ul className={styles.list}>
          {notes.map((note) => (
            <li key={note.id}>
              <button
                type="button"
                className={styles.row}
                onClick={() => setOpenId(note.id)}
              >
                <span className={styles.rowTitle}>{note.title || note.id}</span>
                <span className={styles.rowDate}>{noteDate(note) || '—'}</span>
              </button>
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
