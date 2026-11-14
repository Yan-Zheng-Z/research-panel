import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider } from 'antd'
import { beforeEach, expect, test, vi } from 'vitest'
import { DdPage } from './DdPage'

const mocks = vi.hoisted(() => ({
  calls: [] as { path: string; method: string; body?: unknown }[],
  subjects: [] as Record<string, unknown>[],
  detail: {} as Record<string, unknown>,
  nav: null as Record<string, unknown> | null,
  deleteError: null as string | null,
}))

vi.mock('../api/client', () => {
  class ApiError extends Error {
    status: number
    constructor(status: number, message: string) {
      super(message)
      this.status = status
    }
  }
  const handle = async (path: string, init?: { method?: string; body?: unknown }) => {
    const method = init?.method ?? 'GET'
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : init?.body
    mocks.calls.push({ path, method, body })
    if (path === '/api/dd/subjects' && method === 'GET') return mocks.subjects
    if (path === '/api/dd/subjects' && method === 'POST') return { id: 99, kind: 'product', name: body.name, parent_id: body.parent_id }
    if (method === 'DELETE' && mocks.deleteError) throw new ApiError(409, mocks.deleteError)
    if (/\/nav-preview$/.test(path)) return mocks.nav
    if (/^\/api\/dd\/subjects\/\d+$/.test(path)) return mocks.detail
    return { ok: true, item_id: 5 }
  }
  return { ApiError, api: vi.fn(handle), apiBlob: vi.fn(), apiUpload: vi.fn(async (path: string, form: FormData) => handle(path, { method: 'POST', body: form })) }
})

const subject = (over: Record<string, unknown>) => ({
  id: 1, kind: 'manager', name: '某某资本', instrument_id: null, parent_id: null, benchmark: null, note: null,
  nav_columns: null, last_report_at: null, ...over,
})
const status = { state: 'idle', report_id: null, progress: null, message: null }

function renderPage(subjectId?: number) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <QueryClientProvider client={qc}>
        <DdPage subjectId={subjectId} />
      </QueryClientProvider>
    </ConfigProvider>,
  )
}

beforeEach(() => {
  mocks.calls = []
  mocks.deleteError = null
  mocks.nav = null
  mocks.subjects = [
    subject({ id: 1, kind: 'manager', name: '某某资本' }),
    subject({ id: 2, kind: 'product', name: '某某一号', parent_id: 1, benchmark: '沪深300', last_report_at: '2026-11-10T09:30:00' }),
    subject({ id: 3, kind: 'public', name: '易方达蓝筹', instrument_id: 7, benchmark: '沪深300' }),
  ]
  mocks.detail = { subject: mocks.subjects[1], children: [], materials: [], reports: [], status }
})

test('renders public and private groups with products nested', async () => {
  renderPage()
  expect(await screen.findByText('某某资本')).toBeInTheDocument()
  expect(screen.getByText('公募基金')).toBeInTheDocument()
  expect(screen.getByText('私募')).toBeInTheDocument()
  expect(screen.getByText('易方达蓝筹')).toBeInTheDocument()
  const product = screen.getByText('某某一号')
  // 产品缩进显示（比管理人多一层 padding）
  expect((product.closest('div[style*="padding-left"]') as HTMLElement).style.paddingLeft).toBe('16px')
  expect(screen.getByText(/最近报告 2026-11-10 09:30/)).toBeInTheDocument()
  expect(screen.getAllByText('尚未生成')).toHaveLength(2)
})

test('creates a product under a manager with default benchmark 沪深300', async () => {
  renderPage()
  await userEvent.click(await screen.findByRole('button', { name: '添加产品 某某资本' }))
  const dialog = await screen.findByRole('dialog')
  await userEvent.type(within(dialog).getByLabelText('名称'), '某某二号')
  await userEvent.click(within(dialog).getByRole('button', { name: /创\s*建/ }))
  await waitFor(() => expect(mocks.calls.find((c) => c.method === 'POST' && c.path === '/api/dd/subjects')).toBeTruthy())
  const post = mocks.calls.find((c) => c.method === 'POST' && c.path === '/api/dd/subjects')!
  expect(post.body).toMatchObject({ kind: 'product', name: '某某二号', parent_id: 1, benchmark: '沪深300' })
})

test('delete manager with products shows the server reason', async () => {
  mocks.deleteError = '请先删除或移走名下的产品'
  renderPage()
  await userEvent.click(await screen.findByRole('button', { name: '删除 某某资本' }))
  await userEvent.click(await screen.findByRole('button', { name: '确定删除' }))
  expect(await screen.findByText('请先删除或移走名下的产品')).toBeInTheDocument()
  expect(mocks.calls.some((c) => c.method === 'DELETE' && c.path === '/api/dd/subjects/1')).toBe(true)
})

test('uploads NAV table with dd_role nav', async () => {
  renderPage(2)
  await screen.findByRole('button', { name: '上传净值表' })
  const file = new File(['日期,净值\n2026-01-01,1.0'], 'nav.csv', { type: 'text/csv' })
  await userEvent.upload(screen.getByLabelText('选择净值表文件'), file)
  await waitFor(() => expect(mocks.calls.some((c) => c.path === '/api/library/files')).toBe(true))
  const form = mocks.calls.find((c) => c.path === '/api/library/files')!.body as FormData
  expect(form.get('dd_role')).toBe('nav')
  expect(form.get('dd_subject_id')).toBe('2')
})

test('shows column picker when NAV table is not detected', async () => {
  mocks.detail = {
    subject: mocks.subjects[1], children: [], reports: [], status,
    materials: [{ id: 5, title: '净值.xlsx', dd_role: 'nav', dd_subject_id: 2, status: 'indexed', added_at: '2026-11-10T09:00:00' }],
  }
  mocks.nav = { item_id: 5, rows: [['', '', ''], ['交易日', '', '累计净值'], ['2026-01-01', 'x', '1.02']], detected: null, saved: null }
  renderPage(2)
  expect(await screen.findByText('请指定净值表的列')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /保\s*存/ })).toBeDisabled()
  await userEvent.click(screen.getByLabelText('标题行'))
  await userEvent.click(await screen.findByText('第 2 行'))
  await userEvent.click(screen.getByLabelText('日期列'))
  await userEvent.click(await screen.findByTitle('交易日'))
  await userEvent.click(screen.getByLabelText('净值列'))
  await userEvent.click((await screen.findAllByTitle('累计净值')).at(-1)!)
  await userEvent.click(screen.getByRole('button', { name: /保\s*存/ }))
  await waitFor(() => expect(mocks.calls.some((c) => c.method === 'PUT')).toBe(true))
  expect(mocks.calls.find((c) => c.method === 'PUT')!.body).toEqual({ item_id: 5, header_row: 1, date: 0, value: 2 })
})
