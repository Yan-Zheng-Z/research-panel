import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import * as echarts from 'echarts'
import { beforeEach, expect, it, vi } from 'vitest'
import { OverviewTab } from './OverviewTab'
import { ManagerTab } from './ManagerTab'
import { HoldingsTab } from './HoldingsTab'
import { AnnouncementsTab } from './AnnouncementsTab'
import { ArchiveHeader } from '../ArchiveHeader'
import { api } from '../../api/client'
import type { Instrument } from '../../api/types'

const loading = { status: 'loading', data: null, fetched_at: null, source: null, error: null, last_success_at: null, stale: false }
const ok = (data: unknown) => ({ ...loading, status: 'ok', data, fetched_at: '2026-10-30T15:31:00' })

const beijingToday = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(new Date())
const state = vi.hoisted(() => ({ manyHoldings: false, asOf: '' as string, searchItems: [] as unknown[] }))

vi.mock('../../api/client', () => {
  class ApiError extends Error {}
  return {
    ApiError,
    api: vi.fn(async (path: string) => {
      if (path === '/api/market/status') return { trading_day: true, session: 'closed', now: '', next_open: null, calendar: null }
      if (path === '/api/settings') return {}
      if (path === '/api/quotes')
        return [{ instrument_id: 7, kind: 'fund', code: '110011', price: 1.2345, pct: 0.52, change: null, time: state.asOf, fetched_at: state.asOf, price_kind: 'estimate' }]
      if (path.startsWith('/api/quotes')) return ok({ rows: [], trade_date: null, bids: [], asks: [] })
      if (path.startsWith('/api/instruments/search')) return { items: state.searchItems, source_status: 'ok', message: '' }
      if (path === '/api/watchlist') return { ok: true }
      if (path.includes('/blocks/nav'))
        return ok([
          { date: '2025-10-30', unit: 1, acc: 1, daily_pct: 0.1 },
          { date: '2026-10-29', unit: 1.5, acc: 2, daily_pct: 0.2 },
          { date: '2026-10-30', unit: 1.6, acc: 2.5, daily_pct: -0.3 },
        ])
      if (path.includes('/blocks/index')) return ok([{ date: '2025-10-30', close: 4000 }, { date: '2026-10-30', close: 4400 }])
      if (path.includes('/blocks/kline'))
        return ok([
          { date: '2026-10-28', open: 1.2, high: 1.25, low: 1.18, close: 1.24, volume: 100, amount: 1e7, turnover: null, dif: 0.012, dea: 0.01, macd: 0.004 },
          { date: '2026-10-29', open: 1.24, high: 1.28, low: 1.22, close: 1.26, volume: 120, amount: 2e7, turnover: null, dif: 0.02, dea: 0.025, macd: -0.01 },
        ])
      if (path.includes('/blocks/metrics'))
        return ok({ returns: { '1m': 0.0123, '3m': -0.0456, '1y': 0.2, '3y': null, since_inception: 1.5 }, max_drawdown: -0.25, volatility: 0.18, sharpe: 0.87, based_on: 'acc' })
      if (path.includes('/blocks/ranking')) return ok([{ kind: '同类', period: '近1年', return_pct: 12.3, max_drawdown_pct: 8.1, rank: '123/4567' }])
      if (path.includes('/blocks/overview'))
        return ok([{ full_name: '某某基金', fund_type: '混合型', issue_date: '', inception: '2010-01-01 / 1.5亿份', net_assets: '101.09亿元（截止至：2026年09月30日）', shares: '', company: '某基金公司', custodian: '', managers: '', dividends: '', mgmt_fee: '1.20%（每年）', custody_fee: '0.20%（每年）', sales_fee: '0.00%', max_subscribe_fee: '1.50%', benchmark: '沪深300*80%', tracking: '' }])
      if (path.includes('/blocks/premium')) return ok({ date: '2026-10-30', close: 1.234, nav: 1.231, premium_pct: 0.2439 })
      if (path.includes('/blocks/managers'))
        return ok([{ name: '张三', company: '某基金公司', tenure: '5年又10天', aum: '100亿元', best_return: '50%', funds: [{ fund_code: '110011', fund_name: '易方达A' }, { fund_code: '999999', fund_name: '无名基金' }] }])
      if (path.includes('/blocks/holdings') && state.manyHoldings)
        return ok(Array.from({ length: 15 }, (_, i) => ({ stock_code: String(600000 + i), stock_name: `股票${i}`, weight_pct: i + 1, shares: 1, market_value: 1, quarter: '2025年4季度股票投资明细' })))
      if (path.includes('/blocks/holdings'))
        return ok([{ stock_code: '600519', stock_name: '贵州茅台', weight_pct: 9.5, shares: 100, market_value: 123456, quarter: '2026年3季度股票投资明细' }])
      if (path.includes('/blocks/industry')) return ok([{ industry: '制造业', weight_pct: 60, market_value: 1000, as_of: '2026-06-30' }])
      if (path.includes('/blocks/announcements')) return ok([{ title: '某某基金2026年三季度报告', date: '2026-10-25', report_id: 'AN2026', category: '定期报告' }])
      return []
    }),
  }
})

