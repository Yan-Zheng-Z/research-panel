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
  nav404: false,
  details: {} as Record<number, Record<string, unknown>>,
  deleteError: null as string | null,
  uploadResult: null as Record<string, unknown> | null,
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
    if (/\/nav-preview$/.test(path)) {
      if (mocks.nav404) throw new ApiError(404, '尚未上传净值表')
      return mocks.nav
    }
    if (/^\/api\/dd\/subjects\/\d+$/.test(path)) return mocks.details[Number(path.split('/').pop())] ?? mocks.detail
    if (path === '/api/library/files' && mocks.uploadResult) return mocks.uploadResult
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
  mocks.uploadResult = null
  mocks.nav = null
  mocks.nav404 = false
  mocks.details = {}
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

const navMaterial = { id: 5, title: '净值.xlsx', dd_role: 'nav', dd_subject_id: 2, status: 'indexed', added_at: '2026-11-10T09:00:00' }
const undetected = { item_id: 5, rows: [['日期', '净值'], ['2026-01-01', '1.0']], detected: null, saved: null }

test('missing NAV table (404) stays silent', async () => {
  mocks.nav404 = true
  mocks.detail = { subject: mocks.subjects[1], children: [], reports: [], status, materials: [navMaterial] }
  renderPage(2)
  await screen.findByRole('button', { name: '上传净值表' })
  await waitFor(() => expect(mocks.calls.some((c) => c.path.endsWith('/nav-preview'))).toBe(true))
  expect(screen.queryByText('尚未上传净值表')).toBeNull()
  expect(screen.queryByText('请指定净值表的列')).toBeNull()
})

test.each([
  ['detected', { detected: { header_row: 0, date: 0, value: 1 }, saved: null }],
  ['saved', { detected: null, saved: { item_id: 5, header_row: 0, date: 0, value: 1 } }],
])('picker hidden when %s is set', async (_n, extra) => {
  mocks.detail = { subject: mocks.subjects[1], children: [], reports: [], status, materials: [navMaterial] }
  mocks.nav = { ...undetected, ...extra }
  renderPage(2)
  await screen.findByRole('button', { name: '上传净值表' })
  await waitFor(() => expect(mocks.calls.some((c) => c.path.endsWith('/nav-preview'))).toBe(true))
  expect(screen.queryByText('请指定净值表的列')).toBeNull()
})

test('column choices and url draft reset when another subject is selected', async () => {
  mocks.subjects.push(subject({ id: 4, kind: 'product', name: '某某三号', parent_id: 1, benchmark: '沪深300' }))
  mocks.details = {
    2: { subject: mocks.subjects[1], children: [], reports: [], status, materials: [navMaterial] },
    4: { subject: mocks.subjects[3], children: [], reports: [], status, materials: [{ ...navMaterial, id: 6, dd_subject_id: 4 }] },
  }
  mocks.nav = undetected
  renderPage(2)
  await screen.findByText('请指定净值表的列')
  await userEvent.click(screen.getByLabelText('日期列'))
  await userEvent.click((await screen.findAllByTitle('日期')).at(-1)!)
  await waitFor(() => expect(screen.getByLabelText('日期列').closest('.ant-select')!.textContent).toBe('日期'))
  await userEvent.click(screen.getByRole('button', { name: '贴网址' }))
  await userEvent.type(await screen.findByLabelText('网址'), 'https://x.cn')
  await userEvent.keyboard('{Escape}')
  mocks.nav = { ...undetected, item_id: 6 }
  await userEvent.click(screen.getByText('某某三号'))
  await screen.findByRole('heading', { name: /某某三号/ })
  await waitFor(() => expect(screen.getByLabelText('日期列').closest('.ant-select')!.textContent).toBe('日期列'))
  await userEvent.click(screen.getByRole('button', { name: '贴网址' }))
  expect(await screen.findByLabelText('网址')).toHaveValue('')
})

