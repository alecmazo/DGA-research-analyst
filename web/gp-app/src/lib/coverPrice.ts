/**
 * A saved note keeps the price from the day it was written. The report
 * header shows that print as Report Price. The live quote stays on the
 * company line and is not written back onto the note.
 */

const COVER_PRICE =
  /((?:\*\*)?Current Price:(?:\*\*)?\s*)\$([0-9]{1,5}(?:,[0-9]{3})*(?:\.[0-9]+)?)(\s*\(as of ([^)]*)\))?/i

export function filedCoverPrice(md: string | null | undefined): { price: number; asOf: string } | null {
  if (!md) return null
  const match = COVER_PRICE.exec(md)
  if (!match || match.index > 8000) return null
  const price = Number(match[2].replace(/,/g, ''))
  if (!Number.isFinite(price) || price <= 0) return null
  const asOf = (match[4] || '').trim()
  return { price, asOf }
}

export function reportDay(raw: string | null | undefined): string {
  const text = (raw || '').trim()
  const iso = text.slice(0, 10)
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso)) return text
  const [year, month, day] = iso.split('-').map(Number)
  const names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
  return `${names[month - 1]} ${day}, ${year}`
}

type Capital = {
  market_cap?: number | null
  enterprise_value?: number | null
  ev_ebitda?: number | null
}

/** Market cap and enterprise value at the report price. Net debt stays put. */
export function capitalAtReportPrice<T extends Capital>(
  km: T,
  livePrice: number | null | undefined,
  reportPrice: number | null | undefined,
): T {
  const live = Number(livePrice)
  const filed = Number(reportPrice)
  if (!Number.isFinite(live) || !Number.isFinite(filed) || live <= 0 || filed <= 0) return km
  if (Math.abs(filed - live) / live < 0.0005) return km
  const mcap = km.market_cap == null ? null : Number(km.market_cap) * (filed / live)
  let ev = km.enterprise_value == null ? null : Number(km.enterprise_value)
  if (mcap != null && km.market_cap != null && ev != null) {
    ev = ev - Number(km.market_cap) + mcap
  }
  let multiple = km.ev_ebitda == null ? null : Number(km.ev_ebitda)
  if (ev != null && multiple != null && km.enterprise_value != null && multiple > 0) {
    const ebitda = Number(km.enterprise_value) / multiple
    if (ebitda > 0) multiple = ev / ebitda
  }
  return {
    ...km,
    market_cap: mcap,
    enterprise_value: ev,
    ev_ebitda: multiple,
  }
}

function money(n: number): string {
  const shown = n.toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
  return `$${shown}`
}

export function stampCoverPrice(md: string, price: number, asOf?: string | null): string {
  if (!md || !Number.isFinite(price) || price <= 0) return md
  const match = COVER_PRICE.exec(md)
  if (!match || match.index > 8000) return md
  const old = Number(match[2].replace(/,/g, ''))
  if (!Number.isFinite(old) || Math.abs(old - price) < 0.005) return md
  const day = (asOf || '').slice(0, 10) || new Date().toISOString().slice(0, 10)
  const shown = money(price)
  let next =
    md.slice(0, match.index) +
    `${match[1]}${shown} (as of ${day})` +
    md.slice(match.index + match[0].length)
  const oldRet = /Implied Return:\s*([+-]?\d+(?:\.\d+)?\s*%)/i.exec(next.slice(0, 5000))
  const pt = /12-Month Price Target:\*\*\s*\$([0-9]{1,5}(?:,[0-9]{3})*(?:\.[0-9]+)?)/i.exec(
    next.slice(0, 5000),
  )
  let up: number | null = null
  if (pt) {
    const target = Number(pt[1].replace(/,/g, ''))
    if (Number.isFinite(target) && target > 0) up = ((target - price) / price) * 100
  }
  if (up != null && Number.isFinite(up)) {
    const labeled = `${up >= 0 ? '+' : ''}${up.toFixed(1)}%`
    next = next.replace(
      /Implied Return:\s*([+-]?\d+(?:\.\d+)?\s*%)/i,
      `Implied Return: ${labeled}`,
    )
  }
  let head = next.slice(0, 4500)
  const tail = next.slice(4500)
  const oldMoney = money(old)
  if (oldMoney !== shown) head = head.split(oldMoney).join(shown)
  if (oldRet && up != null && Number.isFinite(up)) {
    const bare = oldRet[1].replace(/\s+/g, '').replace(/^\+/, '')
    const plain = `${up.toFixed(1)}%`
    if (bare && bare !== plain) head = head.split(bare).join(plain)
  }
  return head + tail
}

export function impliedUpside(
  target: number | null | undefined,
  price: number | null | undefined,
): number | null {
  if (target == null || price == null) return null
  const t = Number(target)
  const p = Number(price)
  if (!Number.isFinite(t) || !Number.isFinite(p) || p <= 0) return null
  return ((t - p) / p) * 100
}
