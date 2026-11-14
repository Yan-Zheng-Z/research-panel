import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider, Modal } from 'antd'
import { beforeEach, expect, test, vi } from 'vitest'
import { DdReportView } from './DdReportView'
import { api, ApiError } from '../api/client'

const mocks = vi.hoisted(() => ({
  calls: [] as { path: string; method: string; body?: Record<string, unknown> }[],
  reports: [] as Record<string, unknown>[],
  record: {} as Record<string, unknown>,
  estimate: { used: 10, estimate: 20, cap: 100, confirm: false },
  statuses: [] as Record<string, unknown>[],
  byId: {} as Record<number, Record<string, unknown>>,
  afterGenerate: null as (() => void) | null,
  conflictOnce: false,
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
  const idle = { state: 'idle', report_id: null, progress: null, message: null }
  const handle = async (path: string, init?: { method?: string; body?: string }) => {
    const method = init?.method ?? 'GET'
    mocks.calls.push({ path, method, body: init?.body ? JSON.parse(init.body) : undefined })
    if (/\/estimate$/.test(path)) return mocks.estimate
    if (/\/generate$/.test(path)) {
      if (mocks.conflictOnce && !init?.body?.includes('true')) {
        mocks.conflictOnce = false
        throw new ApiError(409, '需要确认', 'confirmed')
      }
      mocks.afterGenerate?.()
      return { report_id: 7 }
    }
    if (/\/status$/.test(path)) return mocks.statuses.length > 1 ? mocks.statuses.shift() : (mocks.statuses[0] ?? idle)
    if (/\/export$/.test(path)) return { path: 'x' }
    if (/^\/api\/dd\/reports\/\d+$/.test(path)) return mocks.byId[Number(path.split('/').pop())] ?? mocks.record
    if (/^\/api\/dd\/subjects\/\d+$/.test(path)) return { subject: { id: 1, kind: 'public', name: '某基金' }, children: [], materials: [], reports: mocks.reports, status: idle }
    return { ok: true }
  }
  return { ApiError, api: vi.fn(handle) }
})

const cp = (over: Record<string, unknown>) => ({
  id: 'a1', title: '检查点甲', status: 'grounded', text: '结论甲[1]', checks: [], sources: [1], missing: null,
  reason: null, questions: [], groups: [], consistency: null, ...over,
})
const record = (parts: unknown[], over: Record<string, unknown> = {}) => ({
  id: 3, subject_id: 1, status: 'done', created_at: '2026-11-10T09:30:00', model: 'deepseek-flash', prompt_tokens: 100, completion_tokens: 50,
  sources: [{ id: 1, kind: 'data', title: '基金概况', time: null, text: '', url: null, fields: { 规模: '10亿' } }],
  content: {
    summary: { text: '摘要文字', checks: [] }, summary_error: null, parts,
    checklists: { materials: [], questions: [] },
  },
  error: null, ...over,
})
const row = (id: number, created: string, status = 'done') => ({ id, status, created_at: created, error: null })

function renderView() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <QueryClientProvider client={qc}>
        <DdReportView subjectId={1} />
      </QueryClientProvider>
    </ConfigProvider>,
  )
}

beforeEach(() => {
  Modal.destroyAll() // 静态确认框不在 React 树里，不会被自动清理
  document.querySelectorAll('.ant-modal-root').forEach((n) => n.remove())
  mocks.calls = []
  mocks.reports = [row(3, '2026-11-10T09:30:00')]
  mocks.statuses = []
  mocks.byId = {}
  mocks.afterGenerate = null
  mocks.conflictOnce = false
  mocks.estimate = { used: 10, estimate: 20, cap: 100, confirm: false }
  mocks.record = record([
    {
      key: 'p1', title: '第一部分', error: null,
      checkpoints: [
        cp({}),
        cp({ id: 'a2', title: '检查点乙', status: 'missing', text: null, sources: [], missing: '缺年报', reason: '没有材料' }),
        cp({ id: 'a3', title: '检查点丙', status: 'interview', text: null, sources: [], questions: ['请问某事？'] }),
      ],
    },
  ])
})

