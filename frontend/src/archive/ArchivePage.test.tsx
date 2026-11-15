import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { ArchivePage } from './ArchivePage'
import { ArchiveArea } from '../briefing/ArchiveArea'
import userEvent from '@testing-library/user-event'
import { api } from '../api/client'
import { SelectionProvider, useSelection } from '../state/selection'
import type { Instrument } from '../api/types'
import { useEffect, useState } from 'react'
import { act } from 'react'

const loading = { status: 'loading', data: null, fetched_at: null, source: null, error: null, last_success_at: null, stale: false }
const ok = (data: unknown) => ({ ...loading, status: 'ok', data, fetched_at: '2026-10-30T15:31:00' })

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string, init?: { method?: string }) => {
    if (path === '/api/dd/subjects' && init?.method === 'POST') return { id: 42 }
    if (path === '/api/library/archive') return [{ id: 9, kind: 'dd', ref: '1', title: '某基金 尽调报告', archived_at: '2026-11-10T09:30:00' }, { id: 10, kind: 'close', ref: '2026-11-10', title: '复盘 11-10', archived_at: '2026-11-10T16:30:00' }, { id: 11, kind: 'industry', ref: 'industry:白酒:5', title: '白酒 行业研究', archived_at: '2026-11-11T09:00:00' }]
    if (path === '/api/library/archive/9') return { id: 9, kind: 'dd', ref: '1', title: '某基金 尽调报告', archived_at: '2026-11-10T09:30:00', payload: { text: '尽调结论正文', citations: [{ id: 1, title: '基金概况', time: '2026-11-01', url: null }, { id: 2, title: '年报.pdf', time: null, url: null, item_id: 4, page: 3 }], subject_id: 1, report_id: 3 } }
    if (path === '/api/market/status') return { trading_day: true, session: 'closed', now: '', next_open: null, calendar: null }
    if (path === '/api/settings') return { 'refresh.intraday_seconds': 30 }
    if (path === '/api/quotes') return []
    if (path.endsWith('/blocks/profile')) return ok([{ industry: '白酒' }])
    if (path.includes('/blocks/')) return loading
    if (/^\/api\/quotes\/\d+$/.test(path))
      return ok({ price: 1500, change: 12, pct: 0.8, total_mv: 18800, bids: [], asks: [], time: '20261030150000' })
    if (path.endsWith('/intraday')) return ok({ trade_date: '2026-10-30', rows: [] })
    return []
  }),
}))

function Pick({ inst }: { inst: Instrument }) {
  const { select } = useSelection()
  useEffect(() => select(inst), [inst, select])
  return <ArchivePage />
}

function renderPage(inst: Instrument) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <SelectionProvider>
        <Pick inst={inst} />
      </SelectionProvider>
    </QueryClientProvider>,
  )
}

it('股票档案显示股票的标签页', async () => {
  renderPage({ id: 1, kind: 'stock', code: '600519', name: '贵州茅台', exchange: 'SH' })
  expect(await screen.findByRole('tab', { name: '研报' })).toBeInTheDocument()
  expect(screen.queryByRole('tab', { name: '基金经理' })).toBeNull()
  expect(await screen.findAllByText('行业：白酒')).not.toHaveLength(0)
  expect(await screen.findByText('1500.00')).toBeInTheDocument()
  expect(await screen.findByText('总市值：18800.00 亿')).toBeInTheDocument() // quote total_mv is 亿元
})

it('切换标的后只剩一个头部，显示新标的', async () => {
  const a: Instrument = { id: 1, kind: 'stock', code: '600519', name: '贵州茅台', exchange: 'SH' }
  const b: Instrument = { id: 3, kind: 'stock', code: '000001', name: '平安银行', exchange: 'SZ' }
  let pick: (i: Instrument) => void = () => {}
  function Switch() {
    const [inst, setInst] = useState(a)
    useEffect(() => {
      pick = setInst
    }, [])
    return <Pick inst={inst} />
  }
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <SelectionProvider>
        <Switch />
      </SelectionProvider>
    </QueryClientProvider>,
  )
  expect(await screen.findByRole('heading', { name: '贵州茅台' })).toBeInTheDocument()
  await act(async () => pick(b))
  expect(await screen.findByRole('heading', { name: '平安银行' })).toBeInTheDocument()
  await act(async () => pick(a))
  expect(await screen.findByRole('heading', { name: '贵州茅台' })).toBeInTheDocument()
  expect(screen.getAllByRole('heading', { name: /贵州茅台|平安银行/ })).toHaveLength(1)
  expect(screen.queryByRole('heading', { name: '平安银行' })).toBeNull()
})

