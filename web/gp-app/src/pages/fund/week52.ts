/** Place the last price on a 52-week range. Returns 0–100, or null when the mark cannot be drawn. */
export function week52MarkerPct(
  low: number | null | undefined,
  high: number | null | undefined,
  last: number | null | undefined,
): number | null {
  if (low == null || high == null || last == null) return null
  const lo = Number(low)
  const hi = Number(high)
  const px = Number(last)
  if (!Number.isFinite(lo) || !Number.isFinite(hi) || !Number.isFinite(px)) return null
  if (!(hi > lo) || !(px > 0)) return null
  const pos = (px - lo) / (hi - lo)
  return Math.max(0, Math.min(1, pos)) * 100
}
