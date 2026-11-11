import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import { PortfolioReports } from './PortfolioTab'

const state = vi.hoisted(() => ({
  calls: [] as string[],
  statusSeq: [] as string[],
  generated: false,
  headline: '旧结论',
}))

vi.mock('../charts/Chart', () => ({ Chart: () => <div /> }))

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string, init?: { method?: string }) => {
    state.calls.push(`${init?.method ?? 'GET'} ${path}`)
    if (path === '/api/reports?kind=weekly') {
      return { days: [{ day: '2026-11-06', status: 'done', created_at: '', verification: null }, { day: '2026-10-30', status: 'done', created_at: '', verification: null }] }
    }
    if (path.endsWith('/generate')) return { started: true }
    if (path.endsWith('/status')) {
      const next = state.statusSeq.length > 1 ? state.statusSeq.shift()! : state.statusSeq[0]
      if (next === 'done') state.headline = '新结论'
      return { state: next, message: null }
    }
    const day = path.split('/').pop()
    return {
      kind: 'weekly',
      day,
      status: 'done',
      created_at: '2026-11-06 16:00:00',
      window_start: '',
      window_end: '',
      model: null,
      prompt_tokens: 0,
      completion_tokens: 0,
      template: { id: 'w', kind: 'weekly', name: 'w', params: { highlight_count: 3, tone: '', focus: '', extra: '', model: null }, builtin: 1, updated_at: '' },
      sources: [],
      error: null,
      content: {
        highlights: { items: [], error: null, consistency_done: false },
        holdings: [],
        macro: { items: [], error: null },
        overnight: { items: [], error: null },
        market_news: { items: [], error: null },
        verification: { total: 0, verified: 0, unverified: 0 },
        omitted: {},
        usage: { prompt_tokens: 0, completion_tokens: 0, calls: 0, cached_calls: 0 },
        headline: { text: state.headline, checks: [] },
        movers: [],
      },
    }
  }),
}))

const statusCalls = (day: string) => state.calls.filter((c) => c === `GET /api/reports/weekly/${day}/status`).length
const recordCalls = (day: string) => state.calls.filter((c) => c === `GET /api/reports/weekly/${day}`).length
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

async function regenerate() {
  await userEvent.click(screen.getByRole('button', { name: '重新生成' }))
  const buttons = await screen.findAllByRole('button', { name: '重新生成' })
  await userEvent.click(buttons[buttons.length - 1])
}

function setup() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <PortfolioReports pollMs={30} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  state.calls = []
  state.headline = '旧结论'
})

it('重新生成：轮询到完成后停止并刷新报告', async () => {
  state.statusSeq = ['running', 'running', 'done']
  setup()
  expect(await screen.findByText('旧结论')).toBeInTheDocument()
  const before = recordCalls('2026-11-06')
  await regenerate()
  expect(await screen.findByText('新结论')).toBeInTheDocument()
  expect(recordCalls('2026-11-06')).toBeGreaterThan(before)
  await sleep(150)
  const settled = statusCalls('2026-11-06')
  expect(settled).toBe(3)
  await sleep(200)
  expect(statusCalls('2026-11-06')).toBe(settled)
})

it('生成中切换日期：旧日期不再轮询', async () => {
  state.statusSeq = ['running']
  setup()
  await screen.findByText('旧结论')
  await regenerate()
  await waitFor(() => expect(statusCalls('2026-11-06')).toBeGreaterThan(0))
  await userEvent.click(screen.getByRole('combobox', { name: '报告日期' }))
  await userEvent.click(await screen.findByTitle('2026-10-30'))
  await sleep(60)
  const frozen = statusCalls('2026-11-06')
  await sleep(200)
  expect(statusCalls('2026-11-06')).toBe(frozen)
  expect(statusCalls('2026-10-30')).toBe(0)
})
