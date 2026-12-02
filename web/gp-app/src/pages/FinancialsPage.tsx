import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api } from '@/lib/api'
import page from './page.module.css'
import styles from './FinancialsPage.module.css'
import type { CoverageRow, PeriodType } from './financials/types'
import { CompanyDashboard } from './financials/CompanyDashboard'
import { ValueLineSheet } from './financials/ValueLineSheet'
import { FinancialsStore } from './financials/FinancialsStore'
import { HistoryScreen } from './financials/HistoryScreen'
import { ForeignTab } from './financials/ForeignTab'
import { LocalDcf } from '@/components/local/LocalDcf'
import { CompanyBrief } from '@/components/desk/CompanyBrief'

const BRIEF_KEY = 'dga.financials.brief'

function briefStartsOpen(): boolean {
  try {
    return sessionStorage.getItem(BRIEF_KEY) !== '0'
  } catch {
    return true
  }
}

export function FinancialsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const urlTk = (searchParams.get('ticker') || '').trim().toUpperCase()
  const view = searchParams.get('view') === 'foreign' ? 'foreign' : 'desk'
  const [ticker, setTicker] = useState(urlTk)
  const [period, setPeriod] = useState<PeriodType>('annual')
  const [coverage, setCoverage] = useState<CoverageRow[]>([])
  const [reloadKey, setReloadKey] = useState(0)
  const [briefOpen, setBriefOpen] = useState(briefStartsOpen)

  const setBrief = (open: boolean) => {
    setBriefOpen(open)
    try {
      sessionStorage.setItem(BRIEF_KEY, open ? '1' : '0')
    } catch {
      /* the page still toggles for this view */
    }
  }

  const loadCoverage = useCallback(async () => {
    try {
      const d = await api<{ coverage?: CoverageRow[] }>('/api/financials/coverage')
      setCoverage(Array.isArray(d.coverage) ? d.coverage : [])
    } catch {
      /* ignore */
    }
  }, [])

  useEffect(() => {
    void loadCoverage()
  }, [loadCoverage])

  const selectTicker = useCallback((tk: string) => {
    const t = tk.trim().toUpperCase()
    if (!t) return
    setTicker(t)
    setReloadKey((k) => k + 1)
    const cur = (searchParams.get('ticker') || '').trim().toUpperCase()
    if (cur !== t) {
      setSearchParams((prev) => {
        const next = new URLSearchParams(prev)
        next.set('ticker', t)
        return next
      }, { replace: true })
    }
  }, [searchParams, setSearchParams])

  useEffect(() => {
    const t = (searchParams.get('ticker') || '').trim().toUpperCase()
    if (t && t !== ticker) {
      setTicker(t)
      setReloadKey((k) => k + 1)
    }
    // URL is the source when it changes (Builder click, peek Financials).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams])

  useEffect(() => {
    const onOpen = (e: Event) => {
      const d = (e as CustomEvent<{ ticker?: string }>).detail
      const t = (d?.ticker || '').trim().toUpperCase()
      if (t) selectTicker(t)
    }
    window.addEventListener('dga-open-financials', onOpen)
    return () => window.removeEventListener('dga-open-financials', onOpen)
  }, [selectTicker])

  // When dashboard views a name, keep parent ticker in sync without double-fetch
  // (CompanyDashboard already loads; parent only needs id for sheet/history).
  const onViewed = useCallback((tk: string) => {
    const t = tk.trim().toUpperCase()
    if (!t) return
    setTicker(t)
  }, [])

  return (
    <div
      className={`${page.page} ${briefOpen ? `${styles.shell} ${styles.withBrief}` : styles.span}`}
      data-local-brief=""
    >
      <header className={`${page.hero} ${styles.heroTight}`}>
        <div>
          <p className={page.kicker}>Research · SEC store</p>
          <h1 className={page.h1}>Financials</h1>
          <div className={styles.pageTabs} role="tablist" aria-label="Financials view">
            <button
              type="button"
              role="tab"
              aria-selected={view === 'desk'}
              className={view === 'desk' ? styles.segOn : styles.segBtn}
              onClick={() => {
                setSearchParams((prev) => {
                  const next = new URLSearchParams(prev)
                  next.delete('view')
                  return next
                }, { replace: true })
              }}
            >
              Dashboard
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === 'foreign'}
              className={view === 'foreign' ? styles.segOn : styles.segBtn}
              onClick={() => {
                setSearchParams((prev) => {
                  const next = new URLSearchParams(prev)
                  next.set('view', 'foreign')
                  return next
                }, { replace: true })
              }}
            >
              Foreign
            </button>
          </div>
          <p className={page.sub}>
            {view === 'foreign'
              ? '20-F and 40-F filings, plus Yahoo when the SEC feed has no quarter.'
              : 'Company dashboard, DCF calculator, Value Line sheet, and SEC history.'}
            {coverage.length ? (
              <>
                {' '}
                <strong>{coverage.length.toLocaleString()}</strong> tickers on file.
              </>
            ) : null}
          </p>
        </div>
        {!briefOpen && (
          <button type="button" className={styles.briefOpen} onClick={() => setBrief(true)}>
            Local brief
          </button>
        )}
      </header>

      <div className={briefOpen ? styles.briefStage : undefined}>
      <div className={styles.briefMain}>
      {view === 'foreign' ? (
        <ForeignTab ticker={ticker} onSelect={selectTicker} />
      ) : (
        <>
      <CompanyDashboard
        ticker={ticker}
        setTicker={setTicker}
        period={period}
        setPeriod={setPeriod}
        coverage={coverage}
        onViewed={onViewed}
        reloadKey={reloadKey}
      />

      <section className={styles.dcfBlock} aria-label="DCF calculator">
        <h2 className={styles.dcfTitle}>DCF calculator</h2>
        <LocalDcf linkedTicker={ticker} />
      </section>

      <ValueLineSheet
        ticker={ticker}
        period={period}
        setPeriod={setPeriod}
      />

      <FinancialsStore
        coverage={coverage}
        onCoverageChange={() => void loadCoverage()}
        onSelectTicker={selectTicker}
      />

      <HistoryScreen ticker={ticker} onSelectTicker={selectTicker} />
        </>
      )}
      </div>
      {briefOpen && (
        <CompanyBrief
          ticker={ticker}
          name={coverage.find((row) => (row.ticker || '').toUpperCase() === ticker)?.entity_name || ''}
          onClose={() => setBrief(false)}
        />
      )}
      </div>
    </div>
  )
}
