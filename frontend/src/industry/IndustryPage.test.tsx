import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import { IndustryPage } from './IndustryPage'

vi.mock('../charts/Chart', () => ({ Chart: () => <div data-testid="chart" /> }))
const apiMock = vi.fn()
vi.mock('../api/client', () => ({ api: (...a: unknown[]) => apiMock(...a) }))

const blk = (data: unknown, extra: object = {}) => ({
  status: 'ok', data, fetched_at: '2026-11-10T10:00:00', source: 's', error: null, last_success_at: null, stale: false, ...extra,
})
const row = (name: string, pct: number, net: number) => ({
  name, pct, amount_yi: 100, net_inflow_yi: net, up: 10, down: 5, leader: '某股', leader_pct: 5,
})
const list = blk([row('银行', 0.5, 3), row('半导体', 2.5, -1), row('煤炭', -1.2, 8)])
const report = { date: '2026-11-05', title: '半导体周报', industry: '半导体', org: '某券商', rating: '增持', info_code: 'A1', pdf_url: 'http://x/a.pdf' }
let detail: Record<string, unknown>

function setup() {
  apiMock.mockImplementation(async (path: string) => {
    if (path === '/api/industry') return list
    if (path === '/api/library/research') return { item_id: 1, duplicate: false }
    if (path.startsWith('/api/industry-research/detail'))
      return { subject: { name: '半导体' }, reports: [], status: { state: 'idle', report_id: null, progress: null, error: null }, library: { items: 2, ready: 1 } }
    if (path.startsWith('/api/industry-research/status')) return { state: 'idle', report_id: null, progress: null, error: null }
    if (path.startsWith('/api/industry-research/industry-stocks')) return []
    return detail
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <IndustryPage />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  apiMock.mockReset()
  detail = {
    index: blk([{ date: '2026-11-10', open: 1, high: 2, low: 1, close: 1.5, volume: 1, amount: 1 }]),
    flow: blk({ name: '半导体', pct: 2.5, inflow_yi: 30, outflow_yi: 20, net_yi: 10 }),
    reports: blk([report]),
  }
})

it('行业列表按涨跌幅排序', async () => {
  setup()
  await screen.findByText('半导体')
  const names = () => screen.getAllByRole('row').slice(1).map((r) => within(r).getAllByRole('cell')[0].textContent)
  expect(names()).toEqual(['半导体', '银行', '煤炭'])
  await userEvent.click(screen.getByText('净流入(亿)'))
  await userEvent.click(screen.getByText('净流入(亿)'))
  expect(names()[0]).toBe('煤炭')
})

it('点击行业显示详情和研报', async () => {
  setup()
  await userEvent.click(await screen.findByText('半导体'))
  expect(await screen.findByText('半导体周报')).toBeInTheDocument()
  expect(screen.getByTestId('chart')).toBeInTheDocument()
  expect(screen.getByTestId('industry-flow')).toHaveTextContent('30.00 亿')
  expect(apiMock).toHaveBeenCalledWith('/api/industry/%E5%8D%8A%E5%AF%BC%E4%BD%93')
})

it('行业详情下方显示 AI 分析卡片和资料情况', async () => {
  setup()
  await userEvent.click(await screen.findByText('半导体'))
  expect(await screen.findByText('AI 分析')).toBeInTheDocument()
  expect(await screen.findByText(/资料库已有 2 篇该行业资料/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '把最近 5 篇研报加入资料库' })).toBeInTheDocument()
})

it('研报对不上时显示暂无', async () => {
  detail.reports = blk([])
  setup()
  await userEvent.click(await screen.findByText('半导体'))
  expect(await screen.findByText('近 30 天暂无该行业研报')).toBeInTheDocument()
})

it('一块数据失败其余照常', async () => {
  detail.flow = blk(null, { status: 'error', error: '资金流表中没有该行业' })
  setup()
  await userEvent.click(await screen.findByText('半导体'))
  expect(await screen.findByText(/资金流表中没有该行业/)).toBeInTheDocument()
  expect(screen.getByText('半导体周报')).toBeInTheDocument()
  expect(screen.getByTestId('chart')).toBeInTheDocument()
})


function mount() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <IndustryPage />
    </QueryClientProvider>,
  )
}

it('列表加载中显示转圈', async () => {
  apiMock.mockImplementation(() => new Promise(() => {}))
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}>
      <IndustryPage />
    </QueryClientProvider>,
  )
  await waitFor(() => expect(container.querySelector('.ant-spin')).not.toBeNull())
})

it('列表失败时提示并可重试，错误文字不用红色', async () => {
  apiMock.mockImplementation(async () => blk(null, { status: 'error', error: '连不上', fetched_at: null }))
  mount()
  const msg = await screen.findByText(/行业数据暂不可用：连不上/)
  expect(msg.closest('[style*="207, 19, 34"], [style*="#cf1322"]')).toBeNull()
  expect(screen.getByText('重试')).toBeInTheDocument()
})

it('列表为空时提示暂无', async () => {
  apiMock.mockImplementation(async () => blk([]))
  mount()
  expect(await screen.findByText('暂无行业数据')).toBeInTheDocument()
})

it('过期提示用通用文字', async () => {
  apiMock.mockImplementation(async () => blk([row('银行', 0.5, 3)], { stale: true }))
  mount()
  expect(await screen.findByTestId('stale-hint')).toHaveTextContent('数据可能过期')
})

it('详情中某块失败的文字不用红色', async () => {
  detail.flow = blk(null, { status: 'error', error: '资金流表中没有该行业' })
  setup()
  await userEvent.click(await screen.findByText('半导体'))
  const msg = await screen.findByText(/资金流表中没有该行业/)
  expect(msg.closest('[style*="207, 19, 34"], [style*="#cf1322"]')).toBeNull()
})

it('行业研报行存入资料库', async () => {
  setup()
  await userEvent.click(await screen.findByText('半导体'))
  await userEvent.click(await screen.findByRole('button', { name: '存入资料库' }))
  expect(await screen.findByText('已存入')).toBeInTheDocument()
  const call = apiMock.mock.calls.find((c) => c[0] === '/api/library/research')!
  expect(JSON.parse(call[1].body)).toEqual({ pdf_url: 'http://x/a.pdf', title: '半导体周报', date: '2026-11-05', industry: '半导体' })
})