it('基金档案显示基金的标签页', async () => {
  renderPage({ id: 2, kind: 'fund', code: '110011', name: '易方达中小盘', exchange: null })
  expect(await screen.findByRole('tab', { name: '持仓穿透' })).toBeInTheDocument()
  expect(screen.queryByRole('tab', { name: '研报' })).toBeNull()
  expect(screen.getByRole('tab', { name: '基金经理' })).toBeInTheDocument()
})

it('archive header shows 尽调 button for funds only', async () => {
  const onOpenDd = vi.fn()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  function FundPick({ inst }: { inst: Instrument }) {
    const { select } = useSelection()
    useEffect(() => select(inst), [inst, select])
    return <ArchivePage onOpenDd={onOpenDd} />
  }
  const view = render(
    <QueryClientProvider client={qc}>
      <SelectionProvider>
        <FundPick inst={{ id: 2, kind: 'fund', code: '110011', name: '易方达中小盘', exchange: null }} />
      </SelectionProvider>
    </QueryClientProvider>,
  )
  await userEvent.click(await screen.findByRole('button', { name: /尽\s*调/ }))
  await vi.waitFor(() => expect(onOpenDd).toHaveBeenCalledWith(42))
  const post = vi.mocked(api).mock.calls.find((c) => c[0] === '/api/dd/subjects')!
  expect(JSON.parse((post[1] as { body: string }).body)).toEqual({ kind: 'public', instrument_id: 2 })
  view.unmount()
  renderPage({ id: 1, kind: 'stock', code: '600519', name: '贵州茅台', exchange: 'SH' })
  expect(await screen.findByRole('heading', { name: '贵州茅台' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /尽\s*调/ })).toBeNull()
})

it('archive area shows dd items read-only', async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <ArchiveArea onRestored={() => {}} />
    </QueryClientProvider>,
  )
  expect(await screen.findByText('某基金 尽调报告')).toBeInTheDocument()
  expect(screen.getByText('复盘 11-10')).toBeInTheDocument()
  // 只有复盘一行有“恢复”
  expect(screen.getAllByRole('button', { name: /恢\s*复/ })).toHaveLength(1)
  await userEvent.click(screen.getAllByRole('button', { name: /查\s*看/ })[0])
  expect(await screen.findByText('尽调结论正文')).toBeInTheDocument()
  expect(screen.getByText('出处')).toBeInTheDocument()
  expect(screen.getByText('[1] 基金概况 2026-11-01')).toBeInTheDocument()
  expect(screen.getByText('[2] 年报.pdf 第 3 页')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /恢\s*复/ })).toBeNull()
})

it('archive header opens industry research', async () => {
  const onOpen = vi.fn()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const inst: Instrument = { id: 1, kind: 'stock', code: '600519', name: '贵州茅台', exchange: 'SH' }
  function StockPick() {
    const { select } = useSelection()
    useEffect(() => select(inst), [select])
    return <ArchivePage onOpenIndustryResearch={onOpen} />
  }
  render(
    <QueryClientProvider client={qc}>
      <SelectionProvider>
        <StockPick />
      </SelectionProvider>
    </QueryClientProvider>,
  )
  await userEvent.click(await screen.findByRole('button', { name: /行业研究/ }))
  expect(onOpen).toHaveBeenCalledWith(inst)
})

it('archive area lists industry items', async () => {
  const onOpen = vi.fn()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <ArchiveArea onRestored={() => {}} onOpenIndustryResearch={onOpen} />
    </QueryClientProvider>,
  )
  expect(await screen.findByText('白酒 行业研究')).toBeInTheDocument()
  // 行业研究条目只读：没有“恢复”，只有复盘一行有
  expect(screen.getAllByRole('button', { name: /恢\s*复/ })).toHaveLength(1)
  await userEvent.click(screen.getByRole('button', { name: /打\s*开/ }))
  expect(onOpen).toHaveBeenCalledWith('industry', '白酒')
})
