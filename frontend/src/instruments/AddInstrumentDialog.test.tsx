import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider } from 'antd'
import { beforeEach, expect, test, vi } from 'vitest'
import { AddInstrumentDialog } from './AddInstrumentDialog'

const mocks = vi.hoisted(() => ({ search: { items: [], source_status: 'ok', message: '' } as unknown, calls: [] as string[], mode: 'ok' as 'ok' | 'pending' | 'error' }))

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string, init?: { method?: string; body?: string }) => {
    mocks.calls.push(`${init?.method ?? 'GET'} ${path} ${init?.body ?? ''}`.trim())
    if (path.startsWith('/api/instruments/search')) {
      if (mocks.mode === 'pending') return new Promise(() => {})
      if (mocks.mode === 'error') throw new Error('服务器内部错误')
      return mocks.search
    }
    if (path === '/api/accounts') return []
    return { id: 7, kind: 'stock', code: '600519', name: '贵州茅台', exchange: 'SH' }
  }),
}))

function renderDialog() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <QueryClientProvider client={qc}>
        <AddInstrumentDialog open />
      </QueryClientProvider>
    </ConfigProvider>,
  )
}

beforeEach(() => {
  mocks.calls = []
  mocks.mode = 'ok'
})

test('colliding code shows both types for user to choose', async () => {
  mocks.search = {
    items: [
      { kind: 'stock', code: '000001', name: '平安银行', exchange: 'SZ' },
      { kind: 'fund', code: '000001', name: '华夏成长混合', exchange: null },
    ],
    source_status: 'ok',
    message: '',
  }
  renderDialog()
  await userEvent.type(screen.getByRole('textbox'), '000001')
  expect(await screen.findByText('股票')).toBeVisible()
  expect(screen.getByText('基金')).toBeVisible()
})

test('unavailable source shows message and manual entry', async () => {
  mocks.search = { items: [], source_status: 'unavailable', message: '数据源暂不可用，可以手动录入代码和名称' }
  renderDialog()
  await userEvent.type(screen.getByRole('textbox'), '600519')
  expect(await screen.findByText('手动录入')).toBeVisible()
  expect(screen.getByText('数据源暂不可用，可以手动录入代码和名称')).toBeVisible()
})

test('manual entry then add to watchlist posts kind, code and name', async () => {
  mocks.search = { items: [], source_status: 'unavailable', message: '不可用' }
  renderDialog()
  await userEvent.type(screen.getByRole('textbox'), '600519')
  await screen.findByText('手动录入')
  await userEvent.type(screen.getByLabelText('代码'), '600519')
  await userEvent.type(screen.getByLabelText('名称'), '贵州茅台')
  await userEvent.click(screen.getByRole('button', { name: '使用此标的' }))
  await userEvent.click(screen.getByRole('button', { name: '加入关注' }))
  await vi.waitFor(() =>
    expect(mocks.calls).toContain('POST /api/watchlist {"kind":"stock","code":"600519","name":"贵州茅台"}'),
  )
})

test('first-run search shows a loading hint while fetching', async () => {
  mocks.mode = 'pending'
  renderDialog()
  await userEvent.type(screen.getByRole('textbox'), '600519')
  expect(await screen.findByText('正在加载证券代码表，首次可能需要几十秒…')).toBeVisible()
})

test('search request failure shows error and manual entry', async () => {
  mocks.mode = 'error'
  renderDialog()
  await userEvent.type(screen.getByRole('textbox'), '600519')
  expect(await screen.findByText('服务器内部错误')).toBeVisible()
  expect(screen.getByText('手动录入')).toBeVisible()
  expect(screen.getByLabelText('代码')).toBeVisible()
})
