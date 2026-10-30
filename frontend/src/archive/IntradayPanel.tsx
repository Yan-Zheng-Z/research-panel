import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { EChartsOption } from 'echarts'
import { api } from '../api/client'
import type { Block, Intraday, Quote } from '../api/types'
import { Chart } from '../charts/Chart'
import { DataBlock } from './DataBlock'
import { useLiveInterval, useMarket, useQuote } from './useMarket'

const UP = '#cf1322'
const DOWN = '#389e0d'

function option(data: Intraday, prevClose: number | null): EChartsOption {
  const times = data.rows.map((r) => r.time)
  return {
    animation: false,
    grid: [
      { left: 48, right: 12, top: 12, height: '58%' },
      { left: 48, right: 12, top: '76%', height: '16%' },
    ],
    tooltip: { trigger: 'axis' },
    xAxis: [
      { type: 'category', data: times, gridIndex: 0, axisLabel: { show: false } },
      { type: 'category', data: times, gridIndex: 1 },
    ],
    yAxis: [
      { type: 'value', scale: true, gridIndex: 0, splitLine: { lineStyle: { opacity: 0.2 } } },
      { type: 'value', gridIndex: 1, splitNumber: 2, axisLabel: { show: false }, splitLine: { show: false } },
    ],
    series: [
      {
        type: 'line',
        name: '价格',
        showSymbol: false,
        data: data.rows.map((r) => r.price),
        lineStyle: { width: 1.5 },
        xAxisIndex: 0,
        yAxisIndex: 0,
        markLine:
          prevClose != null
            ? { silent: true, symbol: 'none', label: { show: false }, lineStyle: { type: 'dashed' }, data: [{ yAxis: prevClose }] }
            : undefined,
      },
      {
        type: 'bar',
        name: '成交量',
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: data.rows.map((r, i) => ({
          value: r.volume ?? 0,
          itemStyle: { color: r.price >= (i > 0 ? data.rows[i - 1].price : (prevClose ?? r.price)) ? UP : DOWN },
        })),
      },
    ],
  }
}

function Depth({ title, levels, desc }: { title: string; levels: [number, number][]; desc?: boolean }) {
  return (
    <>
      {levels.map(([p, v], i) => (
        <tr key={title + i}>
          <td className="g-muted">{title}{desc ? levels.length - i : i + 1}</td>
          <td>{p.toFixed(3)}</td>
          <td style={{ textAlign: 'right' }}>{v}</td>
        </tr>
      ))}
    </>
  )
}

export function IntradayPanel({ instrumentId }: { instrumentId: number }) {
  const interval = useLiveInterval()
  const market = useMarket()
  const intraday = useQuery({
    queryKey: ['intraday', instrumentId],
    queryFn: () => api<Block<Intraday>>(`/api/quotes/${instrumentId}/intraday`),
    refetchInterval: (q) => (q.state.data?.status === 'loading' ? 2000 : interval),
  })
  const quote = useQuote(instrumentId)
  const q: Quote | null = quote.data?.data ?? null
  const session = market.data?.session
  const label = session === 'lunch' ? '午间休市' : session === 'pre' ? '未开盘' : session === 'post' || session === 'closed' ? '已收盘' : null
  const block = intraday.data
  const opt = useMemo(() => (block?.data ? option(block.data, q?.prev_close ?? null) : null), [block?.data, q?.prev_close])

  return (
    <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', marginBottom: 8 }}>
      <div style={{ flex: '1 1 420px', minWidth: 0 }}>
        <DataBlock title={label ? `分时（${label}）` : '分时'} block={block} onRetry={() => void intraday.refetch()}>
          {(d) => (d.rows.length === 0 ? <div className="g-muted">暂无分时数据</div> : opt && <Chart option={opt} height={260} />)}
        </DataBlock>
      </div>
      <div style={{ flex: '0 0 180px' }}>
        <strong>五档</strong>
        {q && (q.asks?.length || q.bids?.length) ? (
          <table style={{ width: '100%', fontSize: 12, marginTop: 8 }}>
            <tbody>
              <Depth title="卖" levels={[...(q.asks ?? [])].reverse()} desc />
              <Depth title="买" levels={q.bids ?? []} />
            </tbody>
          </table>
        ) : (
          <div className="g-muted" style={{ marginTop: 8 }}>暂无五档数据</div>
        )}
      </div>
    </div>
  )
}
