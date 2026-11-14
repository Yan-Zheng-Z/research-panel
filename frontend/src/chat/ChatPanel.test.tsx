import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, test, vi } from 'vitest'
import { ChatPanel } from './ChatPanel'
import { askStream, type StreamEvent } from './stream'
import { api, apiBlob, apiUpload } from '../api/client'
import type { Instrument } from '../api/types'

const mocks = vi.hoisted(() => ({
  calls: [] as { method: string; path: string; body?: unknown }[],
  conversations: [] as Record<string, unknown>[],
  messages: [] as Record<string, unknown>[],
  unverified: [] as { start: number; end: number; raw: string }[],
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
  const handle = async (path: string, init?: { method?: string; body?: string }) => {
    const method = init?.method ?? 'GET'
    mocks.calls.push({ method, path, body: init?.body ? JSON.parse(init.body) : undefined })
    const p = path.split('?')[0]
    if (p === '/api/chat/conversations' && method === 'GET') return mocks.conversations
    if (p === '/api/chat/conversations' && method === 'POST') {
      const c = { id: 1, instrument_id: null, title: '新对话', context: { instrument_data: true, library: true, briefing: false, instruments: [], items: [], archive: [] } }
      mocks.conversations.push(c)
      return c
    }
    if (/\/api\/chat\/conversations\/\d+\/messages$/.test(p)) return mocks.messages
    if (/\/check$/.test(p)) return { unverified: mocks.unverified }
    if (p === '/api/watchlist') return [{ id: 7, kind: 'stock', code: '600519', name: '茅台', exchange: 'SH', note: '', added_at: '' }]
    if (p === '/api/positions') return []
    if (p === '/api/library/items') return { items: [] }
    if (p === '/api/library/archive') return []
    return { ok: true }
  }
  return { ApiError, api: vi.fn(handle), apiBlob: vi.fn(), apiUpload: vi.fn(async (path: string) => handle(path, { method: 'POST' })) }
})

vi.mock('./stream', () => ({ askStream: vi.fn() }))

const maotai: Instrument = { id: 7, kind: 'stock', code: '600519', name: '茅台', exchange: 'SH' }
const ctx = { instrument_data: true, library: true, briefing: false, instruments: [], items: [], archive: [] }
const conv = (over: Record<string, unknown> = {}) => ({ id: 1, instrument_id: 7, title: '对话一', context: ctx, ...over })

function renderPanel(instrument: Instrument | null = maotai) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <ChatPanel instrument={instrument} />
    </QueryClientProvider>,
  )
}

const assistant = (over: Record<string, unknown> = {}) => ({
  id: 12, conversation_id: 1, role: 'assistant', content: '营收为 100 亿元 [1]。', deleted_count: 0, prompt_tokens: null, completion_tokens: null,
  edited: false, excluded: false, created_at: '',
  sources: { sources: [{ id: 1, kind: 'library', title: '年报', time: '2026-10-01', url: null, cited: true, ocr: false, item_id: 5, page: 3 }], omitted: 0 },
  ...over,
})

async function ask(text: string) {
  await userEvent.type(screen.getByPlaceholderText('向 AI 提问'), text)
  await userEvent.click(screen.getByRole('button', { name: '发送' }))
}

beforeEach(() => {
  mocks.calls.length = 0
  mocks.conversations = [conv()]
  mocks.messages = []
  mocks.unverified = []
  vi.mocked(askStream).mockReset()
  vi.mocked(apiBlob).mockReset()
  vi.mocked(apiUpload).mockClear()
})

test('无标的时显示综合工作区', async () => {
  mocks.conversations = []
  renderPanel(null)
  expect(await screen.findByText('综合工作区')).toBeInTheDocument()
  expect(screen.queryByText(/当前标的/)).toBeNull()
  await waitFor(() => expect(mocks.calls.some((c) => c.path === '/api/chat/conversations?general=1')).toBe(true))
})

test('有标的时显示当前标的并按标的取对话', async () => {
  renderPanel()
  expect(await screen.findByText('当前标的：茅台')).toBeInTheDocument()
  await waitFor(() => expect(mocks.calls.some((c) => c.path === '/api/chat/conversations?instrument_id=7')).toBe(true))
})