test('renders summary first and three neutral status tags', async () => {
  renderView()
  const summary = await screen.findByText('摘要文字')
  const first = await screen.findByText('检查点甲')
  expect(summary.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  const tags = ['有依据', '待补充', '需要访谈'].map((t) => screen.getByText(t).closest('.ant-tag') as HTMLElement)
  expect(tags[0].className).toMatch(/blue/)
  expect(tags[1].className).toMatch(/gold/)
  expect(tags[2].className).toMatch(/purple/)
  for (const t of tags) expect(t.className).not.toMatch(/red|green|error|success/)
  expect(screen.getByText('请问某事？')).toBeInTheDocument()
  expect(screen.getByText('没有材料')).toBeInTheDocument()
  expect(screen.getByText('规模：')).toBeInTheDocument()
})

test('asks for confirmation when estimate says so', async () => {
  mocks.estimate = { used: 60, estimate: 30, cap: 100, confirm: true }
  renderView()
  await userEvent.click(await screen.findByRole('button', { name: /重新生成/ }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByText(/今日已用：60/)).toBeInTheDocument()
  expect(within(dialog).getByText(/本次预计：30/)).toBeInTheDocument()
  expect(within(dialog).getByText(/每日上限：100/)).toBeInTheDocument()
  expect(mocks.calls.some((c) => c.path.endsWith('/generate'))).toBe(false)
  await userEvent.click(within(dialog).getByRole('button', { name: /确认生成/ }))
  await waitFor(() => expect(mocks.calls.find((c) => c.path.endsWith('/generate'))?.body).toEqual({ confirmed: true }))
})

test('submits directly without confirmation when not needed', async () => {
  renderView()
  await userEvent.click(await screen.findByRole('button', { name: /重新生成/ }))
  await waitFor(() => expect(mocks.calls.find((c) => c.path.endsWith('/generate'))?.body).toEqual({ confirmed: false }))
})

test('shows progress while running', async () => {
  mocks.statuses = [{ state: 'running', report_id: 7, progress: '第 2 部分', message: null }]
  renderView()
  expect(await screen.findByText('正在生成：第 2 部分')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /重新生成/ })).toBeDisabled()
  const n = mocks.calls.filter((c) => c.path.endsWith('/status')).length
  await waitFor(() => expect(mocks.calls.filter((c) => c.path.endsWith('/status')).length).toBeGreaterThan(n), { timeout: 3500 })
})

test('failed consistency is folded', async () => {
  mocks.record = record([
    { key: 'p1', title: '第一部分', error: null, checkpoints: [cp({ text: '被折叠的结论', consistency: { consistent: false, reason: '与出处不符' } })] },
  ])
  renderView()
  expect(await screen.findByText('与出处不符')).toBeInTheDocument()
  expect(screen.queryByText('被折叠的结论')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: /复核未通过/ }))
  expect(await screen.findByText(/被折叠的结论/)).toBeInTheDocument()
})

