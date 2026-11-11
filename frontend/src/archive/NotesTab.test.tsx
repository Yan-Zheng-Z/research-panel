import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Editor } from '@tiptap/react'
import { message } from 'antd'
import { NotesTab, flushPendingNotes } from './NotesTab'
import { apiBlob } from '../api/client'
import type { Instrument } from '../api/types'

const state = vi.hoisted(() => ({
  files: [] as Record<string, unknown>[],
  puts: [] as { path: string; body: string }[],
  posts: [] as string[],
  deletes: [] as string[],
  note: '<p>旧笔记</p>',
  failPut: false,
  putsDone: 0,
}))

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  apiBlob: vi.fn(),
  api: vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    if (path.endsWith('/note')) {
      if (method === 'PUT') {
        state.puts.push({ path, body: String(init?.body) })
        if (state.failPut) throw Object.assign(new Error('磁盘已满'), { status: 500 })
        state.note = JSON.parse(String(init?.body)).html
        await new Promise((r) => setTimeout(r, 20))
        state.putsDone += 1
        return { html: state.note, updated_at: '2026-10-30T10:00:07' }
      }
      return { html: state.note, updated_at: '2026-10-30T09:00:00' }
    }
    if (path.endsWith('/files') && method === 'POST') {
      state.posts.push(path)
      state.files = [
        ...state.files,
        { id: 9, category: 'attachment', title: 'a', filename: 'new.pdf', size: 2048, created_at: '2026-10-30T10:00:00' },
      ]
      return state.files[state.files.length - 1]
    }
    if (path.endsWith('/files')) return { items: state.files }
    if (path.startsWith('/api/files/') && method === 'DELETE') {
      state.deletes.push(path)
      return { ok: true }
    }
    return {}
  }),
}))

const inst: Instrument = { id: 1, kind: 'stock', code: '600519', name: '茅台', exchange: 'SH' }

function mount() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <NotesTab instrument={inst} />
    </QueryClientProvider>,
  )
}

async function loadedEditor(container: HTMLElement): Promise<Editor> {
  await waitFor(() => expect(screen.getByRole('button', { name: /粗\s*体/ })).toBeEnabled())
  const dom = container.querySelector('.ProseMirror') as HTMLElement & { editor: Editor }
  return dom.editor
}

beforeEach(() => {
  state.files = []
  state.puts = []
  state.posts = []
  state.deletes = []
  state.note = '<p>旧笔记</p>'
  state.failPut = false
  state.putsDone = 0
})
afterEach(() => vi.useRealTimers())

it('载入已有笔记且不触发保存', async () => {
  const { container } = mount()
  await loadedEditor(container)
  expect(container.querySelector('.ProseMirror')?.textContent).toContain('旧笔记')
  expect(state.puts).toHaveLength(0)
})

it('编辑后 1 秒自动保存', async () => {
  const { container } = mount()
  const editor = await loadedEditor(container)
  vi.useFakeTimers()
  act(() => {
    editor.commands.insertContent('新增')
  })
  act(() => {
    vi.advanceTimersByTime(900)
  })
  expect(state.puts).toHaveLength(0)
  await act(async () => {
    await vi.advanceTimersByTimeAsync(200)
  })
  expect(state.puts).toHaveLength(1)
  expect(state.puts[0].path).toBe('/api/instruments/1/note')
  expect(JSON.parse(state.puts[0].body).html).toContain('新增')
})

it('切换标的前保存未保存内容', async () => {
  const { container, unmount } = mount()
  const editor = await loadedEditor(container)
  act(() => {
    editor.commands.insertContent('未保存')
  })
  expect(state.puts).toHaveLength(0)
  unmount()
  await waitFor(() => expect(state.puts).toHaveLength(1))
  expect(JSON.parse(state.puts[0].body).html).toContain('未保存')
})

it('上传后列表出现新文件', async () => {
  const { container } = mount()
  await loadedEditor(container)
  const input = container.querySelector('input[type="file"]') as HTMLInputElement
  const file = new File(['x'], 'new.pdf', { type: 'application/pdf' })
  fireEvent.change(input, { target: { files: [file] } })
  expect(await screen.findByText('new.pdf')).toBeInTheDocument()
  expect(state.posts).toEqual(['/api/instruments/1/files'])
})

it('删除需要确认', async () => {
  state.files = [
    { id: 5, category: 'research', title: 'r', filename: 'old.pdf', size: 100, created_at: '2026-10-30T08:00:00' },
  ]
  const { container } = mount()
  await loadedEditor(container)
  expect(await screen.findByText('old.pdf')).toBeInTheDocument()
  expect(screen.getByText('研报')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^删\s*除$/ }))
  expect(state.deletes).toHaveLength(0)
  const confirm = await screen.findByText('确认删除该文件？')
  expect(confirm).toBeInTheDocument()
  const ok = document.querySelector('.ant-popconfirm .ant-btn-primary') as HTMLElement
  fireEvent.click(ok)
  await waitFor(() => expect(state.deletes).toEqual(['/api/files/5']))
})