test('综合工作区可选标的', async () => {
  mocks.conversations = [conv({ instrument_id: null })]
  renderPanel(null)
  const picker = await screen.findByRole('combobox', { name: '纳入标的' })
  await userEvent.click(picker)
  await userEvent.click(await screen.findByText('茅台 600519'))
  await waitFor(() => {
    const patch = mocks.calls.find((c) => c.method === 'PATCH')
    expect(patch?.path).toBe('/api/chat/conversations/1')
    expect(patch?.body).toEqual({ context: { instruments: [7] } })
  })
})

test('流式显示并在 done 后显示删除数和 token', async () => {
  let finish!: () => void
  vi.mocked(askStream).mockImplementation(async (_cid: number, _q: string, onEvent: (e: StreamEvent) => void) => {
    onEvent({ type: 'delta', text: '营收为 ' })
    onEvent({ type: 'delta', text: '一百亿' })
    await new Promise<void>((r) => (finish = r))
    mocks.messages = [
      { id: 11, conversation_id: 1, role: 'user', content: '营收多少', deleted_count: 0, edited: false, excluded: false, sources: null },
      assistant({ deleted_count: 2, prompt_tokens: 1200, completion_tokens: 80, sources: { sources: [], omitted: 3 }, content: '营收为 100 亿元。' }),
    ]
    onEvent({ type: 'done', message_id: 12, text: '营收为 100 亿元。', deleted: 2, omitted: 3, citations: [], prompt_tokens: 1200, completion_tokens: 80, cached: false })
  })
  renderPanel()
  await screen.findByText('当前标的：茅台')
  await ask('营收多少')
  expect(await screen.findByText('营收为 一百亿')).toBeInTheDocument()
  finish()
  expect(await screen.findByText('营收为 100 亿元。')).toBeInTheDocument()
  expect(screen.getByText(/已删除 2 个未核实数字/)).toBeInTheDocument()
  expect(screen.getByText(/输入 1200/)).toBeInTheDocument()
  expect(screen.getByText(/另有 3 条资料因篇幅未送给模型/)).toBeInTheDocument()
})

test('reset 清空当前回答', async () => {
  let finish!: () => void
  vi.mocked(askStream).mockImplementation(async (_c: number, _q: string, onEvent: (e: StreamEvent) => void) => {
    onEvent({ type: 'delta', text: '草稿内容' })
    onEvent({ type: 'reset' })
    onEvent({ type: 'delta', text: '重新回答' })
    await new Promise<void>((r) => (finish = r))
  })
  renderPanel()
  await screen.findByText('当前标的：茅台')
  await ask('问')
  expect(await screen.findByText('重新回答')).toBeInTheDocument()
  expect(screen.queryByText(/草稿内容/)).toBeNull()
  finish()
})

test('错误事件以警告样式显示', async () => {
  vi.mocked(askStream).mockImplementation(async (_c: number, _q: string, onEvent: (e: StreamEvent) => void) => {
    onEvent({ type: 'error', message: '今日额度已用完' })
  })
  renderPanel()
  await screen.findByText('当前标的：茅台')
  await ask('问')
  const alert = await screen.findByText('今日额度已用完')
  expect(alert.closest('.ant-alert-warning')).not.toBeNull()
})

test('点击出处打开原文', async () => {
  mocks.messages = [assistant()]
  URL.createObjectURL = vi.fn(() => 'blob:x/1')
  URL.revokeObjectURL = vi.fn()
  vi.mocked(apiBlob).mockResolvedValue(new Blob(['%PDF'], { type: 'application/pdf' }))
  renderPanel()
  await userEvent.click(await screen.findByRole('button', { name: '出处 1' }))
  await waitFor(() => expect(apiBlob).toHaveBeenCalledWith('/api/library/items/5/original'))
  expect((await screen.findByTitle('原文')).getAttribute('src')).toBe('blob:x/1#page=3')
})

test('OCR 出处标 OCR，没有原文的出处显示标题和网址', async () => {
  mocks.messages = [
    assistant({
      content: '见 [1] 与 [2]。',
      sources: {
        sources: [
          { id: 1, kind: 'library', title: '扫描件', time: null, url: null, cited: true, ocr: true, item_id: 5, page: 1 },
          { id: 2, kind: 'news', title: '某新闻', time: '2026-10-02', url: 'https://example.com/n', cited: true, ocr: false, item_id: null },
        ],
        omitted: 0,
      },
    }),
  ]
  renderPanel()
  expect(await screen.findByText('OCR')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '出处 2' }))
  expect(await screen.findByText('https://example.com/n')).toBeInTheDocument()
  expect(apiBlob).not.toHaveBeenCalled()
})

