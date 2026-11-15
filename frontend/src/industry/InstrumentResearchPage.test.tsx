import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, test, vi } from 'vitest'
import { InstrumentResearchPage } from './InstrumentResearchPage'
import type { Instrument } from '../api/types'

const mocks = vi.hoisted(() => ({
  calls: [] as { path: string; method: string; body?: Record<string, unknown> }[],
  stock: {} as Record<string, unknown>,
  fund: {} as Record<string, unknown>,
  library: null as { items: number; ready: number } | null,
}))

vi.mock('./ResearchReport', () => ({
  ResearchReport: ({ kind, target }: { kind: string; target: string }) => <div>报告:{kind}:{target}</div>,
}))

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string, init?: { method?: string; body?: string }) => {
    const method = init?.method ?? 'GET'
    mocks.calls.push({ path, method, body: init?.body ? JSON.parse(init.body) : undefined })
    if (path.startsWith('/api/industry-research/stock-industry')) {
      if (method === 'PUT') {
        mocks.stock = { ...mocks.stock, industry: (JSON.parse(init!.body!) as { industry: string }).industry, origin: 'user' }
        return {}
      }
      return mocks.stock
    }
    if (path.startsWith('/api/industry-research/fund-industries')) return mocks.fund
    if (path.startsWith('/api/industry-research/detail')) return { library: mocks.library }
    return {}
  }),
}))

const stock: Instrument = { id: 1, kind: 'stock', code: '600519', name: '贵州茅台', exchange: 'SH' }
const fund: Instrument = { id: 2, kind: 'fund', code: '110011', name: '易方达中小盘', exchange: null }

function view(inst: Instrument) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <InstrumentResearchPage instrument={inst} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  mocks.calls.length = 0
  mocks.library = null
})

test('stock shows matched industry and can change it', async () => {
  mocks.stock = { industry: '白酒', origin: 'report', source_name: '研报', candidates: [], names: ['白酒', '银行'] }
  view(stock)
  expect(await screen.findByText(/所属行业：白酒（来源：研报）/)).toBeInTheDocument()
  expect(screen.getByText('报告:stock:1')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: /改\s*选/ }))
  await userEvent.click(screen.getByRole('combobox'))
  await userEvent.click(await screen.findByTitle('银行'))
  await waitFor(() => expect(mocks.calls.some((c) => c.method === 'PUT')).toBe(true))
  expect(mocks.calls.find((c) => c.method === 'PUT')!.body).toEqual({ instrument_id: 1, industry: '银行' })
  expect(await screen.findByText(/所属行业：银行（来源：手选）/)).toBeInTheDocument()
})

test('stock without industry shows picker only', async () => {
  mocks.stock = { industry: null, origin: null, source_name: null, candidates: [], names: ['白酒', '银行'] }
  view(stock)
  expect(await screen.findByText(/请手动选择所属行业/)).toBeInTheDocument()
  expect(screen.getByRole('combobox')).toBeInTheDocument()
  expect(screen.queryByText(/报告:/)).toBeNull()
})

test('fund shows heavy industries table', async () => {
  mocks.fund = {
    status: 'ok',
    data: {
      as_of: '2026Q3',
      industries: [{ name: '白酒', weight_pct: 12.5, stocks: [{ code: '600519', name: '贵州茅台', weight_pct: 8.1 }, { code: '000858', name: '五粮液', weight_pct: 4.4 }] }],
      unmatched: [{ code: '300750', name: '宁德时代', weight_pct: 3.2 }],
    },
    fetched_at: '2026-11-15T10:00:00',
    source: '基金持仓',
    error: null,
    last_success_at: null,
    stale: false,
  }
  view(fund)
  expect(await screen.findByText('12.50%')).toBeInTheDocument()
  expect(screen.getByText('贵州茅台（8.10%）、五粮液（4.40%）')).toBeInTheDocument()
  expect(screen.getByText(/未识别行业的股票：宁德时代（3.20%）/)).toBeInTheDocument()
  expect(screen.getByText('报告:fund:2')).toBeInTheDocument()
})

test('stock keeps the report when the industry list is unavailable', async () => {
  mocks.stock = { industry: '白酒', origin: 'user', source_name: null, candidates: [], names: [], names_error: '数据源不可用' }
  view(stock)
  expect(await screen.findByText(/所属行业：白酒（来源：手选）/)).toBeInTheDocument()
  expect(screen.getByText('报告:stock:1')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /改\s*选/ })).toBeDisabled()
  expect(screen.getByText('行业列表暂时取不到，稍后可改选')).toBeInTheDocument()
})

test('stock shows library counts and a hint when nothing is usable', async () => {
  mocks.stock = { industry: '白酒', origin: 'report', source_name: '研报', candidates: [], names: ['白酒'] }
  mocks.library = { items: 2, ready: 0 }
  view(stock)
  expect(await screen.findByText(/资料库中该行业资料 2 份，其中可用 0 份/)).toBeInTheDocument()
  expect(screen.getByText(/先到行业页把该行业的研报加入资料库，再生成/)).toBeInTheDocument()
})
