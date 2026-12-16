import { Button } from '@/components/ui/Button'
import styles from './fund.module.css'

export type BookOption = {
  id: string
  label: string
  group: 'Managed' | 'LP Funds'
}

type DownloadKind = 'excel' | 'pdf' | 'word'

export type ReportPeriod = 'Q1' | 'Q2' | 'H1' | 'Q3' | 'Q4' | 'FY'

type Props = {
  backLabel: string
  onBack: () => void
  title: string
  currentId: string
  books?: BookOption[]
  onSelectBook?: (id: string) => void
  downloadBusy?: boolean
  onDownload?: (kind: DownloadKind) => void
  /** Formats offered. Word only when the API actually exists. */
  formats?: DownloadKind[]
  onReportPeriod?: (period: ReportPeriod) => void
  reportBusy?: boolean
}

export function AccountChrome({
  backLabel,
  onBack,
  title,
  currentId,
  books = [],
  onSelectBook,
  downloadBusy,
  onDownload,
  formats = ['excel', 'pdf'],
  onReportPeriod,
  reportBusy,
}: Props) {
  const managed = books.filter((b) => b.group === 'Managed')
  const funds = books.filter((b) => b.group === 'LP Funds')
  const showSwitch = books.length > 1 && typeof onSelectBook === 'function'

  return (
    <div className={styles.toolbar}>
      <Button variant="secondary" size="sm" onClick={onBack}>
        {backLabel}
      </Button>
      {showSwitch && (
        <select
          className={styles.pull}
          value={currentId}
          aria-label="Switch account"
          title="Open another account"
          onChange={(e) => onSelectBook(e.target.value)}
        >
          {managed.length ? (
            <optgroup label="Managed accounts">
              {managed.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.label}
                </option>
              ))}
            </optgroup>
          ) : null}
          {funds.length ? (
            <optgroup label="LP funds">
              {funds.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.label}
                </option>
              ))}
            </optgroup>
          ) : null}
        </select>
      )}
      <h2 className={styles.detailTitle}>{title}</h2>
      {(onReportPeriod || (onDownload && formats.length)) ? (
        <div className={styles.toolbarRight}>
          {onReportPeriod ? (
            <select
              className={styles.pull}
              value=""
              disabled={reportBusy}
              aria-label="Financial Reports"
              onChange={(e) => {
                const v = e.target.value as ReportPeriod
                e.currentTarget.value = ''
                if (v) onReportPeriod(v)
              }}
            >
              <option value="" disabled>
                {reportBusy ? 'Financial Reports…' : 'Financial Reports'}
              </option>
              <option value="Q1">Q1</option>
              <option value="Q2">Q2</option>
              <option value="H1">Semi-annual</option>
              <option value="Q3">Q3</option>
              <option value="Q4">Q4</option>
              <option value="FY">Full Year</option>
            </select>
          ) : null}
          {onDownload && formats.length ? (
            <select
              className={styles.pull}
              value=""
              disabled={downloadBusy}
              aria-label="Download"
              onChange={(e) => {
                const v = e.target.value as DownloadKind
                e.currentTarget.value = ''
                if (v) onDownload(v)
              }}
            >
              <option value="" disabled>
                {downloadBusy ? 'Download…' : 'Download'}
              </option>
              {formats.includes('excel') && <option value="excel">Excel</option>}
              {formats.includes('pdf') && <option value="pdf">PDF</option>}
              {formats.includes('word') && <option value="word">Word</option>}
            </select>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
