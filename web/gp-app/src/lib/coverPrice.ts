/**
 * The saved note keeps the price from the day it was written. While the
 * current version is on screen, the cover last and the implied return follow
 * the live quote. An older version is left as it was filed.
 */

const COVER_PRICE =
  /((?:\*\*)?Current Price:(?:\*\*)?\s*)\$([0-9]{1,5}(?:,[0-9]{3})*(?:\.[0-9]+)?)(\s*\(as of [^)]*\))?/i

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
