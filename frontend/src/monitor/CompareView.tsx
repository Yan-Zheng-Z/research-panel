import { Alert, Skeleton, Table } from 'antd'
import { useQuery } from '@tanstack/react-query'
import type { EChartsOption } from 'echarts'
import { api } from '../api/client'
import type { FundCompareResult } from '../api/types'
import { Chart } from '../charts/Chart'
import { pnlColor } from '../format'

const num = (v: number | null | undefined, unit = '', d = 2) => (v == null ? '—' : `${v.toFixed(d)}${unit}`)

export function compareOption(res: FundCompareResult): EChartsOption {
  const name = (c: string) => res.funds.find((f) => f.code === c)?.name || c
  const codes = Object.keys(res.curves).filter((c) => res.curves[c].length > 0)
  const dates = codes.length ? res.curves[codes[0]].map((p) => p.date) : []
  return {
    tooltip: { trigger: 'axis', valueFormatter: (v) => `${v}%` },
    legend: { data: codes.map(name), top: 0 },
    grid: { left: 48, right: 16, top: 32, bottom: 28 },
    xAxis: { type: 'category', data: dates },
    yAxis: { type: 'value', axisLabel: { formatter: '{value}%' } },
    series: codes.map((c) => ({
      name: name(c),
      type: 'line' as const,
      showSymbol: false,
      data: res.curves[c].map((p) => Number(((p.value - 1) * 100).toFixed(2))),
    })),
  }
}

export function CompareView({ codes }: { codes: string[] }) {
  const q = useQuery({
    queryKey: ['fund-compare', codes],
    queryFn: () => api<FundCompareResult>('/api/funds/compare', { method: 'POST', body: JSON.stringify({ codes }) }),
    enabled: codes.length > 0 && codes.length <= 6,
    retry: false,
    staleTime: 60_000,
  })
  if (codes.length > 6) return <Alert type="warning" message="最多对比 6 只" />
  if (q.isPending) return <Skeleton active paragraph={{ rows: 4 }} />
  if (q.isError) return <Alert type="error" message={`对比失败：${(q.error as Error).message}`} />
  const res = q.data
  const name = (c: string) => res.funds.find((f) => f.code === c)?.name || c
  const hasCurve = Object.values(res.curves).some((c) => c.length > 0)
  return (
    <div data-testid="compare-view">
      <h4 style={{ margin: '0 0 6px' }}>净值曲线（起点归一）</h4>
      {hasCurve ? <Chart option={compareOption(res)} height={260} /> : <div className="g-muted">净值暂缺，无法绘制曲线</div>}
      <h4 style={{ margin: '12px 0 6px' }}>指标对比</h4>
      <Table
        size="small"
        pagination={false}
        rowKey="code"
        dataSource={res.metrics}
        columns={[
          { title: '基金', dataIndex: 'code', render: (c: string) => `${name(c)}（${c}）` },
          {
            title: '最大回撤',
            dataIndex: 'max_dd',
            render: (v, r) => (r.error ? <span className="g-muted">{r.error}</span> : <span style={{ color: pnlColor(v) }}>{num(v, '%')}</span>),
          },
          { title: '修复天数', dataIndex: 'recover_days', render: (v) => (v == null ? '—' : `${v} 天`) },
          { title: '近1年年化', dataIndex: 'ann_1y', render: (v) => <span style={{ color: pnlColor(v) }}>{num(v, '%')}</span> },
          { title: '近3年年化', dataIndex: 'ann_3y', render: (v) => <span style={{ color: pnlColor(v) }}>{num(v, '%')}</span> },
          { title: '夏普', dataIndex: 'sharpe', render: (v) => num(v) },
        ]}
      />
      <h4 style={{ margin: '12px 0 6px' }}>持仓重合度</h4>
      <table data-testid="overlap-matrix" style={{ borderCollapse: 'collapse', fontSize: 13 }}>
        <thead>
          <tr>
            <th style={{ padding: '4px 8px' }} />
            {res.overlap.codes.map((c) => (
              <th key={c} style={{ padding: '4px 8px', fontWeight: 500 }}>
                {name(c)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {res.overlap.codes.map((a, i) => (
            <tr key={a}>
              <th style={{ padding: '4px 8px', fontWeight: 500, textAlign: 'left' }}>{name(a)}</th>
              {res.overlap.matrix[i].map((v, j) => (
                <td key={res.overlap.codes[j]} style={{ padding: '4px 8px', textAlign: 'center' }}>
                  {v == null ? <span className="g-muted">持仓暂缺</span> : `${v.toFixed(1)}%`}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
