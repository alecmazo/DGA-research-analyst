export function fmtPx(v: number | null | undefined, digits = 2): string {
  if (v == null || Number.isNaN(Number(v))) return '—'
  const n = Number(v)
  return `$${n.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`
}

export function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v == null || Number.isNaN(Number(v))) return '—'
  const n = Number(v)
  const sign = n > 0 ? '+' : ''
  return `${sign}${n.toFixed(digits)}%`
}

/** Market cap / EV: $1.48T / $12.3B / $540.1M */
export function fmtCap(v: number | null | undefined): string {
  if (v == null || Number.isNaN(Number(v))) return '—'
  const n = Number(v)
  const abs = Math.abs(n)
  if (abs >= 1e12) return `$${(n / 1e12).toFixed(2)}T`
  if (abs >= 1e9) return `$${(n / 1e9).toFixed(2)}B`
  if (abs >= 1e6) return `$${(n / 1e6).toFixed(1)}M`
  if (abs >= 1e3) return `$${(n / 1e3).toFixed(1)}K`
  return `$${n.toFixed(0)}`
}

export function fmtUsd(v: number | null | undefined, digits = 0): string {
  if (v == null || Number.isNaN(Number(v))) return '—'
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  }).format(Number(v))
}

/** Signed currency: +$1,234 / −$56 */
export function fmtUsdSigned(v: number | null | undefined, digits = 0): string {
  if (v == null || Number.isNaN(Number(v))) return '—'
  const n = Number(v)
  const body = new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  }).format(Math.abs(n))
  if (n > 0) return `+${body}`
  if (n < 0) return `−${body}`
  return body
}

export function fmtQty(v: number | null | undefined, digits = 3): string {
  if (v == null || Number.isNaN(Number(v))) return '—'
  return Number(v).toLocaleString(undefined, { maximumFractionDigits: digits })
}

export function pctClass(v: number | null | undefined): string {
  if (v == null || Number.isNaN(Number(v))) return ''
  if (Number(v) > 0) return 'pos'
  if (Number(v) < 0) return 'neg'
  return ''
}

export function relativeTime(iso: string | null | undefined): string {
  if (!iso) return ''
  try {
    const t = new Date(iso.endsWith('Z') ? iso : iso + 'Z').getTime()
    const mins = Math.round((Date.now() - t) / 60000)
    if (mins < 1) return 'just now'
    if (mins < 60) return `${mins}m ago`
    const h = Math.round(mins / 60)
    if (h < 48) return `${h}h ago`
    return `${Math.round(h / 24)}d ago`
  } catch {
    return ''
  }
}

/** Client-facing names on printed/PDF research reports. Desk UI stays Grok/Claude. */
export function printEngineName(providerOrModel?: string | null): string {
  const m = (providerOrModel || '').toLowerCase()
  if (!m) return ''
  if (
    m.includes('claude') ||
    m.includes('opus') ||
    m.includes('sonnet') ||
    m.includes('anthropic')
  ) {
    return 'DGA-C'
  }
  if (m.includes('grok') || m === 'xai') return 'DGA-G'
  if (m.includes('kimi')) return 'Kimi'
  if (m.includes('deepseek')) return 'DeepSeek'
  if (m.includes('astra') || m.includes('gpt-6.3')) return 'GPT-Astra'
  if (m === 'local' || m.includes('gpt-oss')) return 'local'
  return providerOrModel || ''
}

export function scrubPrintEngineNames(text: string): string {
  if (!text) return text
  return text
    .replace(/\bLaudia\b/g, 'DGA-C')
    .replace(/\bLAUDIA\b/g, 'DGA-C')
    .replace(/\blaudia\b/g, 'DGA-C')
    .replace(/\bClaude\b/g, 'DGA-C')
    .replace(/\bCLAUDE\b/g, 'DGA-C')
    .replace(/\bclaude\b/g, 'DGA-C')
    .replace(/\bRock\b/g, 'DGA-G')
    .replace(/\bROCK\b/g, 'DGA-G')
    .replace(/\bGrok\b/g, 'DGA-G')
    .replace(/\bGROK\b/g, 'DGA-G')
    .replace(/\bgrok\b/g, 'DGA-G')
}
