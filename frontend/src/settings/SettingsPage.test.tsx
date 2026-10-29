import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider } from 'antd'
import { beforeEach, expect, test, vi } from 'vitest'
import { SettingsPage } from './SettingsPage'

const mocks = vi.hoisted(() => ({
  settings: {} as Record<string, unknown>,
  patchError: null as null | { message: string; field: string },
  calls: [] as string[],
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
  return {
    ApiError,
    api: vi.fn(async (path: string, init?: { method?: string; body?: string }) => {
      mocks.calls.push(`${init?.method ?? 'GET'} ${path} ${init?.body ?? ''}`.trim())
      if (path === '/api/settings' && init?.method === 'PATCH') {
        if (mocks.patchError) throw new ApiError(422, mocks.patchError.message, mocks.patchError.field)
        return { ...mocks.settings, ...JSON.parse(init.body!) }
      }
      if (path === '/api/settings') return mocks.settings
      if (path === '/api/system/info') return { data_root: 'C:\\data', workspace_dir: 'C:\\data\\personal', workspace_id: 'personal' }
      if (path === '/api/system/restore') return { workspace: { id: 'w2', name: '恢复的工作空间', created_at: '' }, notice: '请重新填写 API Key' }
      if (path === '/api/system/selfcheck') return [{ name: 'akshare.stocks', ok: true, rows: 5000, error: null, elapsed_ms: 120 }]
      return {}
    }),
  }
})

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <QueryClientProvider client={qc}>
        <SettingsPage />
      </QueryClientProvider>
    </ConfigProvider>,
  )
}

beforeEach(() => {
  mocks.settings = { has_api_key: false, 'network.llm_enabled': true, 'refresh.intraday_seconds': 30 }
  mocks.patchError = null
  mocks.calls = []
})

test('refresh below 15 shows backend validation message', async () => {
  mocks.patchError = { field: 'refresh.intraday_seconds', message: '盘中刷新间隔不能小于 15 秒' }
  renderPage()
  const input = await screen.findByLabelText('盘中刷新间隔')
  await userEvent.clear(input)
  await userEvent.type(input, '10')
  await userEvent.click(screen.getByRole('button', { name: '保存设置' }))
  expect(await screen.findByText('盘中刷新间隔不能小于 15 秒')).toBeVisible()
})

test('patch sends only changed keys', async () => {
  renderPage()
  const input = await screen.findByLabelText('盘中刷新间隔')
  await userEvent.clear(input)
  await userEvent.type(input, '60')
  await userEvent.click(screen.getByRole('button', { name: '保存设置' }))
  await waitFor(() => expect(mocks.calls).toContain('PATCH /api/settings {"refresh.intraday_seconds":60}'))
})

test('api key never rendered back', async () => {
  mocks.settings = { has_api_key: true, 'network.llm_enabled': true }
  renderPage()
  expect(await screen.findByText(/已保存/)).toBeVisible()
  expect(screen.queryByDisplayValue(/sk-/)).toBeNull()
  expect(screen.getByRole('button', { name: /更\s?换/ })).toBeVisible()
})

test('llm toggle off disables test button', async () => {
  mocks.settings = { has_api_key: true, 'network.llm_enabled': false }
  renderPage()
  expect(await screen.findByRole('button', { name: '测试连接' })).toBeDisabled()
})

test('shows data dir, restore notice and selfcheck table', async () => {
  renderPage()
  expect(await screen.findByText('C:\\data')).toBeVisible()
  await userEvent.type(screen.getByPlaceholderText('备份文件路径'), 'C:\\b.zip')
  await userEvent.click(screen.getByRole('button', { name: '恢复为新工作空间' }))
  expect(await screen.findByText(/请重新填写 API Key/)).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: '接口自检' }))
  expect(await screen.findByText('akshare.stocks')).toBeVisible()
})
