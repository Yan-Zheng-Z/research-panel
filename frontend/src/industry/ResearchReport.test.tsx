import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider, Modal } from 'antd'
import type { ReactNode } from 'react'
import { beforeEach, expect, test, vi } from 'vitest'
import { ResearchReport } from './ResearchReport'
import { IndustryResearchCard } from './IndustryResearchCard'

const mocks = vi.hoisted(() => ({
  calls: [] as { path: string; method: string; body?: Record<string, unknown> }[],
  reports: [] as Record<string, unknown>[],
  record: {} as Record<string, unknown>,
  byId: {} as Record<number, Record<string, unknown>>,
  estimate: { used: 10, cap: 100, estimate: 20, needs_confirm: false },
  statuses: [] as Record<string, unknown>[],
  library: { items: 3, ready: 2 } as { items: number; ready: number } | null,
  libraryItems: [] as Record<string, unknown>[],
  stocks: [] as Record<string, unknown>[],
}))

vi.mock('../api/client', () => {
  class ApiError extends Error {
    status: number
    field?: string
    constructor(status: number, message: string, field?: string) {
      super(message)
      this.status = status
      this.field = field
    }
  }
  const idle = { state: 'idle', report_id: null, progress: null, error: null }
  const handle = async (path: string, init?: { method?: string; body?: string }) => {
    const method = init?.method ?? 'GET'
    mocks.calls.push({ path, method, body: init?.body ? JSON.parse(init.body) : undefined })
    if (path.startsWith('/api/industry-research/estimate')) return mocks.estimate
    if (path.startsWith('/api/industry-research/generate')) return { report_id: 7 }
    if (path.startsWith('/api/industry-research/status'))
      return mocks.statuses.length > 1 ? mocks.statuses.shift() : (mocks.statuses[0] ?? idle)
    if (/\/export$/.test(path)) return { path: 'x' }
    if (/^\/api\/industry-research\/reports\/\d+$/.test(path)) return mocks.byId[Number(path.split('/').pop())] ?? mocks.record
    if (path.startsWith('/api/industry-research/detail'))
      return { subject: { name: '半导体' }, reports: mocks.reports, status: idle, library: mocks.library }
    if (path.startsWith('/api/industry-research/industry-stocks')) return mocks.stocks
    if (path.startsWith('/api/library/items')) return { items: mocks.libraryItems }
    if (path === '/api/library/research') return { item_id: 1, duplicate: init?.body?.includes('x/5.pdf') ?? false }
    return { ok: true }
  }
  return { ApiError, api: vi.fn(handle) }
})

const pt = (over: Record<string, unknown>) => ({
  id: '1-1', title: '要点甲', status: 'grounded', text: '结论甲[1]', checks: [], sources: [1], missing: null,
  reason: null, consistency: null, ...over,
})
const record = (parts: unknown[], over: Record<string, unknown> = {}) => ({
  id: 3, target_kind: 'industry', target: '半导体', status: 'done', created_at: '2026-11-10T09:30:00',
  model: 'deepseek-flash', prompt_tokens: 100, completion_tokens: 50,
  sources: [{ id: 1, kind: 'research', title: '某研报', time: null, text: '', url: null, fields: null }],
  content: {
    summary: { title: '半导体：景气回升', text: '摘要文字', checks: [] }, summary_error: null, parts,
    checklists: { materials: [] }, verification: { total: 4, verified: 3, unverified: 1, removed: 1 },
  },
  error: null, ...over,
})
const row = (id: number, created: string, status = 'done') => ({ id, status, created_at: created, error: null })

function wrap(node: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <QueryClientProvider client={qc}>{node}</QueryClientProvider>
    </ConfigProvider>,
  )
}
const renderView = () => wrap(<ResearchReport kind="industry" target="半导体" title="半导体" />)

beforeEach(() => {
  Modal.destroyAll()
  document.querySelectorAll('.ant-modal-root').forEach((n) => n.remove())
  mocks.calls = []
  mocks.reports = [row(3, '2026-11-10T09:30:00')]
  mocks.statuses = []
  mocks.byId = {}
  mocks.library = { items: 3, ready: 2 }
  mocks.libraryItems = []
  mocks.stocks = []
  mocks.estimate = { used: 10, cap: 100, estimate: 20, needs_confirm: false }
  mocks.record = record([
    {
      key: 'p1', title: '第一部分', error: null,
      points: [pt({}), pt({ id: '1-2', title: '要点乙', status: 'missing', text: null, sources: [], missing: '缺行业深度', reason: '资料库中暂无该行业资料' })],
    },
  ])
})