test('checklists at the end', async () => {
  const r = record([{ key: 'p1', title: '第一部分', error: '失败', checkpoints: [cp({})] }])
  ;(r.content as Record<string, unknown>).checklists = {
    materials: [{ checkpoint: 'a1', text: '近三年年报', note: '缺失' }],
    questions: [{ checkpoint: 'a1', text: '请介绍团队' }],
  }
  mocks.record = r
  renderView()
  const mats = await screen.findByText('待补充材料')
  const qs = screen.getByText('访谈问题')
  expect(screen.getByText('近三年年报')).toBeInTheDocument()
  expect(screen.getByText('请介绍团队')).toBeInTheDocument()
  expect(screen.getByText('本部分生成失败，可重新生成')).toBeInTheDocument()
  expect(screen.getAllByText('检查点甲')[0].compareDocumentPosition(mats) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(mats.compareDocumentPosition(qs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
})

test('export asks for overwrite on conflict', async () => {
  const base = vi.mocked(api).getMockImplementation()!
  vi.mocked(api).mockImplementation((async (path: string, init?: { body?: string }) => {
    if (/\/export$/.test(path) && !JSON.parse(init?.body ?? '{}').overwrite) throw new ApiError(409, '文件已存在，确认后覆盖', 'dest')
    return base(path, init as never)
  }) as never)
  renderView()
  await userEvent.click(await screen.findByRole('button', { name: '导出 Word' }))
  await userEvent.type(screen.getByLabelText('保存位置'), 'C:\\a\\r{Enter}')
  await userEvent.click(await screen.findByRole('button', { name: /确认覆盖/ }))
  await waitFor(() => expect(mocks.calls.filter((c) => c.path.endsWith('/export')).at(-1)?.body).toEqual({ format: 'docx', dest: 'C:\\a\\r.docx', overwrite: true }))
  vi.mocked(api).mockImplementation(base)
})

test('double click on generate sends one estimate and one dialog', async () => {
  mocks.estimate = { used: 60, estimate: 30, cap: 100, confirm: true }
  renderView()
  const btn = await screen.findByRole('button', { name: /重新生成/ })
  await userEvent.dblClick(btn)
  await screen.findByRole('dialog')
  expect(mocks.calls.filter((c) => c.path.endsWith('/estimate'))).toHaveLength(1)
  expect(screen.getAllByRole('dialog')).toHaveLength(1)
  expect(screen.getByRole('button', { name: /重新生成/ })).toBeDisabled()
})

test('409 on confirmed re-asks with a dialog and resubmits with confirmed true', async () => {
  mocks.conflictOnce = true
  renderView()
  await userEvent.click(await screen.findByRole('button', { name: /重新生成/ }))
  const dialog = await screen.findByRole('dialog')
  await userEvent.click(within(dialog).getByRole('button', { name: /确认生成/ }))
  await waitFor(() => expect(mocks.calls.filter((c) => c.path.endsWith('/generate')).map((c) => c.body)).toEqual([{ confirmed: false }, { confirmed: true }]))
})

const newRecord = () => record([{ key: 'p1', title: '新部分', error: null, checkpoints: [cp({ id: 'n1', title: '新检查点' })] }], { id: 7, created_at: '2026-11-11T10:00:00' })

test('running to done selects the new report', async () => {
  mocks.statuses = [{ state: 'running', report_id: 7, progress: '第 1 部分', message: null }, { state: 'done', report_id: 7, progress: null, message: null }]
  mocks.byId = { 7: newRecord() }
  renderView()
  await screen.findByText('正在生成：第 1 部分')
  mocks.reports = [row(7, '2026-11-11T10:00:00'), row(3, '2026-11-10T09:30:00')]
  expect(await screen.findByText('新检查点', undefined, { timeout: 5000 })).toBeInTheDocument()
}, 10000)

test('done is picked up for the launched report even if running was never seen', async () => {
  mocks.statuses = [{ state: 'idle', report_id: null, progress: null, message: null }]
  mocks.byId = { 7: newRecord() }
  mocks.afterGenerate = () => {
    mocks.statuses = [{ state: 'done', report_id: 7, progress: null, message: null }]
    mocks.reports = [row(7, '2026-11-11T10:00:00'), row(3, '2026-11-10T09:30:00')]
  }
  renderView()
  await userEvent.click(await screen.findByRole('button', { name: /重新生成/ }))
  expect(await screen.findByText('新检查点')).toBeInTheDocument()
})

test('an interrupted running row is shown as interrupted, not as generating', async () => {
  mocks.reports = [row(3, '2026-11-10T09:30:00', 'running')]
  mocks.record = record([], { status: 'running' })
  mocks.statuses = [{ state: 'error', report_id: 3, progress: null, message: '上次生成被中断' }]
  renderView()
  await waitFor(() => expect(screen.getAllByText(/上次生成被中断/).length).toBeGreaterThanOrEqual(2))
  expect(screen.queryByText('这一版还在生成中。')).toBeNull()
  expect(screen.queryByText(/生成中/)).toBeNull()
})
