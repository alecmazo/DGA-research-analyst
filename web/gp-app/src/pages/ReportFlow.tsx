import { useMemo } from 'react'
import { scrubPrintEngineNames } from '@/lib/format'
import { renderMd } from '@/lib/md'
import styles from './ReportPage.module.css'

/** The note, as written. Charts live in the report's side column, not in the text. */
export function ReportFlow({
  markdown,
  scrub,
}: {
  ticker: string
  markdown: string
  scrub: boolean
}) {
  const html = useMemo(() => {
    const rendered = renderMd(markdown)
    return scrub ? scrubPrintEngineNames(rendered) : rendered
  }, [markdown, scrub])
  return <article className={styles.md} dangerouslySetInnerHTML={{ __html: html }} />
}
