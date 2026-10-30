import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, test, vi } from 'vitest'
import { WorkspaceSwitcher } from './WorkspaceSwitcher'
import { SelectionProvider, useSelection } from '../state/selection'

const state = vi.hoisted(() => ({ current: 'w1', log: [] as string[] }))

vi.mock('../archive/noteSaves', () => ({
  flushPendingNotes: vi.fn(async () => {
    await new Promise((r) => setTimeout(r, 20))
    state.log.push('flush')
  }),
}))

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string, init?: { method?: string }) => {
    if (init?.method) state.log.push(`${init.method} ${path}`)
    if (path === '/api/workspaces' && !init?.method) {
      return {
        workspaces: [
          { id: 'w1', name: '个人', created_at: 'x' },
          { id: 'w2', name: '研究', created_at: 'x' },
        ],
        current: state.current,
      }
    }
    if (path === '/api/workspaces/w2/activate') state.current = 'w2'
    if (path === '/api/workspaces') return { id: 'w3', name: '新', created_at: 'x' }
    return {}
  }),
}))

function Probe() {
  const { selected, select } = useSelection()
  return (
    <>
      <button onClick={() => select({ id: 1, kind: 'stock', code: '600000', name: '浦发', exchange: 'SH' })}>pick</button>
      <span data-testid="sel">{selected ? selected.code : 'none'}</span>
    </>
  )
}

test('switching workspace shows new name and clears selection', async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <SelectionProvider>
        <WorkspaceSwitcher />
        <Probe />
      </SelectionProvider>
    </QueryClientProvider>,
  )
  await screen.findByText(/个人/)
  await userEvent.click(screen.getByText('pick'))
  expect(screen.getByTestId('sel')).toHaveTextContent('600000')
  await userEvent.click(screen.getByRole('button', { name: /个人/ }))
  await userEvent.click(await screen.findByText('研究'))
  expect(await screen.findByRole('button', { name: /研究/ })).toBeInTheDocument()
  expect(screen.getByTestId('sel')).toHaveTextContent('none')
})

test('pending notes are saved before the workspace is activated', async () => {
  state.current = 'w1'
  state.log = []
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <SelectionProvider>
        <WorkspaceSwitcher />
      </SelectionProvider>
    </QueryClientProvider>,
  )
  await userEvent.click(await screen.findByRole('button', { name: /个人/ }))
  await userEvent.click(await screen.findByText('研究'))
  await screen.findByRole('button', { name: /研究/ })
  expect(state.log).toEqual(['flush', 'POST /api/workspaces/w2/activate'])
})

test('create-then-activate also saves pending notes first', async () => {
  state.current = 'w1'
  state.log = []
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <SelectionProvider>
        <WorkspaceSwitcher />
      </SelectionProvider>
    </QueryClientProvider>,
  )
  await userEvent.click(await screen.findByRole('button', { name: /个人/ }))
  await userEvent.click(await screen.findByText('新建空间'))
  await userEvent.type(await screen.findByPlaceholderText('空间名称'), '新')
  await userEvent.click(screen.getByRole('button', { name: /创\s*建/ }))
  await vi.waitFor(() => expect(state.log).toContain('POST /api/workspaces/w3/activate'))
  expect(state.log).toEqual(['flush', 'POST /api/workspaces', 'POST /api/workspaces/w3/activate'])
})