test('renders points with neutral status tags', async () => {
  renderView()
  expect(await screen.findByText('半导体：景气回升')).toBeInTheDocument()
  await screen.findByText('要点甲')
  const blue = screen.getByText('有依据').closest('.ant-tag') as HTMLElement
  const gold = screen.getByText('资料不足').closest('.ant-tag') as HTMLElement
  expect(blue.className).toMatch(/blue/)
  expect(gold.className).toMatch(/gold/)
  for (const t of [blue, gold]) expect(t.className).not.toMatch(/red|green|error|success/)
  expect(screen.getByText('资料库中暂无该行业资料')).toBeInTheDocument()
  expect(screen.getByText(/缺行业深度/)).toBeInTheDocument()
  expect(screen.getByText(/本次用量：输入 100 \/ 输出 50/)).toBeInTheDocument()
  expect(screen.getByText(/核对数字 4 个/)).toBeInTheDocument()
})

test('confirms before generating over half cap', async () => {
  mocks.estimate = { used: 60, cap: 100, estimate: 30, needs_confirm: true }
  renderView()
  await userEvent.click(await screen.findByRole('button', { name: /重新生成/ }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByText(/今日已用：60/)).toBeInTheDocument()
  expect(within(dialog).getByText(/本次预计：30/)).toBeInTheDocument()
  expect(within(dialog).getByText(/每日上限：100/)).toBeInTheDocument()
  expect(mocks.calls.some((c) => c.path.includes('/generate'))).toBe(false)
  await userEvent.click(within(dialog).getByRole('button', { name: /确认生成/ }))
  await waitFor(() =>
    expect(mocks.calls.find((c) => c.path.includes('/generate'))?.body).toEqual({ kind: 'industry', target: '半导体', confirmed: true }),
  )
})

test('polls while running then shows report', async () => {
  mocks.statuses = [
    { state: 'running', report_id: 7, progress: '第 1 部分', error: null },
    { state: 'done', report_id: 7, progress: null, error: null },
  ]
  mocks.byId = {
    7: record([{ key: 'p1', title: '新部分', error: null, points: [pt({ id: '2-1', title: '新要点' })] }], { id: 7, created_at: '2026-11-11T10:00:00' }),
  }
  renderView()
  await screen.findByText('正在生成：第 1 部分')
  mocks.reports = [row(7, '2026-11-11T10:00:00'), row(3, '2026-11-10T09:30:00')]
  expect(await screen.findByText('新要点', undefined, { timeout: 5000 })).toBeInTheDocument()
}, 10000)

test('shows materials checklist', async () => {
  const r = record([{ key: 'p1', title: '第一部分', error: null, points: [pt({})] }])
  ;(r.content as Record<string, unknown>).checklists = { materials: [{ point: '1-1', text: '行业景气度报告', note: '资料库缺少' }] }
  mocks.record = r
  renderView()
  expect(await screen.findByText('建议去找的资料')).toBeInTheDocument()
  expect(screen.getByText('行业景气度报告')).toBeInTheDocument()
  expect(screen.getByText('资料库缺少')).toBeInTheDocument()
})

test('adds latest five reports skipping saved ones', async () => {
  const rows = [1, 2, 3, 4, 5, 6, 7].map((n) => ({
    date: `2026-11-0${n}`, title: `研报${n}`, industry: '半导体', org: 'X', rating: '', info_code: `c${n}`, pdf_url: `http://x/${n}.pdf`,
  }))
  mocks.libraryItems = [{ id: 9, source_url: 'http://x/6.pdf', industry: '半导体' }]
  wrap(<IndustryResearchCard name="半导体" reports={rows} />)
  expect(await screen.findByText(/资料库已有 3 篇/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '把最近 5 篇研报加入资料库' }))
  expect(await screen.findByText('已加入 3 篇，跳过 2 篇（已在资料库）')).toBeInTheDocument()
  const posts = mocks.calls.filter((c) => c.path === '/api/library/research')
  expect(posts.map((c) => c.body?.pdf_url)).toEqual(['http://x/7.pdf', 'http://x/5.pdf', 'http://x/4.pdf', 'http://x/3.pdf'])
  expect(posts[0].body).toEqual({ pdf_url: 'http://x/7.pdf', title: '研报7', date: '2026-11-07', industry: '半导体' })
})

test('shows a warning when the library search failed', async () => {
  const r = record([{ key: 'p1', title: '第一部分', error: null, points: [pt({})] }])
  ;(r.content as Record<string, unknown>).library_error = '资料库检索不可用'
  mocks.record = r
  renderView()
  expect(await screen.findByText('资料库检索暂时不可用：资料库检索不可用')).toBeInTheDocument()
})

test('disables adding reports when none has a pdf', async () => {
  const rows = [{ date: '2026-11-01', title: '研报1', industry: '半导体', org: 'X', rating: '', info_code: 'c1', pdf_url: '' }]
  wrap(<IndustryResearchCard name="半导体" reports={rows} />)
  const btn = await screen.findByRole('button', { name: '把最近 5 篇研报加入资料库' })
  expect(btn).toBeDisabled()
  expect(screen.getByText('该行业近 30 天没有可加入的研报')).toBeInTheDocument()
})
