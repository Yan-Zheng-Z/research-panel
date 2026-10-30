import { useMemo } from 'react'
import { Table } from 'antd'
import { DataBlock } from '../DataBlock'
import { useBlock } from '../useBlock'
import type { Instrument } from '../../api/types'
import { yuan } from './util'

type Row = { category: string; indicator: string; period: string; value: number | string | null }

/** 指标值 → 文本：先按名称判断比率类（顺序有意义），最后才按金额量级显示 */
export function fmtIndicator(indicator: string, v: number | string | null | undefined): string {
  if (v == null || v === '') return '—'
  const n = Number(v)
  if (!Number.isFinite(n)) return String(v)
  if (/(流动|速动|现金)比率$|权益乘数/.test(indicator)) return n.toFixed(2)
  if (/周转率$/.test(indicator)) return `${n.toFixed(2)} 次`
  if (/周转天数$/.test(indicator)) return `${n.toFixed(1)} 天`
  if (/率|产权比率|^所得税\/利润总额$|%/.test(indicator)) return `${n.toFixed(2)}%`
  return Math.abs(n) >= 1e4 ? yuan(n) : n.toFixed(2)
}

export function groupFinancials(rows: Row[]) {
  const cats = new Map<string, Map<string, Map<string, Row['value']>>>()
  const allPeriods = new Set<string>()
  for (const r of rows) {
    allPeriods.add(r.period)
    if (!cats.has(r.category)) cats.set(r.category, new Map())
    const ind = cats.get(r.category)!
    if (!ind.has(r.indicator)) ind.set(r.indicator, new Map())
    ind.get(r.indicator)!.set(r.period, r.value)
  }
  const periods = [...allPeriods].sort().slice(-8).reverse()
  return { periods, cats }
}

export function FinanceTab({ instrument }: { instrument: Instrument }) {
  const { block, refresh } = useBlock<Row[]>(instrument.id, 'financials')
  const rows = block?.data
  const grouped = useMemo(() => (rows ? groupFinancials(rows) : null), [rows])

  return (
    <DataBlock title="财务数据" block={block} onRetry={() => void refresh()}>
      {() =>
        !grouped || grouped.cats.size === 0 ? (
          <div className="g-muted">暂无</div>
        ) : (
          <>
            {[...grouped.cats.entries()].map(([cat, inds]) => (
              <div key={cat} style={{ marginBottom: 16 }}>
                <strong>{cat}</strong>
                <Table
                  size="small"
                  pagination={false}
                  rowKey="indicator"
                  scroll={{ x: 'max-content' }}
                  dataSource={[...inds.entries()].map(([indicator, byPeriod]) => ({ indicator, byPeriod }))}
                  columns={[
                    { title: '指标', dataIndex: 'indicator', fixed: 'left' as const },
                    ...grouped.periods.map((p) => ({
                      title: p,
                      key: p,
                      align: 'right' as const,
                      render: (_: unknown, r: { indicator: string; byPeriod: Map<string, Row['value']> }) =>
                        fmtIndicator(r.indicator, r.byPeriod.get(p)),
                    })),
                  ]}
                />
              </div>
            ))}
          </>
        )
      }
    </DataBlock>
  )
}
