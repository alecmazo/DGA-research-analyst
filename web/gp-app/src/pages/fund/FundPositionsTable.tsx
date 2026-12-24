import { Panel } from '@/components/ui/Panel'
import { Empty } from '@/components/ui/Empty'
import { fmtPct, fmtPx, fmtUsd, fmtUsdSigned, pctClass } from '@/lib/format'
import { positionDayDollars } from './positionDay'
import type { FundPosition } from './types'
import { week52MarkerPct } from './week52'
import styles from './fund.module.css'

function Week52Range({
  low,
  high,
  last,
}: {
  low?: number | null
  high?: number | null
  last?: number | null
}) {
  if (low == null || high == null || !(high > low)) {
    return <span className={styles.week52Empty}>—</span>
  }
  const mark = week52MarkerPct(low, high, last)
  const label = `52-week range ${fmtPx(low)} to ${fmtPx(high)}`
  return (
    <div className={styles.week52} title={label} aria-label={label}>
      <div className={styles.week52Track} aria-hidden>
        {mark != null && (
          <span className={styles.week52Mark} style={{ left: `${mark}%` }} />
        )}
      </div>
      <div className={styles.week52Ends}>
        <span>{fmtPx(low)}</span>
        <span>{fmtPx(high)}</span>
      </div>
    </div>
  )
}

export function FundPositionsTable({ rows }: { rows: FundPosition[] }) {
  const totalMv = rows.reduce((s, p) => s + (p.market_value || 0), 0)
  if (!rows.length) {
    return (
      <Panel title="Open Positions" collapsible>
        <Empty title="No positions yet" sub="Holdings load from SnapTrade after a broker sync." />
      </Panel>
    )
  }
  return (
    <Panel title="Open Positions" badge={`${rows.length} · ${fmtUsd(totalMv)}`} flush collapsible>
      <div className={styles.tableWrap}>
        <table className={styles.table}>
          <thead>
            <tr>
              <th>Symbol</th>
              <th className="tabular">Qty</th>
              <th className="tabular">Avg Cost</th>
              <th className="tabular">Last</th>
              <th className="tabular" title="Change from the prior close, in percent and dollars">
                Today
              </th>
              <th className="tabular">Mkt Value</th>
              <th className="tabular">Unreal.</th>
              <th className="tabular" title="Percent change from average cost">
                Since cost
              </th>
              <th className="tabular">Weight</th>
              <th className="tabular" title="Price change from the first close of the year">
                YTD
              </th>
              <th>52-week range</th>
            </tr>
          </thead>
          <tbody>
            {[...rows]
              .sort((a, b) => (b.market_value || 0) - (a.market_value || 0))
              .map((p, i) => {
                const curPct =
                  p.market_weight_pct != null
                    ? p.market_weight_pct
                    : p.market_value && totalMv > 0
                      ? (p.market_value / totalMv) * 100
                      : p.weight_pct
                const isCash =
                  p.asset_class === 'cash' || (p.symbol || '').toUpperCase() === 'CASH'
                const sinceCost =
                  !isCash && p.avg_cost != null && p.avg_cost > 0 && p.last_price != null
                    ? ((p.last_price - p.avg_cost) / p.avg_cost) * 100
                    : null
                const dayPct = isCash ? null : p.day_change_pct
                const dayDollars = isCash
                  ? null
                  : positionDayDollars(p.market_value, p.day_change_pct)
                return (
                  <tr key={`${p.symbol}-${i}`}>
                    <td>
                      <span className={styles.tk} title={p.name || ''}>
                        {p.symbol || '—'}
                      </span>
                      {isCash && <span className={styles.pill}>CASH</span>}
                    </td>
                    <td className="tabular">{(p.total_qty || 0).toFixed(2)}</td>
                    <td className="tabular">
                      {p.avg_cost != null ? fmtUsd(p.avg_cost, 2) : '—'}
                    </td>
                    <td className="tabular">{fmtPx(p.last_price)}</td>
                    <td className={`tabular ${pctClass(dayPct ?? dayDollars)}`}>
                      {dayPct == null && dayDollars == null ? (
                        '—'
                      ) : (
                        <>
                          <div>{dayPct != null ? fmtPct(dayPct) : '—'}</div>
                          {dayDollars != null && (
                            <div className={styles.dayDollars}>
                              {fmtUsdSigned(dayDollars, Math.abs(dayDollars) < 100 ? 2 : 0)}
                            </div>
                          )}
                        </>
                      )}
                    </td>
                    <td className="tabular">{fmtUsd(p.market_value)}</td>
                    <td className={`tabular ${pctClass(p.unrealized_gain)}`}>
                      {p.unrealized_gain != null ? fmtUsd(p.unrealized_gain) : '—'}
                    </td>
                    <td className={`tabular ${pctClass(sinceCost)}`}>
                      {sinceCost != null ? fmtPct(sinceCost, 1) : '—'}
                    </td>
                    <td className="tabular">
                      {curPct != null ? fmtPct(curPct, 1).replace('+', '') : '—'}
                    </td>
                    <td className={`tabular ${pctClass(!isCash ? p.ytd_pct : null)}`}>
                      {!isCash && p.ytd_pct != null ? fmtPct(p.ytd_pct, 1) : '—'}
                    </td>
                    <td>
                      {isCash ? (
                        <span className={styles.week52Empty}>—</span>
                      ) : (
                        <Week52Range
                          low={p.week52_low}
                          high={p.week52_high}
                          last={p.last_price}
                        />
                      )}
                    </td>
                  </tr>
                )
              })}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}
