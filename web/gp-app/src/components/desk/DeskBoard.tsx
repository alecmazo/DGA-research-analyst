import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type MouseEvent as RMouseEvent,
} from 'react'
import styles from './DeskBoard.module.css'
import { TicketStatusDot } from './TicketStatusDot'

export type CardId =
  | 'watchlist'
  | 'owned'
  | 'pulse'
  | 'reports'
  | 'analyst'
  | 'strategist'
  | 'wire'
  | 'mpulse'
  | 'movers'
  | 'analyze'
  | 'health'
  | 'drawdowns'
  | 'research'
  | 'letters'

export type CardLayout = {
  x: number
  y: number
  w: number
  h: number
  collapsed?: boolean
}

export type DeskLayoutMap = Record<CardId, CardLayout>

/**
 * Stable storage key — never bump this for new cards.
 * Versioned legacy keys are read once and migrated so user layouts survive deploys.
 */
const STORAGE_KEY = 'dga.desk.layout'
const LEGACY_KEYS = [
  'dga.desk.layout.v3',
  'dga.desk.layout.v2',
  'dga.desk.layout.v1',
]

/**
 * First visit, and the Desk menu's Daily layout.
 * Open: watchlist, owned companies directly under it, reports, analyst, analyze.
 * Collapsed on the next row: morning note, headlines, movers, strategist.
 * Parked as collapsed strips: wire, health.
 * Load flow and repo flow live on Settings → Flows.
 * A saved layout is never replaced by this map.
 */
const DEFAULT_LAYOUT: DeskLayoutMap = {
  watchlist: { x: 0, y: 0, w: 400, h: 360 },
  owned: { x: 0, y: 376, w: 400, h: 220 },
  reports: { x: 416, y: 0, w: 370, h: 440 },
  analyst: { x: 802, y: 0, w: 370, h: 248 },
  analyze: { x: 802, y: 264, w: 370, h: 500 },
  pulse: { x: 0, y: 612, w: 281, h: 280, collapsed: true },
  mpulse: { x: 297, y: 612, w: 281, h: 400, collapsed: true },
  movers: { x: 594, y: 612, w: 281, h: 420, collapsed: true },
  strategist: { x: 891, y: 612, w: 281, h: 380, collapsed: true },
  wire: { x: 0, y: 672, w: 1172, h: 380, collapsed: true },
  health: { x: 0, y: 732, w: 1172, h: 180, collapsed: true },
  drawdowns: { x: 0, y: 792, w: 1172, h: 528 },
  research: { x: 0, y: 1336, w: 1172, h: 360 },
  letters: { x: 0, y: 1712, w: 1172, h: 560 },
}

function cloneLayout(map: DeskLayoutMap): DeskLayoutMap {
  return JSON.parse(JSON.stringify(map)) as DeskLayoutMap
}

const ALL_IDS = Object.keys(DEFAULT_LAYOUT) as CardId[]

const MIN_W = 260
const MIN_H = 120
const GRID = 24

function snap(n: number, min = 0): number {
  return Math.max(min, Math.round(n / GRID) * GRID)
}
const COLLAPSED_H = 44

function isLayout(v: unknown): v is CardLayout {
  if (!v || typeof v !== 'object') return false
  const o = v as CardLayout
  return (
    typeof o.x === 'number' &&
    typeof o.y === 'number' &&
    typeof o.w === 'number' &&
    typeof o.h === 'number'
  )
}

function readRawLayout(): Partial<DeskLayoutMap> | null {
  try {
    for (const key of [STORAGE_KEY, ...LEGACY_KEYS]) {
      const raw = localStorage.getItem(key)
      if (!raw) continue
      const parsed = JSON.parse(raw) as Partial<DeskLayoutMap>
      if (parsed && typeof parsed === 'object') return parsed
    }
  } catch {
    /* ignore */
  }
  return null
}

function rectH(L: CardLayout): number {
  return L.collapsed ? COLLAPSED_H : L.h
}

function maxBottom(ids: readonly CardId[], map: Partial<DeskLayoutMap>): number {
  let max = 0
  for (const id of ids) {
    const L = map[id]
    if (!isLayout(L)) continue
    max = Math.max(max, L.y + rectH(L))
  }
  return max
}

/**
 * Merge saved user positions onto defaults.
 * - Existing cards keep the user's x/y/w/h/collapsed forever.
 * - New cards (not in saved map) get defaults, or stack below the board if
 *   the default would sit on top of an empty area after a sparse layout.
 */