test('public subject sends instrument_id with upload and url', async () => {
  mocks.detail = { subject: mocks.subjects[2], children: [], materials: [], reports: [], status }
  renderPage(3)
  await screen.findByRole('button', { name: '上传资料' })
  await userEvent.upload(screen.getByLabelText('选择资料文件'), new File(['x'], 'a.pdf', { type: 'application/pdf' }))
  await waitFor(() => expect(mocks.calls.some((c) => c.path === '/api/library/files')).toBe(true))
  expect((mocks.calls.find((c) => c.path === '/api/library/files')!.body as FormData).get('instrument_id')).toBe('7')
  await userEvent.click(screen.getByRole('button', { name: '贴网址' }))
  await userEvent.type(await screen.findByLabelText('网址'), 'https://x.cn')
  await userEvent.click(screen.getByRole('button', { name: /加入资料/ }))
  await waitFor(() => expect(mocks.calls.some((c) => c.path === '/api/library/url')).toBe(true))
  expect(mocks.calls.find((c) => c.path === '/api/library/url')!.body).toMatchObject({ instrument_id: 7, dd_subject_id: 3 })
})

test('failed material shows its error', async () => {
  mocks.detail = {
    subject: mocks.subjects[1], children: [], reports: [], status,
    materials: [{ ...navMaterial, id: 8, dd_role: null, status: 'failed', error: '无法识别的文件' }],
  }
  renderPage(2)
  expect(await screen.findByText('无法识别的文件')).toBeInTheDocument()
})

test('column choices reset when the NAV table is replaced', async () => {
  mocks.detail = { subject: mocks.subjects[1], children: [], reports: [], status, materials: [navMaterial] }
  mocks.nav = undetected
  renderPage(2)
  await screen.findByText('请指定净值表的列')
  await userEvent.click(screen.getByLabelText('日期列'))
  await userEvent.click((await screen.findAllByTitle('日期')).at(-1)!)
  await waitFor(() => expect(screen.getByLabelText('日期列').closest('.ant-select')!.textContent).toBe('日期'))
  mocks.nav = { ...undetected, item_id: 6 }
  await userEvent.upload(screen.getByLabelText('选择净值表文件'), new File(['x'], 'nav2.csv', { type: 'text/csv' }))
  await waitFor(() => expect(screen.getByLabelText('日期列').closest('.ant-select')!.textContent).toBe('日期列'))
})

test('detected columns can be re-picked', async () => {
  mocks.detail = { subject: mocks.subjects[1], children: [], reports: [], status, materials: [navMaterial] }
  mocks.nav = { ...undetected, rows: [['日期', '净值', '单位净值'], ['2026-01-01', '1.0', '1.0']], detected: { header_row: 0, date: 0, value: 2, value_name: '单位净值' } }
  renderPage(2)
  await userEvent.click(await screen.findByRole('button', { name: '重新选择列' }))
  expect(await screen.findByText('请指定净值表的列')).toBeInTheDocument()
  await userEvent.click(screen.getByLabelText('净值列'))
  await userEvent.click((await screen.findAllByTitle('净值')).at(-1)!)
  await userEvent.click(screen.getByRole('button', { name: /保\s*存/ }))
  await waitFor(() => expect(mocks.calls.some((c) => c.method === 'PUT')).toBe(true))
  expect(mocks.calls.find((c) => c.method === 'PUT')!.body).toEqual({ item_id: 5, header_row: 0, date: 0, value: 1 })
})

test('re-pick can be cancelled', async () => {
  mocks.detail = { subject: mocks.subjects[1], children: [], reports: [], status, materials: [navMaterial] }
  mocks.nav = { ...undetected, saved: { item_id: 5, header_row: 0, date: 0, value: 1 } }
  renderPage(2)
  await userEvent.click(await screen.findByRole('button', { name: '重新选择列' }))
  await screen.findByText('请指定净值表的列')
  await userEvent.click(screen.getByRole('button', { name: '取消重新选择' }))
  expect(screen.queryByText('请指定净值表的列')).toBeNull()
})

test('upload of a file owned by another subject says so', async () => {
  mocks.uploadResult = { item_id: 5, duplicate: true, linked_elsewhere: true }
  renderPage(2)
  await screen.findByRole('button', { name: '上传净值表' })
  await userEvent.upload(screen.getByLabelText('选择净值表文件'), new File(['x'], 'nav.csv', { type: 'text/csv' }))
  expect(await screen.findByText('nav.csv：已归属其他尽调对象')).toBeInTheDocument()
})
