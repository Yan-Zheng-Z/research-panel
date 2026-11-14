import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider } from 'antd'
import { beforeEach, expect, test, vi } from 'vitest'
import { LibraryPage } from './LibraryPage'
import { apiBlob } from '../api/client'

const mocks = vi.hoisted(() => ({
  calls: [] as string[],
  items: [] as Record<string, unknown>[],
  status: [] as Record<string, unknown>[],
  search: { facts: [], chunks: [] } as Record<string, unknown>,
}))

vi.mock('../api/client', () => {
  class ApiError extends Error {
    status: number
    constructor(status: number, message: string) {
      super(message)
      this.status = status
    }
  }
  const idle = { state: 'idle', queue: 0, current: null, done: 0, failed: 0 }
  const handle = async (path: string, init?: { method?: string }) => {
    mocks.calls.push(`${init?.method ?? 'GET'} ${path}`)
    const p = path.split('?')[0]
    if (p === '/api/library/status') return mocks.status.length > 1 ? mocks.status.shift() : (mocks.status[0] ?? idle)
    if (p === '/api/library/items') return { items: mocks.items }
    if (p === '/api/library/search') return mocks.search
    if (p === '/api/watchlist') return [{ id: 7, kind: 'stock', code: '600519', name: '茅台', exchange: 'SH', note: '', added_at: '' }]
    if (p === '/api/positions') return []
    if (p === '/api/dd/subjects') return [{ id: 3, kind: 'public', name: '某某基金' }]
    return { ok: true }
  }
  return { ApiError, api: vi.fn(handle), apiBlob: vi.fn(), apiUpload: vi.fn(async (path: string) => handle(path, { method: 'POST' })) }
})

const item = (over: Record<string, unknown> = {}) => ({
  id: 1, kind: 'upload', title: '年报.pdf', instrument_id: null, industry: null, doc_date: '2026-10-01',
  source_url: null, origin: 'raw', origin_ref: 'x', ext: 'pdf', size: 10, status: 'indexed', error: null,
  ai_generated: 0, added_at: '2026-10-01T10:00:00', indexed_at: null, ...over,
})

function renderPage(onOpenArchive?: (i: unknown, t: string) => void) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <QueryClientProvider client={qc}>
        <LibraryPage pollMs={20} onOpenArchive={onOpenArchive} />
      </QueryClientProvider>
    </ConfigProvider>,
  )
}
const statusCalls = () => mocks.calls.filter((c) => c === 'GET /api/library/status').length

beforeEach(() => {
  mocks.calls = []
  mocks.items = [item()]
  mocks.status = []
  mocks.search = { facts: [], chunks: [] }
})

test('上传后显示入库进度并在完成后停止轮询', async () => {
  // 上传前空闲；上传后的刷新看到 running，之后恢复空闲
  const idle = { state: 'idle', queue: 0, current: null, done: 0, failed: 0 }
  const running = { state: 'running', queue: 2, current: 1, done: 1, failed: 0 }
  mocks.status = [idle]
  renderPage()
  await screen.findByText('年报.pdf')
  mocks.status = [running, running, idle]
  const file = new File(['%PDF-1.4'], 'a.pdf', { type: 'application/pdf' })
  await userEvent.upload(screen.getByLabelText('选择文件'), file)
  expect(await screen.findByText(/入库中/)).toBeInTheDocument()
  expect(mocks.calls).toContain('POST /api/library/files')
  await waitFor(() => expect(screen.queryByText(/入库中/)).toBeNull())
  const n = statusCalls()
  await new Promise((r) => setTimeout(r, 150))
  expect(statusCalls()).toBe(n)
})

test('检索结果显示 OCR 标签和页码', async () => {
  mocks.search = {
    facts: [],
    chunks: [{ chunk_id: 9, item_id: 1, title: '年报.pdf', header: 'h', body: '公司营业收入同比增长百分之十', page: 3, kind: 'upload', doc_date: '2026-10-01', ocr: true, score: 0.1 }],
  }
  renderPage()
  await userEvent.type(await screen.findByPlaceholderText('搜索资料库'), '营业收入{Enter}')
  expect(await screen.findByText('OCR')).toBeInTheDocument()
  expect(screen.getByText('第 3 页')).toBeInTheDocument()
  expect(document.querySelector('mark')?.textContent).toBe('营业收入')
})

