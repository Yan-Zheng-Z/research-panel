import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider } from 'antd'
import { expect, test, vi } from 'vitest'
import { Shell } from './Shell'
import { SelectionProvider } from '../state/selection'

const state = vi.hoisted(() => ({ current: 'w1', calls: [] as string[] }))
const ddSubject = vi.hoisted(() => ({ id: 1, kind: 'manager', name: '某管理人', instrument_id: null, parent_id: null, benchmark: null, note: null, nav_columns: null, last_report_at: null }))

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string, init?: { method?: string; body?: string }) => {
    state.calls.push(`${init?.method ?? 'GET'} ${path} [${state.current}]`)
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
    if (path === '/api/settings' && !init?.method) return { 'refresh.intraday_seconds': 30 }
    if (path === '/api/instruments') return []
    if (path === '/api/dd/subjects') return [ddSubject]
    if (path === '/api/dd/subjects/1')
      return { subject: ddSubject, children: [], materials: [], reports: [], status: { state: 'idle', report_id: null, progress: null, message: null } }
    if (path === '/api/dd/subjects/1/status') return { state: 'idle', report_id: null, progress: null, message: null }
    return {}
  }),
}))

test('unsaved settings edits are dropped when switching workspace', async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <QueryClientProvider client={qc}>
        <SelectionProvider>
          <Shell />
        </SelectionProvider>
      </QueryClientProvider>
    </ConfigProvider>,
  )
  await screen.findByRole('button', { name: /个人/ })
  await userEvent.click(screen.getByRole('button', { name: '设置' }))
  const input = await screen.findByLabelText('盘中刷新间隔')
  await waitFor(() => expect(input).toHaveValue('30'))
  await userEvent.clear(input)
  await userEvent.type(input, '99')
  expect(screen.getByRole('button', { name: '保存设置' })).toBeEnabled()

  await userEvent.click(screen.getByRole('button', { name: /个人/ }))
  await userEvent.click(await screen.findByText('研究'))
  await screen.findByRole('button', { name: /研究/ })

  await waitFor(() => expect(screen.getByLabelText('盘中刷新间隔')).toHaveValue('30'))
  expect(screen.getByRole('button', { name: '保存设置' })).toBeDisabled()
  expect(state.calls.some((c) => c.startsWith('PATCH'))).toBe(false)
})

test('selected due-diligence subject is cleared when switching workspace', async () => {
  state.current = 'w1'
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <QueryClientProvider client={qc}>
        <SelectionProvider>
          <Shell />
        </SelectionProvider>
      </QueryClientProvider>
    </ConfigProvider>,
  )
  await screen.findByRole('button', { name: /个人/ })
  await userEvent.click(screen.getByRole('button', { name: '尽调' }))
  await userEvent.click(await screen.findByText('某管理人'))
  await screen.findByRole('heading', { name: /某管理人/ })
  await userEvent.click(screen.getByRole('button', { name: /个人/ }))
  await userEvent.click(await screen.findByText('研究'))
  await screen.findByRole('button', { name: /研究/ })
  expect(await screen.findByText('请在左侧选择或新建一个尽调对象')).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: /某管理人/ })).toBeNull()
})