it('保存后重新挂载显示编辑内容且不会用旧内容覆盖', async () => {
  const first = mount()
  const editor = await loadedEditor(first.container)
  act(() => {
    editor.commands.insertContent('新内容')
  })
  first.unmount()
  await waitFor(() => expect(state.puts).toHaveLength(1))
  const second = mount()
  await loadedEditor(second.container)
  await waitFor(() => expect(second.container.querySelector('.ProseMirror')?.textContent).toContain('新内容'))
  await new Promise((r) => setTimeout(r, 1300))
  expect(state.puts).toHaveLength(1)
})

it('卸载时保存失败会提示', async () => {
  const spy = vi.spyOn(message, 'error').mockImplementation((() => undefined) as never)
  state.failPut = true
  const { container, unmount } = mount()
  const editor = await loadedEditor(container)
  act(() => {
    editor.commands.insertContent('x')
  })
  unmount()
  await waitFor(() => expect(spy).toHaveBeenCalled())
  expect(String(spy.mock.calls[0][0])).toContain('笔记保存失败')
  spy.mockRestore()
})

it('已保存时间取自服务器返回的 updated_at（北京时间）', async () => {
  const { container } = mount()
  const editor = await loadedEditor(container)
  expect(await screen.findByText('已保存 09:00:00')).toBeInTheDocument()
  act(() => {
    editor.commands.insertContent('新')
  })
  await act(async () => {
    await flushPendingNotes()
  })
  expect(await screen.findByText('已保存 10:00:07')).toBeInTheDocument()
})

it('flushPendingNotes 保存未保存内容并等到保存完成', async () => {
  const { container, unmount } = mount()
  const editor = await loadedEditor(container)
  act(() => {
    editor.commands.insertContent('切换前')
  })
  await act(async () => {
    await flushPendingNotes()
  })
  expect(state.puts).toHaveLength(1)
  expect(state.putsDone).toBe(1)
  expect(JSON.parse(state.puts[0].body).html).toContain('切换前')
  unmount() // already saved: unmounting after the switch must not PUT again
  await new Promise((r) => setTimeout(r, 50))
  expect(state.puts).toHaveLength(1)
})

it('flushPendingNotes 在保存失败时拒绝（调用方据此取消切换）', async () => {
  vi.spyOn(message, 'error').mockImplementation((() => undefined) as never)
  state.failPut = true
  const { container } = mount()
  const editor = await loadedEditor(container)
  act(() => {
    editor.commands.insertContent('x')
  })
  let failed = false
  await act(async () => {
    await flushPendingNotes().catch(() => {
      failed = true
    })
  })
  expect(failed).toBe(true)
  vi.restoreAllMocks()
})

it('打开附件在当前窗口下载，不使用 target=_blank', async () => {
  state.files = [
    { id: 5, category: 'attachment', title: 'r', filename: 'a.pdf', size: 100, created_at: '2026-10-30T08:00:00' },
  ]
  vi.mocked(apiBlob).mockResolvedValue(new Blob(['x']))
  const created = vi.fn(() => 'blob:x')
  Object.assign(URL, { createObjectURL: created, revokeObjectURL: vi.fn() })
  const clicks: HTMLAnchorElement[] = []
  const spy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    clicks.push(this)
  })
  const { container } = mount()
  await loadedEditor(container)
  fireEvent.click(await screen.findByRole('button', { name: /^打\s*开$/ }))
  await waitFor(() => expect(clicks).toHaveLength(1))
  expect(clicks[0].download).toBe('a.pdf')
  expect(clicks[0].target).toBe('')
  spy.mockRestore()
})

it('AI 回答段落在编辑保存后保留 data-source 与 data-message 标记', async () => {
  state.note = '<p>我的笔记</p><section data-source="ai" data-message="42"><p>AI 说的话</p></section>'
  const { container, unmount } = mount()
  const editor = await loadedEditor(container)
  expect(container.querySelector('.ProseMirror section[data-source="ai"][data-message="42"]')).not.toBeNull()
  act(() => {
    editor.commands.setTextSelection(1)
    editor.commands.insertContent('新增')
  })
  unmount()
  await waitFor(() => expect(state.puts).toHaveLength(1))
  const html = JSON.parse(state.puts[0].body).html as string
  expect(html).toContain('新增')
  expect(html).toMatch(/<section[^>]*data-source="ai"/)
  expect(html).toMatch(/<section[^>]*data-message="42"/)
  expect(html).toContain('AI 说的话')
})