function withoutMarkets(saved: Partial<DeskLayoutMap> | null): Partial<DeskLayoutMap> | null {
  if (!saved) return saved
  const mk = (saved as { markets?: CardLayout }).markets
  if (!isLayout(mk)) return saved
  const block = (mk.collapsed ? COLLAPSED_H : mk.h) + 16
  const next: Partial<DeskLayoutMap> = { ...saved }
  delete (next as { markets?: CardLayout }).markets
  for (const id of ALL_IDS) {
    const L = next[id]
    if (!isLayout(L)) continue
    const overlaps = L.x < mk.x + mk.w && L.x + L.w > mk.x
    if (overlaps && L.y >= mk.y + (mk.collapsed ? COLLAPSED_H : mk.h) - 4) {
      next[id] = { ...L, y: Math.max(0, L.y - block) }
    }
  }
  return next
}

/** Pull cards up when a removed desk card (markets, load flow, repo flow) left a hole. */
function dropRemovedCard(saved: Partial<DeskLayoutMap> | null, id: string): Partial<DeskLayoutMap> | null {
  if (!saved) return saved
  const bag = saved as Partial<DeskLayoutMap> & Record<string, CardLayout | undefined>
  const mk = bag[id]
  const next: Partial<DeskLayoutMap> & Record<string, CardLayout | undefined> = { ...bag }
  delete next[id]
  if (!isLayout(mk)) return next
  const block = rectH(mk) + 16
  for (const cid of ALL_IDS) {
    const L = next[cid]
    if (!isLayout(L)) continue
    const overlaps = L.x < mk.x + mk.w && L.x + L.w > mk.x
    if (overlaps && L.y >= mk.y + rectH(mk) - 4) {
      next[cid] = { ...L, y: Math.max(0, L.y - block) }
    }
  }
  return next
}

function overlapsX(a: CardLayout, b: CardLayout): boolean {
  return a.x < b.x + b.w && a.x + a.w > b.x
}

/** Put Owned Companies under the watchlist and push that column down. */
function seatOwnedUnderWatchlist(map: DeskLayoutMap): void {
  const wl = map.watchlist
  if (!isLayout(wl)) return
  const gap = 16
  const h = DEFAULT_LAYOUT.owned.h
  const y = wl.y + wl.h + gap
  const block = h + gap
  for (const id of ALL_IDS) {
    if (id === 'owned' || id === 'watchlist') continue
    const L = map[id]
    if (!isLayout(L)) continue
    if (overlapsX(L, wl) && L.y >= wl.y + wl.h - 4) {
      map[id] = { ...L, y: L.y + block }
    }
  }
  map.owned = { x: wl.x, y, w: wl.w, h, collapsed: false }
}

function mergeLayout(saved: Partial<DeskLayoutMap> | null): DeskLayoutMap {
  saved = dropRemovedCard(dropRemovedCard(withoutMarkets(saved), 'repo'), 'flow')
  if (!saved) return cloneLayout(DEFAULT_LAYOUT)

  const out: DeskLayoutMap = { ...DEFAULT_LAYOUT }
  const kept: CardId[] = []
  const missing: CardId[] = []

  for (const id of ALL_IDS) {
    if (isLayout(saved[id])) {
      out[id] = {
        x: Math.max(0, Number(saved[id]!.x)),
        y: Math.max(0, Number(saved[id]!.y)),
        w: Math.max(MIN_W, Number(saved[id]!.w)),
        h: Math.max(MIN_H, Number(saved[id]!.h)),
        collapsed: !!saved[id]!.collapsed,
      }
      kept.push(id)
    } else {
      missing.push(id)
    }
  }

  // Owned Companies always opens directly under the watchlist the first time
  // it appears. Other new cards still stack under the board the user saved.
  if (!isLayout(saved.owned)) {
    seatOwnedUnderWatchlist(out)
  }
  const stack = missing.filter((id) => id !== 'owned')
  if (kept.length && stack.length) {
    const anchored = ALL_IDS.filter(
      (id) => id === 'owned' || isLayout(saved[id]),
    )
    let y = maxBottom(anchored, out) + 16
    for (const id of stack) {
      const def = DEFAULT_LAYOUT[id]
      out[id] = { ...def, x: def.x, y, w: def.w, h: def.h }
      y += def.h + 16
    }
  }

  return out
}

function loadLayout(): DeskLayoutMap {
  const saved = readRawLayout()
  const merged = mergeLayout(saved)
  // Migrate legacy keys → stable key so later deploys never "lose" the layout.
  if (saved) {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(merged))
      for (const k of LEGACY_KEYS) {
        try {
          localStorage.removeItem(k)
        } catch {
          /* ignore */
        }
      }
    } catch {
      /* ignore */
    }
  }
  return merged
}

function saveLayout(m: DeskLayoutMap) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(m))
  } catch {
    /* ignore */
  }
}

type CardDef = {
  id: CardId
  title: string
  badge?: ReactNode
  action?: ReactNode
  flush?: boolean
  children: ReactNode
}

type Props = {
  cards: CardDef[]
  title?: ReactNode
  meta?: ReactNode
  extraActions?: ReactNode
  onRefresh?: () => void
  refreshBusy?: boolean
}

