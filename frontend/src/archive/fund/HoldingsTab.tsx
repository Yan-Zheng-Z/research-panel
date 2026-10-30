import { useMemo } from 'react'
import { Table } from 'antd'
import type { EChartsOption } from 'echarts'
import { Chart } from '../../charts/Chart'
import { DataBlock } from '../DataBlock'
import { useBlock } from '../useBlock'
import type { Instrument } from '../../api/types'
import { pct } from '../stock/util'

type Holding = { stock_code: string; stock_name: string; weight_pct: number | null; shares: number | null; market_value: number | null; quarter: string }
type Industry = { industry: string; weight_pct: number | null; market_value: number | null; as_of: string }

function industryOption(rows: Industry[]): EChartsOption {
  const sorted = [...rows].sort((a, b) => (a.weight_pct ?? 0) - (b.weight_pct ?? 0))
  return {
    animation: false,
    tooltip: { trigger: 'axis', valueFormatter: (v) => `${v}%` },
    grid: { left: 120, right: 24, top: 8, bottom: 24 },
    xAxis: { type: 'value', axisLabel: { formatter: '{value}%' }, splitLine: { lineStyle: { opacity: 0.2 } } },
    yAxis: { type: 'category', data: sorted.map((r) => r.industry) },
    series: [{ type: 'bar', name: '占净值比例', data: sorted.map((r) => r.weight_pct) }],
  }
}

export function HoldingsTab({ instrument }: { instrument: Instrument }) {
  const holdings = useBlock<Holding[]>(instrument.id, 'holdings')
  const industry = useBlock<Industry[]>(instrument.id, 'industry')
  const indRows = industry.block?.data
  const option = useMemo(() => (indRows?.length ? industryOption(indRows) : null), [indRows])
  const mvFmt = (v: number | null) => (v == null ? '—' : v.toLocaleString('zh-CN', { maximumFractionDigits: 2 }))

  return (
    <div>
      <DataBlock title="前十大持仓" block={holdings.block} onRetry={() => void holdings.refresh()}>
        {(rows) =>
          rows.length === 0 ? (
            <div className="g-muted">暂无</div>
          ) : (
            <div>
              <div className="g-muted" style={{ fontSize: 12, marginBottom: 4 }}>
                报告期：{rows[0].quarter || '—'}　按季度披露，季报仅前十大
              </div>
              {rows.length > 10 && (
                <div className="g-muted" style={{ fontSize: 12, marginBottom: 4 }}>
                  共 {rows.length} 只，仅显示前十大（半年报/年报披露全部持仓）
                </div>
              )}
              <Table<Holding>
                size="small"
                pagination={false}
                rowKey="stock_code"
                dataSource={[...rows].sort((a, b) => (b.weight_pct ?? 0) - (a.weight_pct ?? 0)).slice(0, 10)}
                columns={[
                  { title: '代码', dataIndex: 'stock_code' },
                  { title: '名称', dataIndex: 'stock_name' },
                  { title: '占净值比例', dataIndex: 'weight_pct', align: 'right', render: (v: number | null) => pct(v) },
                  { title: '持仓市值（万元）', dataIndex: 'market_value', align: 'right', render: mvFmt },
                ]}
              />
            </div>
          )
        }
      </DataBlock>

      <DataBlock title="行业分布" block={industry.block} onRetry={() => void industry.refresh()}>
        {(rows) =>
          rows.length === 0 ? (
            <div className="g-muted">暂无</div>
          ) : (
            <div>
              <div className="g-muted" style={{ fontSize: 12, marginBottom: 4 }}>截止日期：{rows[0].as_of || '—'}</div>
              {option && <Chart option={option} height={Math.max(200, rows.length * 28 + 40)} />}
            </div>
          )
        }
      </DataBlock>
    </div>
  )
}
