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

const state = vi.hoisted(() => ({ files: [] as unknown[], downloadError: null as string | null, indexError: false, libraryDuplicate: false }))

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
          { date: '2026-10-28', open: 10, high: 11, low: 9, close: 10.5, volume: 100, amount: 1e8, turnover: 0.0121, dif: 0.12, dea: 0.1, macd: 0.04 },
          { date: '2026-10-29', open: 10.5, high: 12, low: 10, close: 11, volume: 120, amount: 2e8, turnover: 0.015, dif: 0.2, dea: 0.25, macd: -0.1 },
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
      if (path === '/api/library/research') {
        if (state.libraryDuplicate) return { item_id: 3, duplicate: true }
        return { item_id: 3, duplicate: false }
      }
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
  localStorage.clear()
  vi.mocked(api).mockClear()
  vi.mocked(echarts.init).mockClear()
})

const macdOption = () => setOptions().find((o) => o.series?.some((s: any) => s.name === 'MACD(12,26,9)'))

it('周期按钮包含 5/15/30/60 分与日周月，点击请求对应 period', async () => {
  renderIt(<OverviewTab instrument={stock} />)
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline?period=day'))).toBe(true))
  for (const label of ['5 分', '15 分', '30 分', '60 分', '日', '周', '月']) {
    expect(screen.getByText(label)).toBeInTheDocument()
  }
  fireEvent.click(screen.getByText('5 分'))
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline?period=5m'))).toBe(true))
  fireEvent.click(screen.getByText('60 分'))
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline?period=60m'))).toBe(true))
  fireEvent.click(screen.getByText('周'))
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline?period=week'))).toBe(true))
})

it('MACD 副图使用 dif/dea/macd，柱子红涨绿跌', async () => {
  renderIt(<OverviewTab instrument={stock} />)
  await waitFor(() => expect(macdOption()).toBeTruthy())
  const opt = macdOption()!
  const bar = opt.series.find((s: any) => s.name === 'MACD(12,26,9)')
  expect(bar.data.map((d: any) => d.value)).toEqual([0.04, -0.1])
  expect(bar.data[0].itemStyle.color).toBe('#cf1322')
  expect(bar.data[1].itemStyle.color).toBe('#389e0d')
  const dif = opt.series.find((s: any) => s.name === 'DIF')
  const dea = opt.series.find((s: any) => s.name === 'DEA')
  expect(dif.data).toEqual([0.12, 0.2])
  expect(dea.data).toEqual([0.1, 0.25])
  expect(opt.legend.data).toContain('MACD(12,26,9)')
})

it('MACD 副图与 K 线共用横轴并联动缩放', async () => {
  renderIt(<OverviewTab instrument={stock} />)
  await waitFor(() => expect(macdOption()).toBeTruthy())
  const opt = macdOption()!
  expect(opt.xAxis).toHaveLength(3)
  for (const axis of opt.xAxis) expect(axis.data).toEqual(['2026-10-28', '2026-10-29'])
  expect(opt.grid).toHaveLength(3)
  const zooms = opt.dataZoom
  expect(zooms.some((z: any) => z.type === 'inside')).toBe(true)
  expect(zooms.some((z: any) => z.type === 'slider')).toBe(true)
  for (const z of zooms) expect(z.xAxisIndex).toEqual(expect.arrayContaining([0, 1, 2]))
})

it('分钟周期禁用沪深 300 叠加并提示', async () => {
  renderIt(<OverviewTab instrument={stock} />)
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline?period=day'))).toBe(true))
  // 先打开叠加，确认切到分钟再切回时状态还在
  fireEvent.click(screen.getByRole('switch', { name: /叠加沪深 300/ }))
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/index'))).toBe(true))
  fireEvent.click(screen.getByText('5 分'))
  const sw = screen.getByRole('switch', { name: /叠加沪深 300/ })
  expect(sw).toBeDisabled()
  expect(sw).toHaveAttribute('aria-checked', 'true')
  expect(await screen.findByText('仅日 / 周 / 月可叠加')).toBeInTheDocument()
  fireEvent.click(screen.getByText('日'))
  await waitFor(() => {
    const back = screen.getByRole('switch', { name: /叠加沪深 300/ })
    expect(back).toBeEnabled()
    expect(back).toHaveAttribute('aria-checked', 'true')
  })
})

it('记住上次选择的周期', async () => {
  localStorage.setItem('rp.klinePeriod', 'week')
  renderIt(<OverviewTab instrument={stock} />)
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline?period=week'))).toBe(true))
  expect(screen.getByRole('radio', { name: '周' })).toBeChecked()
})

it('本地记住的周期无效时回退到日', async () => {
  localStorage.setItem('rp.klinePeriod', '1m')
  renderIt(<OverviewTab instrument={stock} />)
  await waitFor(() => expect(calls().some((p) => p.includes('/blocks/kline?period=day'))).toBe(true))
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

it('研报行存入资料库', async () => {
  renderIt(<ResearchTab instrument={stock} />)
  fireEvent.click(await screen.findByRole('button', { name: '存入资料库' }))
  expect(await screen.findByText('已存入')).toBeInTheDocument()
  const call = vi.mocked(api).mock.calls.find((c) => c[0] === '/api/library/research')!
  expect(JSON.parse((call[1] as { body: string }).body)).toEqual({
    pdf_url: 'http://x/a.pdf', title: '深度报告', date: '2026-10-20', instrument_id: 1,
  })
})

it('研报已在资料库中时提示重复', async () => {
  state.libraryDuplicate = true
  renderIt(<ResearchTab instrument={stock} />)
  fireEvent.click(await screen.findByRole('button', { name: '存入资料库' }))
  expect(await screen.findByText('已在资料库中')).toBeInTheDocument()
})