test('编辑后未核实数字标红需确认', async () => {
  mocks.messages = [assistant()]
  mocks.unverified = [{ start: 4, end: 9, raw: '999 亿' }]
  renderPanel()
  await userEvent.click(await screen.findByRole('button', { name: '编辑' }))
  const box = screen.getByRole('textbox', { name: '编辑回答' })
  await userEvent.clear(box)
  await userEvent.type(box, '营收为 999 亿元')
  await userEvent.click(screen.getByRole('button', { name: '保存修改' }))
  const mark = await screen.findByTestId('unverified-mark')
  expect(mark).toHaveTextContent('999 亿')
  expect(mark.style.textDecoration).toContain('underline')
  expect(screen.getByText(/有 1 个数字没有出处/)).toBeInTheDocument()
  expect(mocks.calls.some((c) => c.method === 'PUT')).toBe(false)
  const check = mocks.calls.find((c) => c.path.endsWith('/check'))
  expect(check?.body).toEqual({ content: '营收为 999 亿元' })
  await userEvent.click(screen.getByRole('button', { name: '确认并继续' }))
  await waitFor(() => expect(mocks.calls.some((c) => c.method === 'PUT' && c.path === '/api/chat/messages/12')).toBe(true))
})

test('保存到笔记：无未核实数字时直接保存', async () => {
  mocks.messages = [assistant()]
  renderPanel()
  await userEvent.click(await screen.findByRole('button', { name: '保存到笔记' }))
  await waitFor(() => {
    const c = mocks.calls.find((x) => x.path === '/api/chat/messages/12/save-note')
    expect(c?.body).toEqual({ confirm_user_numbers: false })
  })
})

test('综合对话没有保存到笔记', async () => {
  mocks.conversations = [conv({ instrument_id: null })]
  mocks.messages = [assistant()]
  renderPanel(null)
  await screen.findByRole('button', { name: '存入资料库' })
  expect(screen.queryByRole('button', { name: '保存到笔记' })).toBeNull()
})

test('导出：没有桥接时输入路径，文件已存在需确认覆盖', async () => {
  mocks.messages = [assistant()]
  const { ApiError } = await import('../api/client')
  let n = 0
  const base = vi.mocked(api).getMockImplementation()!
  vi.mocked(api).mockImplementation(async (path: string, init?: RequestInit) => {
    if (path.endsWith('/export') && n++ === 0) {
      mocks.calls.push({ method: 'POST', path, body: JSON.parse(init!.body as string) })
      throw new ApiError(409, '文件已存在，确认后覆盖', 'dest')
    }
    return base(path, init)
  })
  renderPanel()
  await userEvent.click(await screen.findByRole('button', { name: '导出 Word' }))
  await userEvent.type(screen.getByRole('textbox', { name: '保存位置' }), 'C:\\out\\a.docx')
  await userEvent.click(screen.getByRole('button', { name: '导出' }))
  expect(await screen.findByText('文件已存在，确认后覆盖')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '确认并继续' }))
  await waitFor(() => {
    const exports = mocks.calls.filter((c) => c.path.endsWith('/export'))
    expect(exports).toHaveLength(2)
    expect(exports[1].body).toEqual({ format: 'docx', dest: 'C:\\out\\a.docx', confirm_user_numbers: false, overwrite: true })
  })
  vi.mocked(api).mockImplementation(base)
})

test('导出：在保存位置里按回车等同点导出，只调用一次', async () => {
  mocks.messages = [assistant()]
  renderPanel()
  await userEvent.click(await screen.findByRole('button', { name: '导出 Word' }))
  await userEvent.type(screen.getByRole('textbox', { name: '保存位置' }), 'C:\\out\\b.docx{Enter}')
  await waitFor(() => expect(mocks.calls.filter((c) => c.path.endsWith('/export'))).toHaveLength(1))
  expect(mocks.calls.filter((c) => c.path.endsWith('/export'))[0].body).toMatchObject({ format: 'docx', dest: 'C:\\out\\b.docx' })
  expect(screen.queryByRole('textbox', { name: '保存位置' })).toBeNull()
})

test('导出：保存位置为空时按回车不导出', async () => {
  mocks.messages = [assistant()]
  renderPanel()
  await userEvent.click(await screen.findByRole('button', { name: '导出 Word' }))
  await userEvent.type(screen.getByRole('textbox', { name: '保存位置' }), '   {Enter}')
  expect(screen.getByRole('textbox', { name: '保存位置' })).toBeInTheDocument()
  expect(mocks.calls.filter((c) => c.path.endsWith('/export'))).toHaveLength(0)
})

