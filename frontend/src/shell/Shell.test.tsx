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
  expect(screen.getByText('AI 工作区将在第 5 阶段提供')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '收起 AI 侧栏' }))
  expect(screen.queryByText('AI 工作区将在第 5 阶段提供')).toBeNull()
  expect(JSON.parse(localStorage.getItem('rp.layout')!).sidebarCollapsed).toBe(true)
})