export function DeskBoard({
  cards,
  title,
  meta,
  extraActions,
  onRefresh,
  refreshBusy,
}: Props) {
  const [layout, setLayout] = useState<DeskLayoutMap>(() => loadLayout())
  const [analyzeTall, setAnalyzeTall] = useState(false)
  const boardRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<{
    id: CardId
    mode: 'move' | 'resize'
    startX: number
    startY: number
    orig: CardLayout
  } | null>(null)
  const [zTop, setZTop] = useState<CardId | null>(null)

  useEffect(() => {
    const onProg = (ev: Event) => {
      setAnalyzeTall(Boolean((ev as CustomEvent).detail))
    }
    window.addEventListener('dga-analyze-progress', onProg)
    return () => window.removeEventListener('dga-analyze-progress', onProg)
  }, [])

  const persist = useCallback((next: DeskLayoutMap) => {
    setLayout(next)
    saveLayout(next)
  }, [])

  const patch = useCallback(
    (id: CardId, partial: Partial<CardLayout>) => {
      setLayout((prev) => {
        const next = { ...prev, [id]: { ...prev[id], ...partial } }
        saveLayout(next)
        return next
      })
    },
    [],
  )

  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      const d = dragRef.current
      if (!d) return
      const dx = e.clientX - d.startX
      const dy = e.clientY - d.startY
      if (d.mode === 'move') {
        patch(d.id, {
          x: snap(d.orig.x + dx),
          y: snap(d.orig.y + dy),
        })
      } else {
        patch(d.id, {
          w: snap(d.orig.w + dx, MIN_W),
          h: snap(d.orig.h + dy, MIN_H),
          collapsed: false,
        })
      }
    }
    const onUp = () => {
      dragRef.current = null
      document.body.style.userSelect = ''
      document.body.style.cursor = ''
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    return () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
  }, [patch])

  const startMove = (id: CardId, e: RMouseEvent) => {
    if ((e.target as HTMLElement).closest('button, a, input, select, textarea'))
      return
    e.preventDefault()
    setZTop(id)
    dragRef.current = {
      id,
      mode: 'move',
      startX: e.clientX,
      startY: e.clientY,
      orig: { ...layout[id] },
    }
    document.body.style.userSelect = 'none'
    document.body.style.cursor = 'grabbing'
  }

  const startResize = (id: CardId, e: RMouseEvent) => {
    e.preventDefault()
    e.stopPropagation()
    setZTop(id)
    dragRef.current = {
      id,
      mode: 'resize',
      startX: e.clientX,
      startY: e.clientY,
      orig: { ...layout[id] },
    }
    document.body.style.userSelect = 'none'
    document.body.style.cursor = 'nwse-resize'
  }

  const boardH = useMemo(() => {
    let max = 640
    for (const id of Object.keys(layout) as CardId[]) {
      const L = layout[id]
      const h = L.collapsed ? COLLAPSED_H : L.h
      max = Math.max(max, L.y + h + 24)
    }
    return max
  }, [layout])

  const restoreDaily = () => {
    if (
      !window.confirm(
        'Restore the daily desk layout? Card positions you have dragged will be replaced.',
      )
    )
      return
    persist(cloneLayout(DEFAULT_LAYOUT))
  }

  const setAllCollapsed = (collapsed: boolean) => {
    setLayout((prev) => {
      const next = { ...prev }
      for (const id of ALL_IDS) {
        if (!isLayout(next[id])) continue
        next[id] = { ...next[id], collapsed }
      }
      saveLayout(next)
      return next
    })
  }

  const toggleCollapsed = (id: CardId) => {
    setLayout((prev) => {
      const cur = prev[id] || DEFAULT_LAYOUT[id]
      const next = {
        ...prev,
        [id]: { ...cur, collapsed: !cur.collapsed },
      }
      saveLayout(next)
      return next
    })
    setZTop(id)
  }

  // Re-merge if product ships new card ids while the tab is open (hot reload).
  useEffect(() => {
    setLayout((prev) => {
      let changed = false
      const next = { ...prev }
      for (const id of ALL_IDS) {
        if (!isLayout(next[id])) {
          changed = true
          break
        }
      }
      if (!changed) return prev
      const merged = mergeLayout(prev)
      saveLayout(merged)
      return merged
    })
  }, [])

  return (
    <div className={styles.wrap}>
      <div className={styles.hintBar}>
        <div className={styles.hintLeft}>
          {title != null && <strong className={styles.deskTitle}>{title}</strong>}
          {meta != null && <span className={styles.deskMeta}>{meta}</span>}
          <span className={styles.hintText}>
            Drag to move · resize snaps to a 24px grid · click title to collapse · Daily layout is in the Desk menu
          </span>
        </div>
        <div className={styles.hintActions}>
          {extraActions}
          {refreshBusy ? (
            <span className={styles.refreshingNow} aria-live="polite" aria-busy="true">
              Refreshing<span className={styles.refreshDots} />
            </span>
          ) : null}
          <select
            className={`${styles.deskPull} ${refreshBusy ? styles.deskPullBusy : ''}`}
            value=""
            disabled={refreshBusy}
            aria-label="Desk actions"
            aria-busy={refreshBusy || undefined}
            title="Refresh, collapse, expand, or restore the daily layout"
            onChange={(e) => {
              const v = e.target.value
              e.currentTarget.value = ''
              if (refreshBusy) return
              if (v === 'refresh') onRefresh?.()
              else if (v === 'collapse') setAllCollapsed(true)
              else if (v === 'expand') setAllCollapsed(false)
              else if (v === 'daily') restoreDaily()
            }}
          >
            <option value="" disabled>
              {refreshBusy ? 'Refreshing...' : 'Desk'}
            </option>
            <option value="refresh">Refresh</option>
            <option value="collapse">Collapse all</option>
            <option value="expand">Expand all</option>
            <option value="daily">Daily layout</option>
          </select>
          <TicketStatusDot />
        </div>
      </div>
      <div
        ref={boardRef}
        className={styles.board}
        style={{ minHeight: boardH }}
      >
        {cards.map((card) => {
          const L = layout[card.id] || DEFAULT_LAYOUT[card.id]
          const collapsed = !!L.collapsed
          const h = collapsed
            ? COLLAPSED_H
            : card.id === 'analyze' && analyzeTall
              ? Math.max(L.h, 420)
              : L.h
          return (
            <section
              key={card.id}
              data-desk-widget={card.id}
              data-collapsed={collapsed ? '1' : '0'}
              className={`${styles.card} ${collapsed ? styles.collapsed : ''}`}
              style={{
                left: L.x,
                top: L.y,
                width: L.w,
                height: h,
                zIndex: zTop === card.id ? 20 : 5,
              }}
            >
              <header
                className={styles.head}
                onMouseDown={(e) => startMove(card.id, e)}
                onDoubleClick={(e) => {
                  // Double-click header (not controls) toggles collapse
                  if (
                    (e.target as HTMLElement).closest(
                      'button, a, input, select, textarea',
                    )
                  )
                    return
                  e.preventDefault()
                  toggleCollapsed(card.id)
                }}
              >
                <button
                  type="button"
                  className={styles.collapse}
                  title={collapsed ? 'Expand card' : 'Collapse card'}
                  aria-expanded={!collapsed}
                  aria-label={collapsed ? `Expand ${card.title}` : `Collapse ${card.title}`}
                  onMouseDown={(e) => {
                    // Never start a drag from the chevron
                    e.stopPropagation()
                  }}
                  onClick={(e) => {
                    e.preventDefault()
                    e.stopPropagation()
                    toggleCollapsed(card.id)
                  }}
                >
                  <span className={styles.collapseIcon} aria-hidden>
                    {collapsed ? '▸' : '▾'}
                  </span>
                </button>
                <button
                  type="button"
                  className={styles.titleWrap}
                  title={
                    collapsed
                      ? 'Click to expand · drag ⠿ to move'
                      : 'Click to collapse · drag ⠿ to move'
                  }
                  onMouseDown={(e) => {
                    // Allow drag from title area (not a form control for startMove skip)
                    // but click still toggles — handled below via click without drag
                    e.stopPropagation()
                  }}
                  onClick={(e) => {
                    e.preventDefault()
                    e.stopPropagation()
                    toggleCollapsed(card.id)
                  }}
                >
                  <h2 className={styles.title}>{card.title}</h2>
                  {card.badge != null && (
                    <span className={styles.badge}>{card.badge}</span>
                  )}
                  {collapsed && (
                    <span className={styles.collapsedHint}>collapsed</span>
                  )}
                </button>
                {card.action != null && !collapsed && (
                  <div
                    className={styles.action}
                    onMouseDown={(e) => e.stopPropagation()}
                    onClick={(e) => e.stopPropagation()}
                  >
                    {card.action}
                  </div>
                )}
                <span
                  className={styles.dragHint}
                  title="Drag to move"
                  onMouseDown={(e) => startMove(card.id, e)}
                >
                  ⠿
                </span>
              </header>
              {!collapsed && (
                <div
                  className={
                    card.flush ? styles.bodyFlush : styles.body
                  }
                >
                  {card.children}
                </div>
              )}
              {!collapsed && (
                <div
                  className={styles.resize}
                  onMouseDown={(e) => startResize(card.id, e)}
                  title="Drag to resize"
                />
              )}
            </section>
          )
        })}
      </div>
    </div>
  )
}