test('解析失败可重试', async () => {
  mocks.items = [item({ id: 5, title: '坏文件.pdf', status: 'failed', error: '无法解析' })]
  renderPage()
  expect(await screen.findByText('解析失败')).toBeInTheDocument()
  expect(screen.getByText('无法解析')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '重试' }))
  await waitFor(() => expect(mocks.calls).toContain('POST /api/library/items/5/retry'))
})

test('删除需确认', async () => {
  renderPage()
  await userEvent.click(await screen.findByRole('button', { name: '删除' }))
  expect(mocks.calls).not.toContain('DELETE /api/library/items/1')
  await userEvent.click(await screen.findByRole('button', { name: '确定删除' }))
  await waitFor(() => expect(mocks.calls).toContain('DELETE /api/library/items/1'))
})

test('正在处理的条目显示解析中', async () => {
  mocks.items = [item({ id: 2, title: '处理中.pdf', status: 'pending' })]
  mocks.status = [{ state: 'running', queue: 0, current: 2, done: 0, failed: 0 }]
  renderPage()
  expect(await screen.findByText('解析中')).toBeInTheDocument()
})

test('新闻条目的原文跳到档案对应标签', async () => {
  mocks.items = [item({ id: 8, title: '茅台新闻', kind: 'news', origin: 'dataset', instrument_id: 7 })]
  vi.mocked(apiBlob).mockResolvedValue(new Blob([JSON.stringify({ redirect: { module: 'archive', instrument_id: 7, tab: 'news' } })], { type: 'application/json' }))
  const open = vi.fn()
  renderPage(open)
  await userEvent.click(await screen.findByText('茅台新闻'))
  await waitFor(() => expect(open).toHaveBeenCalledWith(expect.objectContaining({ id: 7, name: '茅台' }), '新闻公告'))
})

test('网页原文在带沙箱的 iframe 里显示', async () => {
  URL.createObjectURL = vi.fn(() => 'blob:x/1')
  URL.revokeObjectURL = vi.fn()
  mocks.items = [item({ id: 3, title: '网页一', kind: 'url', ext: 'html' })]
  vi.mocked(apiBlob).mockResolvedValue(new Blob(['<p>x</p>'], { type: 'text/html' }))
  renderPage()
  await userEvent.click(await screen.findByText('网页一'))
  const frame = await screen.findByTitle('原文')
  expect(frame.getAttribute('sandbox')).toBe('')
})

test('PDF 原文不加沙箱并跳到页码，带下载兜底', async () => {
  URL.createObjectURL = vi.fn(() => 'blob:x/2')
  URL.revokeObjectURL = vi.fn()
  mocks.search = {
    facts: [],
    chunks: [{ chunk_id: 9, item_id: 1, title: '年报.pdf', header: 'h', body: '营业收入增长', page: 3, kind: 'upload', doc_date: null, ocr: false, score: 0.1 }],
  }
  vi.mocked(apiBlob).mockResolvedValue(new Blob(['%PDF'], { type: 'application/pdf' }))
  renderPage()
  await userEvent.type(await screen.findByPlaceholderText('搜索资料库'), '营业收入{Enter}')
  await userEvent.click(await screen.findByText('年报.pdf', { selector: 'a' }))
  const frame = await screen.findByTitle('原文')
  expect(frame.hasAttribute('sandbox')).toBe(false)
  expect(frame.getAttribute('src')).toMatch(/#page=3$/)
  expect(screen.getByRole('link', { name: '下载原文' })).toBeInTheDocument()
})

test('入库进行中每完成一份就刷新列表', async () => {
  const run = (done: number) => ({ state: 'running', queue: 2, current: 1, done, failed: 0 })
  mocks.status = [run(0), run(1), run(2)]
  renderPage()
  await screen.findByText('年报.pdf')
  await waitFor(() => expect(mocks.calls.filter((c) => c.startsWith('GET /api/library/items?')).length).toBeGreaterThanOrEqual(3))
})

test('library filters by dd subject', async () => {
  renderPage()
  await screen.findByText('年报.pdf')
  await userEvent.click(screen.getByLabelText('尽调对象'))
  await userEvent.click(await screen.findByText('某某基金'))
  await waitFor(() => expect(mocks.calls.some((c) => c.startsWith('GET /api/library/items') && c.includes('dd_subject_id=3'))).toBe(true))
  await userEvent.type(screen.getByPlaceholderText('搜索资料库'), '营业收入{Enter}')
  await waitFor(() => expect(mocks.calls.some((c) => c.startsWith('GET /api/library/search') && c.includes('dd_subject_id=3'))).toBe(true))
})
