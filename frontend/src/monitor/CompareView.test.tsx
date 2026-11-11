import { render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { CompareView, compareOption } from './CompareView'
import type { FundCompareResult } from '../api/types'

const data: FundCompareResult = {
  funds: [
    { code: '000001', name: '基金一' },
    { code: '000002', name: '基金二' },
  ],
  curves: {
    '000001': [{ date: '2026-11-09', value: 1 }, { date: '2026-11-10', value: 1.05 }],
    '000002': [{ date: '2026-11-09', value: 1 }, { date: '2026-11-10', value: 0.98 }],
  },
  metrics: [
    { code: '000001', error: null, max_dd: -8.1, recover_days: 20, ann_1y: 12, ann_3y: 9, sharpe: 1.1 },
    { code: '000002', error: '净值暂缺', max_dd: null, recover_days: null, ann_1y: null, ann_3y: null, sharpe: null },
  ],
  overlap: { codes: ['000001', '000002'], matrix: [[100, null], [null, 100]] },
}

vi.mock('../charts/Chart', () => ({ Chart: () => <div data-testid="chart" /> }))
vi.mock('../api/client', () => ({ api: vi.fn(async () => data) }))

it('曲线归一为涨幅百分比', () => {
  const opt = compareOption(data) as { series: { data: number[] }[] }
  expect(opt.series[0].data).toEqual([0, 5])
  expect(opt.series[1].data).toEqual([0, -2])
})

it('指标并排、持仓缺失显示暂缺', async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <CompareView codes={['000001', '000002']} />
    </QueryClientProvider>,
  )
  expect(await screen.findByText('-8.10%')).toBeInTheDocument()
  expect(screen.getByText('净值暂缺')).toBeInTheDocument()
  expect(within(screen.getByTestId('overlap-matrix')).getAllByText('持仓暂缺')).toHaveLength(2)
})

it('超过6只直接提示', () => {
  const qc = new QueryClient()
  render(
    <QueryClientProvider client={qc}>
      <CompareView codes={['1', '2', '3', '4', '5', '6', '7']} />
    </QueryClientProvider>,
  )
  expect(screen.getByText('最多对比 6 只')).toBeInTheDocument()
})
