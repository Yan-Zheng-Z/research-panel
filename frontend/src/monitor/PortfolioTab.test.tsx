import { render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import type { EChartsOption } from 'echarts'
import { PortfolioTab, curveOption } from './PortfolioTab'
import type { ExposureData, PortfolioData } from '../api/types'

const state = vi.hoisted(() => ({
  portfolio: null as unknown,
  exposure: null as unknown,
  options: [] as unknown[],
}))

vi.mock('../charts/Chart', () => ({
  Chart: ({ option }: { option: unknown }) => {
    state.options.push(option)
    return <div data-testid="chart" />
  },
}))

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string) => {
    if (path === '/api/monitor/portfolio') return state.portfolio
    if (path === '/api/monitor/exposure') return state.exposure
    if (path === '/api/monitor/alerts') return block({ items: [], unread: 0 })
    if (path.startsWith('/api/reports')) return { days: [] }
    return {}
  }),
}))

function block<T>(data: T, extra: Record<string, unknown> = {}) {
  return {
    status: 'ok',
    data,
    fetched_at: '2026-11-10T15:30:00',
    source: '本地缓存',
    error: null,
    last_success_at: '2026-11-10T15:30:00',
    stale: false,
    ...extra,
  }
}

function portfolio(over: Partial<PortfolioData['series']> = {}, summary: Partial<PortfolioData['summary']> = {}): PortfolioData {
  return {
    summary: {
      total_value: 123456.78,
      today_pnl: 1200,
      today_pct: 0.0098,
      total_pnl: -3400,
      total_pct: -0.0268,
      max_drawdown: 0.0812,
      as_of: '2026-11-10',
      ...summary,
    },
    series: {
      points: [
        { date: '2026-11-09', value: 100, cost: 100, pnl: 0, index: 1 },
        { date: '2026-11-10', value: 105, cost: 100, pnl: 5, index: 1.05 },
      ],
      benchmark: [
        { date: '2026-11-09', value: 1 },
        { date: '2026-11-10', value: 1.02 },
      ],
      missing: [],
      start: '2026-11-09',
      ...over,
    },
    allocation: {
      by_kind: [{ name: '股票', value: 100, pct: 1 }],
      by_account: [{ name: '主账户', value: 100, pct: 1 }],
    },
  }
}

function setup(p: PortfolioData, e?: ExposureData, pBlock: Record<string, unknown> = {}) {
  state.portfolio = block(p, pBlock)
  state.exposure = block(e ?? { rows: [], unknown_value: 0, no_data: [], as_of: null })
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <PortfolioTab />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  state.options = []
})

it('显示四个指标且红涨绿跌', async () => {
  setup(portfolio())
  await screen.findByText('12.35 万')
  const cards = screen.getAllByTestId('metric-card')
  expect(cards).toHaveLength(4)
  const today = cards[1]
  expect(within(today).getByText('+1200.00')).toHaveStyle({ color: '#cf1322' })
  expect(within(today).getByText('+0.98%')).toBeInTheDocument()
  const total = cards[2]
  expect(within(total).getByText('-3400.00')).toHaveStyle({ color: '#389e0d' })
  expect(within(cards[3]).getByText('8.12%')).toBeInTheDocument()
  expect(screen.getAllByText(/更新于 11-10 15:30/).length).toBeGreaterThan(0)
})

it('曲线含组合与沪深300两条线', async () => {
  setup(portfolio())
  await screen.findAllByTestId('metric-card')
  const option = state.options.find((o) => Array.isArray((o as EChartsOption).series) && ((o as EChartsOption).series as { name?: string }[])[0]?.name === '组合') as EChartsOption
  expect(option).toBeTruthy()
  const series = option.series as { name: string; data: number[] }[]
  expect(series.map((s) => s.name)).toEqual(['组合', '沪深300'])
  // 画的是收益率指数（index 1.05 -> 5%），不是市值
  expect(series[0].data).toEqual([0, 5])
  expect(series[1].data).toEqual([0, 2])
})

it('缺价格时显示提示', async () => {
  setup(portfolio({ missing: ['某基金', '某股票'] }))
  expect(await screen.findByTestId('missing-hint')).toHaveTextContent('2 个标的缺少价格，按成本计')
})

it('数据过期时显示提示', async () => {
  setup(portfolio(), undefined, { stale: true })
  expect(await screen.findByTestId('stale-hint')).toBeInTheDocument()
})

it('行业暴露列出持仓暂缺的基金', async () => {
  setup(portfolio(), {
    rows: [{ industry: '电子', value: 50, pct: 0.5 }],
    unknown_value: 0,
    no_data: ['某某混合A'],
    as_of: '2026-09-30',
  })
  expect(await screen.findByTestId('no-data-hint')).toHaveTextContent('持仓暂缺：某某混合A')
  expect(screen.getByText(/披露日 2026-09-30/)).toBeInTheDocument()
})

it('基准按日期对齐：缺的日期留空，多出的日期丢弃', () => {
  const option = curveOption({
    points: [
      { date: '2026-11-09', value: 100, cost: 100, pnl: 0, index: 1 },
      { date: '2026-11-10', value: 105, cost: 100, pnl: 5, index: 1.05 },
      { date: '2026-11-11', value: 106, cost: 100, pnl: 6, index: 1.06 },
    ],
    benchmark: [
      { date: '2026-11-06', value: 0.9 },
      { date: '2026-11-10', value: 1.02 },
    ],
    missing: [],
    start: '2026-11-09',
  })
  expect((option.xAxis as { data: string[] }).data).toEqual(['2026-11-09', '2026-11-10', '2026-11-11'])
  const series = option.series as { name: string; data: (number | null)[] }[]
  expect(series[1].data).toEqual([null, 2, null])
})