test('拖入文件上传并加入对话', async () => {
  renderPanel()
  const side = await screen.findByTestId('chat-panel')
  await screen.findByText('当前标的：茅台')
  const file = new File(['x'], '年报.pdf', { type: 'application/pdf' })
  fireEvent.drop(side, { dataTransfer: { files: [file] } })
  await waitFor(() => expect(apiUpload).toHaveBeenCalledTimes(1))
  expect(vi.mocked(apiUpload).mock.calls[0][0]).toBe('/api/chat/conversations/1/upload')
  await waitFor(() => expect(mocks.calls.filter((c) => c.path === '/api/chat/conversations?instrument_id=7').length).toBeGreaterThan(1))
})

test('加入资料：从资料库列表里加入', async () => {
  const base = vi.mocked(api).getMockImplementation()!
  vi.mocked(api).mockImplementation(async (path: string, init?: RequestInit) => {
    if (path.split('?')[0] === '/api/library/items') {
      mocks.calls.push({ method: 'GET', path })
      return { items: [{ id: 5, title: '年报.pdf', kind: 'upload', status: 'indexed', doc_date: null, added_at: '2026-10-01' }] }
    }
    return base(path, init)
  })
  renderPanel()
  await userEvent.click(await screen.findByRole('button', { name: '加入资料' }))
  const dlg = await screen.findByRole('dialog')
  await userEvent.click(await within(dlg).findByRole('button', { name: '加入 年报.pdf' }))
  await waitFor(() => {
    const patch = mocks.calls.find((c) => c.method === 'PATCH')
    expect(patch?.body).toEqual({ context: { items: [5] } })
  })
  vi.mocked(api).mockImplementation(base)
})

test('流式回答只显示在它所属的对话里', async () => {
  mocks.conversations = [conv({ id: 1, title: '对话一' }), conv({ id: 2, title: '对话二' })]
  let finish!: () => void
  vi.mocked(askStream).mockImplementation(async (_c: number, _q: string, onEvent: (e: StreamEvent) => void) => {
    onEvent({ type: 'delta', text: '半截回答' })
    await new Promise<void>((r) => (finish = r))
  })
  renderPanel()
  await screen.findByText('当前标的：茅台')
  await ask('问题甲')
  expect(await screen.findByText('半截回答')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('combobox', { name: '对话' }))
  await userEvent.click(await screen.findByTitle('对话二'))
  await waitFor(() => expect(screen.queryByText('半截回答')).toBeNull())
  expect(screen.queryByText('问题甲')).toBeNull()
  await userEvent.click(screen.getByRole('combobox', { name: '对话' }))
  await userEvent.click(await screen.findByTitle('对话一'))
  expect(await screen.findByText('半截回答')).toBeInTheDocument()
  finish()
})

test('输入法组字时按回车不发送', async () => {
  renderPanel()
  await screen.findByText('当前标的：茅台')
  const box = screen.getByPlaceholderText('向 AI 提问')
  await userEvent.type(box, '你好')
  fireEvent.keyDown(box, { key: 'Enter', code: 'Enter', keyCode: 229, isComposing: true })
  expect(askStream).not.toHaveBeenCalled()
  fireEvent.keyDown(box, { key: 'Enter', code: 'Enter', keyCode: 13 })
  await waitFor(() => expect(askStream).toHaveBeenCalledTimes(1))
})

test('上下文开关文案', async () => {
  renderPanel()
  expect(await screen.findByRole('switch', { name: '档案数据' })).toBeInTheDocument()
  expect(screen.getByRole('switch', { name: '资料库检索' })).toBeInTheDocument()
  expect(screen.getByRole('switch', { name: '今日晨报' })).toBeInTheDocument()
})

test('done 事件带的提醒以警告样式显示（如向量模型缺失）', async () => {
  vi.mocked(askStream).mockImplementation(async (_c: number, _q: string, onEvent: (e: StreamEvent) => void) => {
    onEvent({ type: 'done', message_id: 12, text: '好的。', deleted: 0, omitted: 0, citations: [], prompt_tokens: 1, completion_tokens: 1, warnings: ['向量模型文件缺失，本次未检索资料库'] })
  })
  renderPanel()
  await screen.findByText('当前标的：茅台')
  await ask('问')
  const alert = await screen.findByText('向量模型文件缺失，本次未检索资料库')
  expect(alert.closest('.ant-alert-warning')).not.toBeNull()
})
