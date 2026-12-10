import {
  lazy,
  Suspense,
  useEffect,
  useState,
  type ComponentType,
  type ReactNode,
} from 'react'
import { BrowserRouter, Navigate, Route, Routes, useParams } from 'react-router-dom'
import { Shell } from '@/components/layout/Shell'
import { DeskPage } from '@/pages/DeskPage'
import { ErrorBoundary } from '@/components/ui/ErrorBoundary'
import { api, type BuildInfo, type MeResponse } from '@/lib/api'
import { thisMacHasLocalModel } from '@/lib/localOllama'
import { portalHomePath, readNavOrder } from '@/lib/navOrder'
import {
  clearSession,
  getCachedUser,
  getToken,
  type GpUser,
} from '@/lib/auth'
import styles from './App.module.css'

function lazyExport<T extends Record<string, unknown>>(
  loader: () => Promise<T>,
  key: keyof T & string,
) {
  return lazy(async () => {
    const mod = await loader()
    return { default: mod[key] as ComponentType }
  })
}

function HomeGate() {
  const order = readNavOrder()
  const firstPage = order.find((id) => id !== 'book')
  const [onMac, setOnMac] = useState<boolean | null>(firstPage === 'local' ? null : false)
  useEffect(() => {
    if (firstPage !== 'local') return
    let alive = true
    void thisMacHasLocalModel().then((ok) => {
      if (alive) setOnMac(ok)
    })
    return () => {
      alive = false
    }
  }, [firstPage])
  if (onMac === null) return null
  const path = portalHomePath(onMac, order)
  if (path === '/desk') {
    return (
      <ErrorBoundary label="Desk">
        <DeskPage />
      </ErrorBoundary>
    )
  }
  return <Navigate to={path} replace />
}

function MergerArbMemoRedirect() {
  const { dealId = '' } = useParams()
  return <Navigate to={`/merger-arb?deal=${encodeURIComponent(dealId)}`} replace />
}

const OptionsPage = lazyExport(() => import('@/pages/OptionsPage'), 'OptionsPage')
const PositionsPage = lazyExport(() => import('@/pages/PositionsPage'), 'PositionsPage')
const FundPage = lazyExport(() => import('@/pages/FundPage'), 'FundPage')
const BuilderPage = lazyExport(() => import('@/pages/BuilderPage'), 'BuilderPage')
const FinancialsPage = lazyExport(() => import('@/pages/FinancialsPage'), 'FinancialsPage')
const IdeasPage = lazyExport(() => import('@/pages/IdeasPage'), 'IdeasPage')
const MungerPage = lazyExport(() => import('@/pages/MungerPage'), 'MungerPage')
const LocalPage = lazyExport(() => import('@/pages/LocalPage'), 'LocalPage')
const PodcastsPage = lazyExport(() => import('@/pages/PodcastsPage'), 'PodcastsPage')
const TranscriptsPage = lazyExport(() => import('@/pages/TranscriptsPage'), 'TranscriptsPage')
const MemosPage = lazyExport(() => import('@/pages/MemosPage'), 'MemosPage')
const SettingsPage = lazyExport(() => import('@/pages/SettingsPage'), 'SettingsPage')
const OfficesPage = lazyExport(() => import('@/pages/OfficesPage'), 'OfficesPage')
const ReportPage = lazyExport(() => import('@/pages/ReportPage'), 'ReportPage')
const LocalPortfolioPage = lazyExport(
  () => import('@/pages/LocalPortfolioPage'),
  'LocalPortfolioPage',
)
const LocalComparePage = lazyExport(
  () => import('@/components/local/LocalCompare'),
  'LocalComparePage',
)
const ResearchAnswerPage = lazyExport(
  () => import('@/pages/ResearchAnswerPage'),
  'ResearchAnswerPage',
)
const ValuationBridgePage = lazyExport(
  () => import('@/pages/ValuationBridgePage'),
  'ValuationBridgePage',
)
const CompsPage = lazyExport(() => import('@/pages/CompsPage'), 'CompsPage')
const GurusPage = lazyExport(() => import('@/pages/GurusPage'), 'GurusPage')
const MergerArbPage = lazyExport(() => import('@/pages/MergerArbPage'), 'MergerArbPage')
const CreditPage = lazyExport(() => import('@/pages/CreditPage'), 'CreditPage')
const ShipPage = lazyExport(() => import('@/pages/ShipPage'), 'ShipPage')

function LocalMacPage() {
  const [onMac, setOnMac] = useState<boolean | null>(null)
  useEffect(() => {
    let alive = true
    void thisMacHasLocalModel().then((ok) => {
      if (alive) setOnMac(ok)
    })
    return () => {
      alive = false
    }
  }, [])
  if (onMac !== true) {
    return (
      <div className={styles.boot}>
        <div className={styles.bootCard}>
          <div className={styles.mark}>DGA</div>
          <h1>On this Mac</h1>
          <p>
            {onMac === null
              ? 'Checking this Mac…'
              : 'The local model stays on the Mac that runs Ollama. This browser cannot reach it.'}
          </p>
        </div>
      </div>
    )
  }
  return (
    <LazyPage label="Local model">
      <LocalPage />
    </LazyPage>
  )
}

