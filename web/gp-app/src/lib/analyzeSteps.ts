/** One motion for each Analyze step. The graphic swaps when the step id changes. */

export type AnalyzeStepId =
  | 'filings'
  | 'financials'
  | 'market'
  | 'write'
  | 'word'
  | 'deck'
  | 'upload'
  | 'done'

export const ANALYZE_STEP_LABEL: Record<AnalyzeStepId, string> = {
  filings: 'SEC filings',
  financials: 'Financials',
  market: 'Market',
  write: 'Writing',
  word: 'Word',
  deck: 'Slides',
  upload: 'Upload',
  done: 'Ready',
}

export const ANALYZE_STAGES: { id: AnalyzeStepId; label: string }[] = [
  { id: 'filings', label: 'SEC filings' },
  { id: 'financials', label: 'Financials' },
  { id: 'market', label: 'Market' },
  { id: 'write', label: 'Writing' },
  { id: 'word', label: 'Word' },
  { id: 'deck', label: 'Slides' },
  { id: 'upload', label: 'Upload' },
  { id: 'done', label: 'Ready' },
]

export function analyzeStageIndex(raw?: string | null): number {
  const id = analyzeStepId(raw)
  if (!id) return -1
  return ANALYZE_STAGES.findIndex((s) => s.id === id)
}

export function analyzeStepId(raw?: string | null): AnalyzeStepId | null {
  const s = String(raw || '').toLowerCase()
  if (!s) return null
  if (s.includes('sec') || s.includes('filing')) return 'filings'
  if (s.includes('financial')) return 'financials'
  if (s.includes('market')) return 'market'
  if (s.includes('render') || s.includes('word') || s.includes('docx')) return 'word'
  if (s.includes('gamma') || s.includes('deck') || s.includes('slide')) return 'deck'
  if (s.includes('upload') || s.includes('dropbox') || s.includes('drive')) return 'upload'
  if (s === 'done' || s.includes('complete') || s.includes('ready')) return 'done'
  if (
    s.includes('grok') ||
    s.includes('claude') ||
    s.includes('llm') ||
    s.includes('deepseek') ||
    s.includes('kimi') ||
    s.includes('astra') ||
    s.includes('writ')
  ) {
    return 'write'
  }
  return null
}