const fund: Instrument = { id: 7, kind: 'fund', code: '110011', name: '易方达', exchange: null }
const etf: Instrument = { id: 8, kind: 'etf', code: '510300', name: '300ETF', exchange: 'SH' }

function renderIt(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}
const calls = () => vi.mocked(api).mock.calls.map((c) => String(c[0]))
const setOptions = () => vi.mocked(echarts.init).mock.results.flatMap((r) => (r.value as { setOption: { mock: { calls: unknown[][] } } }).setOption.mock.calls.map((c) => c[0] as Record<string, any>))

beforeEach(() => {
  state.asOf = beijingToday + ' 10:30:00'
  state.searchItems = []
  state.manyHoldings = false
  localStorage.clear()
  vi.mocked(api).mockClear()
  vi.mocked(echarts.init).mockClear()
})

it('收益卡片显示 metrics.returns 的五个区间，缺失显示 —', async () => {
  renderIt(<OverviewTab instrument={fund} />)
  expect(await screen.findByText('+1.23%')).toBeInTheDocument()
  expect(screen.getByText('-4.56%')).toBeInTheDocument()
  expect(screen.getByText('+20.00%')).toBeInTheDocument()
  expect(screen.getByText('+150.00%')).toBeInTheDocument()
  for (const l of ['近 1 月', '近 3 月', '近 1 年', '近 3 年', '成立来']) expect(screen.getAllByText(l).length).toBeGreaterThan(0)
  const card = screen.getAllByText('近 3 年').find((e) => e.classList.contains('g-muted'))!.parentElement!
  expect(card).toHaveTextContent('—')
})

it('风险指标带口径说明', async () => {
  renderIt(<OverviewTab instrument={fund} />)
  expect(await screen.findByText('-25.00%')).toBeInTheDocument()
  expect(screen.getByText('18.00%')).toBeInTheDocument()
  expect(screen.getByText('0.87')).toBeInTheDocument()
  fireEvent.mouseEnter(screen.getByText('夏普比率'))
  expect(await screen.findByText(/基于累计净值；无风险利率 1\.5%；年化按 250 个交易日/)).toBeInTheDocument()
})

it('净值走势起点为 100，叠加沪深 300 同样重置为 100', async () => {
  renderIt(<OverviewTab instrument={fund} />)
  await waitFor(() => expect(setOptions().some((o) => o.series?.[0]?.data?.[0] === 100)).toBe(true))
  fireEvent.click(screen.getByRole('switch', { name: /叠加沪深 300/ }))
  await waitFor(() => expect(setOptions().some((o) => o.series?.length === 2 && o.series[1].data?.[0] === 100)).toBe(true))
})

it('ETF 显示折溢价，场外基金不显示', async () => {
  const { unmount } = renderIt(<OverviewTab instrument={etf} />)
  expect(await screen.findByText('+0.24%')).toBeInTheDocument()
  expect(screen.getByText(/按收盘价与当日净值计算/)).toBeInTheDocument()
  expect(calls().some((p) => p.includes('/blocks/premium'))).toBe(true)
  unmount()
  vi.mocked(api).mockClear()
  renderIt(<OverviewTab instrument={fund} />)
  await screen.findByText('+1.23%')
  expect(screen.queryByText(/折溢价/)).toBeNull()
  expect(calls().some((p) => p.includes('/blocks/premium'))).toBe(false)
})

