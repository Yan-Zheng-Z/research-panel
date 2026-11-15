import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider } from 'antd'
import { beforeEach, expect, test, vi } from 'vitest'
import { TemplatesPage } from './TemplatesPage'

const mocks = vi.hoisted(() => ({
  calls: [] as { path: string; method: string; body?: Record<string, unknown> }[],
  items: [] as Record<string, unknown>[],
  putError: null as { message: string; field: string } | null,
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
  const handle = async (path: string, init?: { method?: string; body?: unknown }) => {
    const method = init?.method ?? 'GET'
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined
    mocks.calls.push({ path, method, body })
    if (path === '/api/templates') return mocks.items
    if (method === 'PUT') {
      if (mocks.putError) throw new ApiError(422, mocks.putError.message, mocks.putError.field)
      return { ...mocks.items[0], params: body }
    }
    return mocks.items[0]
  }
  return { ApiError, api: vi.fn(handle) }
})

const fields = [
  { key: 'highlight_count', label: '要点条数', type: 'int', min: 1, max: 5 },
  { key: 'tone', label: '口吻', type: 'text', max_len: 500 },
  { key: 'extra', label: '补充要求', type: 'textarea', max_len: 500 },
  { key: 'strict', label: '严格模式', type: 'bool' },
]
const item = (over: Record<string, unknown>) => ({
  id: 'briefing', kind: 'briefing', name: '晨报模板', used_by: '晨报、午报', fields,
  params: { highlight_count: 4, tone: '简洁', extra: '', strict: false },
  defaults: {}, modified: false, updated_at: null, model: 'deepseek-flash', ...over,
})

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <QueryClientProvider client={qc}>
        <TemplatesPage />
      </QueryClientProvider>
    </ConfigProvider>,
  )
}

beforeEach(() => {
  mocks.calls = []
  mocks.putError = null
  mocks.items = [
    item({ modified: true, updated_at: '2026-11-15 09:00:00' }),
    item({ id: 'dd', kind: 'dd', name: '基金尽调模板', used_by: '基金尽调报告' }),
  ]
})

test('lists templates with modified tag', async () => {
  renderPage()
  expect(await screen.findByText('基金尽调模板')).toBeInTheDocument()
  expect(screen.getAllByText('晨报模板').length).toBeGreaterThan(0)
  expect(screen.getByText('基金尽调报告')).toBeInTheDocument()
  expect(screen.getAllByText('已修改')).toHaveLength(1)
})

test('renders form from field definitions', async () => {
  renderPage()
  expect(await screen.findByLabelText('要点条数')).toHaveValue('4')
  expect(screen.getByLabelText('口吻')).toHaveValue('简洁')
  expect(screen.getByLabelText('补充要求')).toBeInTheDocument()
  expect(screen.getByRole('switch', { name: '严格模式' })).toBeInTheDocument()
  expect(screen.getByText('模型：deepseek-flash')).toBeInTheDocument()
  expect(screen.getByText('最后修改：2026-11-15 09:00:00')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /^保 ?存$/ })).toBeDisabled()
})

test('saves changed values and shows success', async () => {
  const user = userEvent.setup()
  renderPage()
  const tone = await screen.findByLabelText('口吻')
  await user.clear(tone)
  await user.type(tone, '客观')
  await user.click(screen.getByRole('button', { name: /^保 ?存$/ }))
  expect(await screen.findByText('已保存，之后生成的报告会使用新设置')).toBeInTheDocument()
  const put = mocks.calls.find((c) => c.method === 'PUT')!
  expect(put.path).toBe('/api/templates/item/briefing')
  expect(put.body?.tone).toBe('客观')
})

test('shows field error on 422', async () => {
  mocks.putError = { message: '不能超过 500 字', field: 'tone' }
  const user = userEvent.setup()
  renderPage()
  const tone = await screen.findByLabelText('口吻')
  await user.type(tone, '字')
  await user.click(screen.getByRole('button', { name: /^保 ?存$/ }))
  expect(await screen.findByText('不能超过 500 字')).toBeInTheDocument()
})

test('field error clears when the field is edited', async () => {
  mocks.putError = { message: '不能超过 500 字', field: 'tone' }
  const user = userEvent.setup()
  renderPage()
  const tone = await screen.findByLabelText('口吻')
  await user.type(tone, '字')
  await user.click(screen.getByRole('button', { name: /^保 ?存$/ }))
  expect(await screen.findByText('不能超过 500 字')).toBeInTheDocument()
  await user.type(tone, '再')
  await waitFor(() => expect(screen.queryByText('不能超过 500 字')).toBeNull())
})

test('reset asks for confirmation', async () => {
  const user = userEvent.setup()
  renderPage()
  await user.click(await screen.findByRole('button', { name: /恢复默认/  }))
  expect((await screen.findAllByText(/恢复默认后，之后生成的报告会使用默认设置/)).length).toBeGreaterThan(0)
  expect(mocks.calls.some((c) => c.method === 'POST')).toBe(false)
  await user.click(screen.getByRole('button', { name: /确\s*定/ }))
  await waitFor(() =>
    expect(mocks.calls.some((c) => c.method === 'POST' && c.path === '/api/templates/item/briefing/reset')).toBe(true),
  )
})

test('warns before switching with unsaved changes', async () => {
  const user = userEvent.setup()
  renderPage()
  const tone = await screen.findByLabelText('口吻')
  await user.type(tone, '字')
  await user.click(screen.getByText('基金尽调模板'))
  expect((await screen.findAllByText('有未保存的修改，切换后会丢失，继续吗？')).length).toBeGreaterThan(0)
  expect(screen.getByRole('heading', { name: '晨报模板' })).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: /继\s*续/ }))
  expect(await screen.findByRole('heading', { name: '基金尽调模板' })).toBeInTheDocument()
})
