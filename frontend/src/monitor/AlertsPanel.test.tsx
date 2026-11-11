import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import { AlertsPanel } from './AlertsPanel'

const state = vi.hoisted(() => ({
  read: [] as number[],
  calls: [] as string[],
  empty: false,
  failRead: false,
}))

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string, init?: { method?: string; body?: string }) => {
    state.calls.push(`${init?.method ?? 'GET'} ${path} ${init?.body ?? ''}`.trim())
    if (path === '/api/monitor/alerts/read') {
      if (state.failRead) throw new Error('网络错误')
      const ids = (JSON.parse(init!.body!) as { ids?: number[] }).ids ?? [1, 2]
      state.read.push(...ids)
      return { ok: true, count: ids.length }
    }
    const row = (id: number, title: string) => ({
      id,
      created_at: '2026-11-10T10:00:00',
      rule: 'daily_move',
      instrument_id: null,
      day: '2026-11-10',
      title,
      body: '',
      notified_at: null,
      read_at: state.read.includes(id) ? '2026-11-10T11:00:00' : null,
    })
    const items = state.empty ? [] : [row(1, '某股涨超 5%'), row(2, '组合回撤超 15%')]
    return {
      status: 'ok',
      data: { items, unread: items.filter((r) => r.read_at == null).length },
      fetched_at: null,
      source: '本地',
      error: null,
      last_success_at: null,
      stale: false,
    }
  }),
}))

beforeEach(() => {
  state.read = []
  state.calls = []
  state.empty = false
  state.failRead = false
})

it('提醒可标为已读', async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <AlertsPanel />
    </QueryClientProvider>,
  )
  const rows = await screen.findAllByTestId('alert-row')
  expect(rows).toHaveLength(2)
  expect(rows[0]).toHaveAttribute('data-unread', 'true')
  expect(screen.getByText('2 条未读')).toBeInTheDocument()

  await userEvent.click(rows[0].querySelector('button')!)
  await waitFor(() => expect(screen.getAllByTestId('alert-row')[0]).toHaveAttribute('data-unread', 'false'))
  expect(state.calls).toContain('POST /api/monitor/alerts/read {"ids":[1]}')
  expect(screen.getAllByTestId('alert-row')[1]).toHaveAttribute('data-unread', 'true')
  expect(screen.getByText('1 条未读')).toBeInTheDocument()
})

it('接口没给更新时间时按北京时间显示本地获取时间', async () => {
  const now = vi.spyOn(Date, 'now').mockReturnValue(Date.UTC(2026, 10, 10, 2, 5, 0)) // 北京 10:05
  try {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <AlertsPanel />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('更新于 11-10 10:05')).toBeInTheDocument()
  } finally {
    now.mockRestore()
  }
})

it('没有提醒时显示暂无提醒、不显示未读和按钮', async () => {
  state.empty = true
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <AlertsPanel />
    </QueryClientProvider>,
  )
  expect(await screen.findByText('暂无提醒')).toBeInTheDocument()
  expect(screen.queryByText(/条未读/)).toBeNull()
  expect(screen.queryByRole('button', { name: '全部标为已读' })).toBeNull()
})

it('提醒正文为空时不显示分隔点', async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <AlertsPanel />
    </QueryClientProvider>,
  )
  const rows = await screen.findAllByTestId('alert-row')
  expect(rows[0].textContent).not.toContain('·')
})

it('标为已读失败时提示', async () => {
  state.failRead = true
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <AlertsPanel />
    </QueryClientProvider>,
  )
  const rows = await screen.findAllByTestId('alert-row')
  await userEvent.click(rows[0].querySelector('button')!)
  expect(await screen.findByText('标为已读失败：网络错误')).toBeInTheDocument()
  expect(screen.getAllByTestId('alert-row')[0]).toHaveAttribute('data-unread', 'true')
})
