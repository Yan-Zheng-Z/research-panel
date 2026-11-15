import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, test, vi } from 'vitest'
import { Shell } from './Shell'
import { SelectionProvider } from '../state/selection'

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string) => {
    if (path === '/api/workspaces') {
      return { workspaces: [{ id: 'w1', name: '个人', created_at: '2026-01-01' }], current: 'w1' }
    }
    if (path === '/api/library/items') return { items: [] }
    if (path === '/api/library/status') return { state: 'idle', queue: 0, current: null, done: 0, failed: 0 }
    if (path === '/api/watchlist' || path === '/api/positions' || path === '/api/templates') return []
    return {}
  }),
}))

function renderShell() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <SelectionProvider>
        <Shell />
      </SelectionProvider>
    </QueryClientProvider>,
  )
}

beforeEach(() => localStorage.clear())

test('icon rail switches module and hides instrument list on settings', async () => {
  renderShell()
  expect(screen.getByTestId('instrument-pane')).toBeVisible()
  expect(screen.getByText('我的标的')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '设置' }))
  expect(screen.queryByTestId('instrument-pane')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: '监控' }))
  expect(screen.getByTestId('instrument-pane')).toBeVisible()
  expect(await screen.findByRole('tab', { name: '我的组合' })).toBeInTheDocument()
})

test('workspace name always shown', async () => {
  renderShell()
  expect(await screen.findByText(/个人/)).toBeInTheDocument()
})

test('ai sidebar collapse persists in rp.layout', async () => {
  renderShell()
  expect(screen.getByText('综合工作区')).toBeInTheDocument()
  expect(screen.getByPlaceholderText('向 AI 提问')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '收起 AI 侧栏' }))
  expect(screen.queryByPlaceholderText('向 AI 提问')).toBeNull()
  expect(JSON.parse(localStorage.getItem('rp.layout')!).sidebarCollapsed).toBe(true)
})

test('library module shows the library page, not a placeholder', async () => {
  renderShell()
  await userEvent.click(screen.getByRole('button', { name: '资料库' }))
  expect(await screen.findByPlaceholderText('搜索资料库')).toBeInTheDocument()
  expect(screen.queryByText(/该功能将在/)).toBeNull()
})

test('templates module shows the templates page, not a placeholder', async () => {
  renderShell()
  await userEvent.click(screen.getByRole('button', { name: '模板' }))
  expect(await screen.findByText('暂无模板')).toBeInTheDocument()
  expect(screen.queryByText(/该功能将在/)).toBeNull()
})

test('resolveResearchInstrument reports missing and loading instead of silently failing', async () => {
  const { resolveResearchInstrument } = await import('./Shell')
  const inst = { id: 1, kind: 'stock' as const, code: '600519', name: '贵州茅台', exchange: 'SH' }
  expect(resolveResearchInstrument([inst], false, '1')).toEqual({ inst })
  expect(resolveResearchInstrument([inst], false, '9')).toEqual({ notice: 'missing' })
  expect(resolveResearchInstrument([], true, '9')).toEqual({ notice: 'loading' })
})