it('ETF 概览页保留净值图并新增可切周期的 MACD K 线', async () => {
  renderIt(<OverviewTab instrument={etf} />)
  expect(await screen.findByText(/净值走势/)).toBeInTheDocument()
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline?period=day'))).toBe(true))
  for (const label of ['5 分', '15 分', '30 分', '60 分', '日', '周', '月']) {
    expect(screen.getByText(label)).toBeInTheDocument()
  }
  await waitFor(() => expect(setOptions().some((o) => o.series?.some((s: any) => s.name === 'MACD(12,26,9)'))).toBe(true))
  const opt = setOptions().find((o) => o.series?.some((s: any) => s.name === 'MACD(12,26,9)'))!
  const bar = opt.series.find((s: any) => s.name === 'MACD(12,26,9)')
  expect(bar.data.map((d: any) => d.value)).toEqual([0.004, -0.01])
  expect(bar.data[0].itemStyle.color).toBe('#cf1322')
  expect(bar.data[1].itemStyle.color).toBe('#389e0d')
  fireEvent.click(screen.getByText('5 分'))
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline?period=5m'))).toBe(true))
  expect(screen.getByRole('switch', { name: 'K 线叠加沪深 300' })).toBeDisabled()
})

it('概览显示费率与基金公司，原样展示', async () => {
  renderIt(<OverviewTab instrument={fund} />)
  expect(await screen.findByText('1.20%（每年）')).toBeInTheDocument()
  expect(screen.getByText('沪深300*80%')).toBeInTheDocument()
})

it('同类排名表显示 rank', async () => {
  renderIt(<OverviewTab instrument={fund} />)
  expect(await screen.findByText('123/4567')).toBeInTheDocument()
  expect(screen.getByText('-8.10%')).toBeInTheDocument() // drawdown shown negative, like the metrics card
})

it('场外基金头部显示估算净值和估算标签', async () => {
  renderIt(<ArchiveHeader instrument={fund} />)
  expect(await screen.findByText('1.2345')).toBeInTheDocument()
  expect(screen.getByText('估算')).toBeInTheDocument()
  expect(screen.getByText('+0.52%')).toBeInTheDocument()
})

it('估算不是当日时头部改显最新净值', async () => {
  state.asOf = '2026-10-20 15:00:00'
  renderIt(<ArchiveHeader instrument={fund} />)
  expect(await screen.findByText('1.6000')).toBeInTheDocument()
  expect(screen.getByText('净值 10-30')).toBeInTheDocument()
  expect(screen.getByText('-0.30%')).toBeInTheDocument()
  expect(screen.queryByText('估算')).toBeNull()
})

it('持仓穿透显示报告期', async () => {
  renderIt(<HoldingsTab instrument={fund} />)
  expect(await screen.findByText('贵州茅台')).toBeInTheDocument()
  expect(screen.getByText(/报告期：2026年3季度股票投资明细/)).toBeInTheDocument()
  expect(screen.getByText(/按季度披露，季报仅前十大/)).toBeInTheDocument()
  await waitFor(() => expect(setOptions().some((o) => JSON.stringify(o).includes('制造业'))).toBe(true))
})

it('公告链接拼接正确', async () => {
  renderIt(<AnnouncementsTab instrument={fund} />)
  const link = await screen.findByRole('link', { name: '某某基金2026年三季度报告' })
  expect(link).toHaveAttribute('href', 'https://fund.eastmoney.com/gonggao/110011,AN2026.html')
  expect(screen.getByText('定期报告')).toBeInTheDocument()
})

it('基金经理卡片：能搜到同代码基金才可加入关注', async () => {
  state.searchItems = [
    { kind: 'stock', code: '110011', name: '同码股票', exchange: 'SH' },
    { kind: 'fund', code: '110011', name: '易方达A', exchange: null },
  ]
  renderIt(<ManagerTab instrument={fund} />)
  expect(await screen.findByText('张三')).toBeInTheDocument()
  expect(screen.getByText(/仅显示现任信息/)).toBeInTheDocument()
  const buttons = await screen.findAllByRole('button', { name: '加入关注' })
  expect(buttons).toHaveLength(2)
  await waitFor(() => expect(buttons[0]).toBeEnabled())
  expect(buttons[1]).toBeDisabled()
  fireEvent.click(buttons[0])
  await waitFor(() => {
    const post = vi.mocked(api).mock.calls.find((c) => c[0] === '/api/watchlist')
    expect(post).toBeTruthy()
    expect(JSON.parse((post![1] as { body: string }).body)).toEqual({ kind: 'fund', code: '110011', name: '易方达A' })
  })
})

it('持仓超过十只时按占比降序只显示前十并注明总数', async () => {
  state.manyHoldings = true
  renderIt(<HoldingsTab instrument={fund} />)
  expect(await screen.findByText('股票14')).toBeInTheDocument()
  expect(screen.getByText(/共 15 只，仅显示前十大/)).toBeInTheDocument()
  expect(screen.queryByText('股票4')).toBeNull()
  expect(document.querySelectorAll('.ant-table-tbody tr.ant-table-row')).toHaveLength(10)
})
