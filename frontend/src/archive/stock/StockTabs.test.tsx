import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import * as echarts from 'echarts'
import { beforeEach, expect, it, vi } from 'vitest'
import { OverviewTab } from './OverviewTab'
import { ResearchTab } from './ResearchTab'
import { api } from '../../api/client'
import type { Instrument } from '../../api/types'

const loading = { status: 'loading', data: null, fetched_at: null, source: null, error: null, last_success_at: null, stale: false }
const ok = (data: unknown) => ({ ...loading, status: 'ok', data, fetched_at: '2026-10-30T15:31:00' })

const state = vi.hoisted(() => ({ files: [] as unknown[], downloadError: null as string | null, indexError: false }))

vi.mock('../../api/client', () => {
  class ApiError extends Error {}
  return {
    ApiError,
    api: vi.fn(async (path: string, opts?: { method?: string }) => {
      if (path === '/api/market/status') return { trading_day: true, session: 'closed', now: '', next_open: null, calendar: null }
      if (path === '/api/settings') return {}
      if (path.startsWith('/api/quotes')) return ok({ rows: [], trade_date: null, bids: [], asks: [] })
      if (path.includes('/blocks/kline'))
        return ok([
          { date: '2026-10-28', open: 10, high: 11, low: 9, close: 10.5, volume: 100, amount: 1e8, turnover: 0.0121 },
          { date: '2026-10-29', open: 10.5, high: 12, low: 10, close: 11, volume: 120, amount: 2e8, turnover: 0.015 },
        ])
      if (path.includes('/blocks/index') && state.indexError)
        return { ...loading, status: 'error', error: '指数源超时' }
      if (path.includes('/blocks/index')) return ok([{ date: '2026-10-28', close: 4000 }, { date: '2026-10-29', close: 4040 }])
      if (path.includes('/blocks/valuation'))
        return ok([{ date: '2026-10-29', close: 11, pct: 50, total_mv: 1.2e12, float_mv: 1e12, pe_ttm: 20.5, pe_static: 21, pb: 7.1 }])
      if (path.includes('/blocks/fin_summary'))
        return ok({
          annual: [2020, 2021, 2022, 2023, 2024].map((y) => ({ year: y, revenue: 1e10 * (y - 2019), net_profit: 5e9 })),
          latest: { period: '2026-06-30', roe: 15, gross_margin: 90, debt_ratio: 20 },
        })
      if (path.includes('/blocks/profile')) return ok([{ company: 'X', industry: '白酒', market: '主板', listed_date: '2001-08-27', main_business: '酿酒', indices: '' }])
      if (path.includes('/blocks/research'))
        return ok([{ title: '深度报告', rating: '买入', org: '某券商', date: '2026-10-20', pdf_url: 'http://x/a.pdf', industry: '白酒' }])
      if (path.endsWith('/research/download')) {
        if (opts?.method === 'POST' && state.downloadError) throw new ApiError(state.downloadError)
        state.files = [{ id: 1, title: '深度报告', source_url: 'http://x/a.pdf' }]
        return { id: 1 }
      }
      if (path.endsWith('/files')) return { items: state.files }
      return []
    }),
  }
})

const stock: Instrument = { id: 1, kind: 'stock', code: '600519', name: '茅台', exchange: 'SH' }

function renderIt(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}
const calls = () => vi.mocked(api).mock.calls.map((c) => String(c[0]))
const setOptions = () => vi.mocked(echarts.init).mock.results.flatMap((r) => (r.value as { setOption: { mock: { calls: unknown[][] } } }).setOption.mock.calls.map((c) => c[0] as Record<string, any>))

beforeEach(() => {
  state.files = []
  state.downloadError = null
  state.indexError = false
  vi.mocked(api).mockClear()
  vi.mocked(echarts.init).mockClear()
})

it('K 线可以切换周期并请求对应 period', async () => {
  renderIt(<OverviewTab instrument={stock} />)
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline?period=day'))).toBe(true))
  fireEvent.click(screen.getByText('周'))
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline?period=week'))).toBe(true))
})

it('叠加沪深 300 时请求 index 块', async () => {
  renderIt(<OverviewTab instrument={stock} />)
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline'))).toBe(true))
  expect(calls().some((p) => p.includes('/blocks/index'))).toBe(false)
  fireEvent.click(screen.getByRole('switch', { name: /叠加沪深 300/ }))
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/index'))).toBe(true))
  await waitFor(() => expect(setOptions().some((o) => o.series?.some((s: any) => s.type === 'line' && s.data?.[0] === 100))).toBe(true))
})

it('5 年财务图使用 fin_summary 数据', async () => {
  renderIt(<OverviewTab instrument={stock} />)
  await waitFor(() =>
    expect(setOptions().some((o) => JSON.stringify(o.xAxis?.data) === JSON.stringify(['2020', '2021', '2022', '2023', '2024']))).toBe(true),
  )
  expect((await screen.findAllByText(/报告期 2026-06-30/)).length).toBe(3)
})

it('研报保存成功后显示已保存', async () => {
  renderIt(<ResearchTab instrument={stock} />)
  fireEvent.click(await screen.findByRole('button', { name: '保存到资料' }))
  expect(await screen.findByText('已保存')).toBeInTheDocument()
})

it('研报保存失败显示接口 message', async () => {
  state.downloadError = '联网取数已关闭'
  renderIt(<ResearchTab instrument={stock} />)
  fireEvent.click(await screen.findByRole('button', { name: '保存到资料' }))
  expect(await screen.findByText('联网取数已关闭')).toBeInTheDocument()
})

it('研报不显示盈利预测，已有同源文档显示已保存', async () => {
  state.files = [{ id: 9, title: 'other', source_url: 'http://x/a.pdf' }]
  renderIt(<ResearchTab instrument={stock} />)
  expect(await screen.findByText('深度报告')).toBeInTheDocument()
  expect(await screen.findByText('已保存')).toBeInTheDocument()
  expect(screen.queryByText(/盈利预测/)).toBeNull()
})

it('非盘中换手率按小数换算为百分比', async () => {
  renderIt(<OverviewTab instrument={stock} />)
  expect(await screen.findByText('1.50%')).toBeInTheDocument()
})

it('沪深 300 获取失败时显示错误而不是一直等待', async () => {
  state.indexError = true
  renderIt(<OverviewTab instrument={stock} />)
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline'))).toBe(true))
  fireEvent.click(screen.getByRole('switch', { name: /叠加沪深 300/ }))
  expect(await screen.findByText(/沪深 300 获取失败/)).toBeInTheDocument()
  expect(screen.getByText(/指数源超时/)).toBeInTheDocument()
  expect(screen.queryByText('正在获取沪深 300…')).toBeNull()
})