function LazyPage({ label, children }: { label: string; children: ReactNode }) {
  return (
    <ErrorBoundary label={label}>
      <Suspense
        fallback={
          <div className={styles.boot}>
            <div className={styles.bootCard}>
              <div className={styles.mark}>DGA</div>
              <h1>{label}</h1>
              <p>Loading…</p>
              <div className={styles.bar} />
            </div>
          </div>
        }
      >
        {children}
      </Suspense>
    </ErrorBoundary>
  )
}

function MustChangeGate({ onDone }: { onDone: (user: GpUser) => void }) {
  const [oldPw, setOldPw] = useState('')
  const [newPw, setNewPw] = useState('')
  const [confirm, setConfirm] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)

  const save = async () => {
    setMsg('')
    if (!oldPw || !newPw || !confirm) {
      setMsg('Fill in all three fields.')
      return
    }
    if (newPw !== confirm) {
      setMsg('New passwords do not match.')
      return
    }
    if (newPw.length < 8) {
      setMsg('New password must be at least 8 characters.')
      return
    }
    setBusy(true)
    try {
      await api('/api/auth/v2/change-password', {
        method: 'POST',
        body: JSON.stringify({ old_password: oldPw, new_password: newPw }),
      })
      const me = await api<MeResponse>('/api/auth/v2/me')
      try {
        localStorage.setItem('dga_v2_user', JSON.stringify(me))
      } catch {
        /* ignore */
      }
      onDone(me)
    } catch (e) {
      setMsg(e instanceof Error ? e.message : 'Could not change password')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={styles.boot}>
      <form
        className={styles.bootCard}
        style={{ textAlign: 'left' }}
        onSubmit={(e) => {
          e.preventDefault()
          void save()
        }}
      >
        <div className={styles.mark}>DGA</div>
        <h1 style={{ textAlign: 'center' }}>Choose a new password</h1>
        <p style={{ textAlign: 'center' }}>
          This login is still on a temporary password. Set your own before the desk opens.
        </p>
        <label className={styles.fieldLabel}>Current password</label>
        <input
          className={styles.field}
          type="password"
          autoComplete="current-password"
          value={oldPw}
          onChange={(e) => setOldPw(e.target.value)}
        />
        <label className={styles.fieldLabel}>New password</label>
        <input
          className={styles.field}
          type="password"
          autoComplete="new-password"
          value={newPw}
          onChange={(e) => setNewPw(e.target.value)}
        />
        <label className={styles.fieldLabel}>Confirm</label>
        <input
          className={styles.field}
          type="password"
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
        />
        <button className={styles.go} type="submit" disabled={busy}>
          {busy ? 'Saving…' : 'Save and continue'}
        </button>
        {msg && <p>{msg}</p>}
      </form>
    </div>
  )
}

function AuthBoot({
  children,
}: {
  children: (user: GpUser, build?: string) => ReactNode
}) {
  const cached = getCachedUser()
  const cachedOk =
    !!cached && (cached.role === 'gp' || cached.role === 'admin')
  // A deploy reload can be holding a stale "change your password" flag.
  // Confirm it with /me before blocking the desk.
  const cachedBlocks = !!cached?.must_change_password && !cached?.demo_mode
  const [user, setUser] = useState<GpUser | null>(cachedOk ? cached : null)
  const [build, setBuild] = useState<string>()
  const [state, setState] = useState<'loading' | 'ok' | 'fail'>(
    cachedOk && !cachedBlocks ? 'ok' : 'loading',
  )

  useEffect(() => {
    const token = getToken()
    if (!token) {
      window.location.replace('/')
      return
    }
    let alive = true
    ;(async () => {
      try {
        const [me, b] = await Promise.all([
          api<MeResponse>('/api/auth/v2/me'),
          api<BuildInfo>('/api/build').catch(() => ({ build: undefined })),
        ])
        if (!alive) return
        if (me.role && me.role !== 'gp' && me.role !== 'admin') {
          window.location.replace(me.role === 'lp' ? '/lp' : '/')
          return
        }
        setUser(me)
        try {
          localStorage.setItem('dga_v2_user', JSON.stringify(me))
        } catch {
          /* ignore */
        }
        setBuild(b.build)
        setState('ok')
      } catch {
        if (!alive) return
        clearSession()
        setState('fail')
        window.location.replace('/')
      }
    })()
    return () => {
      alive = false
    }
  }, [])

  if (state === 'loading') {
    return (
      <div className={styles.boot}>
        <div className={styles.bootCard}>
          <div className={styles.mark}>DGA</div>
          <h1>Opening GP Terminal</h1>
          <p>Verifying session and loading market shell…</p>
          <div className={styles.bar} />
        </div>
      </div>
    )
  }

  if (state !== 'ok' || !user) return null
  if (user.must_change_password && !user.demo_mode) {
    return (
      <MustChangeGate
        onDone={(me) => {
          setUser(me)
        }}
      />
    )
  }
  return <>{children(user, build)}</>
}

export default function App() {
  return (
    <AuthBoot>
      {(user, build) => (
        <BrowserRouter basename="/gp">
          <Routes>
            {/* Standalone report / research windows (no chrome) */}
            <Route
              path="report"
              element={
                <LazyPage label="Report">
                  <ReportPage />
                </LazyPage>
              }
            />
            <Route
              path="local-report"
              element={
                <LazyPage label="Report">
                  <ReportPage />
                </LazyPage>
              }
            />
            <Route
              path="local-portfolio"
              element={
                <LazyPage label="Portfolio">
                  <LocalPortfolioPage />
                </LazyPage>
              }
            />
            <Route
              path="local-compare"
              element={
                <LazyPage label="Compare">
                  <LocalComparePage />
                </LazyPage>
              }
            />
            <Route
              path="research"
              element={
                <LazyPage label="Research">
                  <ResearchAnswerPage />
                </LazyPage>
              }
            />
            <Route
              path="valuation"
              element={
                <LazyPage label="Valuation">
                  <ValuationBridgePage />
                </LazyPage>
              }
            />
            <Route
              path="comps"
              element={
                <LazyPage label="Comps">
                  <CompsPage />
                </LazyPage>
              }
            />
            <Route element={<Shell user={user} build={build} />}>
              <Route index element={<HomeGate />} />
              <Route
                path="desk"
                element={
                  <ErrorBoundary label="Desk">
                    <DeskPage />
                  </ErrorBoundary>
                }
              />
              <Route
                path="munger"
                element={
                  <LazyPage label="Munger">
                    <MungerPage />
                  </LazyPage>
                }
              />
              <Route path="local" element={<LocalMacPage />} />
              <Route
                path="financials"
                element={
                  <LazyPage label="Financials">
                    <FinancialsPage />
                  </LazyPage>
                }
              />
              <Route
                path="ideas"
                element={
                  <LazyPage label="Ideas">
                    <IdeasPage />
                  </LazyPage>
                }
              />
              <Route
                path="options"
                element={
                  <LazyPage label="Options">
                    <OptionsPage />
                  </LazyPage>
                }
              />
              <Route
                path="builder"
                element={
                  <LazyPage label="Watchlists">
                    <BuilderPage />
                  </LazyPage>
                }
              />
              <Route
                path="gurus"
                element={
                  <LazyPage label="Gurus">
                    <GurusPage />
                  </LazyPage>
                }
              />
              <Route
                path="podcasts"
                element={
                  <LazyPage label="Podcasts">
                    <PodcastsPage />
                  </LazyPage>
                }
              />
              <Route
                path="transcripts"
                element={
                  <LazyPage label="Transcripts">
                    <TranscriptsPage />
                  </LazyPage>
                }
              />
              <Route
                path="credit"
                element={
                  <LazyPage label="Credit">
                    <CreditPage />
                  </LazyPage>
                }
              />
              <Route
                path="credit/:issuer"
                element={
                  <LazyPage label="Credit">
                    <CreditPage />
                  </LazyPage>
                }
              />
              <Route
                path="merger-arb"
                element={
                  <LazyPage label="Merger arb">
                    <MergerArbPage />
                  </LazyPage>
                }
              />
              <Route
                path={['merger-arb', 'analysis', ':dealId'].join('/')}
                element={<MergerArbMemoRedirect />}
              />
              <Route
                path="ship"
                element={
                  <LazyPage label="Book map">
                    <ShipPage />
                  </LazyPage>
                }
              />
              <Route
                path="positions"
                element={
                  <LazyPage label="Positions">
                    <PositionsPage />
                  </LazyPage>
                }
              />
              <Route
                path="fund"
                element={
                  <LazyPage label="Accounts">
                    <FundPage />
                  </LazyPage>
                }
              />
              <Route
                path="memos"
                element={
                  <LazyPage label="Memos">
                    <MemosPage />
                  </LazyPage>
                }
              />
              <Route
                path="settings/offices"
                element={
                  <LazyPage label="Family offices">
                    <OfficesPage />
                  </LazyPage>
                }
              />
              <Route
                path="settings"
                element={
                  <LazyPage label="Settings">
                    <SettingsPage />
                  </LazyPage>
                }
              />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Route>
          </Routes>
        </BrowserRouter>
      )}
    </AuthBoot>
  )
}
