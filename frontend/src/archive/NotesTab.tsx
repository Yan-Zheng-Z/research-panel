import { useCallback, useEffect, useRef, useState } from 'react'
import { Button, Popconfirm, Space, Table, Tag, Upload, message } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { EditorContent, Node, mergeAttributes, useEditor } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import { api, apiBlob, ApiError } from '../api/client'
import type { Instrument } from '../api/types'
import { registerEditor, saveChains } from './noteSaves'

export { flushPendingNotes } from './noteSaves'

type Note = { html: string; updated_at: string | null }
type FileItem = {
  id: number
  category: 'attachment' | 'research'
  title: string
  filename: string
  size: number
  created_at: string
}

const SAVE_DELAY = 1000

// 后端 append_ai_note 写入的 AI 回答段落：保留 data-source="ai" 与 data-message，
// 否则编辑器载入时会丢掉标记，下次保存后 AI 文本就会进入资料库检索（Q35/Q96）。
const AiSection = Node.create({
  name: 'aiSection',
  group: 'block',
  content: 'block+',
  defining: true,
  addAttributes() {
    return {
      message: {
        default: null,
        parseHTML: (el) => el.getAttribute('data-message'),
        renderHTML: (attrs) => (attrs.message == null ? {} : { 'data-message': String(attrs.message) }),
      },
    }
  },
  parseHTML() {
    return [{ tag: 'section[data-source="ai"]' }]
  },
  renderHTML({ HTMLAttributes }) {
    return ['section', mergeAttributes({ 'data-source': 'ai' }, HTMLAttributes), 0]
  },
})

function sizeText(n: number) {
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${n} B`
}

type SaveState =
  | { kind: 'idle' }
  | { kind: 'saving' }
  | { kind: 'saved'; at: string }
  | { kind: 'error'; msg: string }

function NoteEditor({ instrument }: { instrument: Instrument }) {
  const id = instrument.id
  const path = `/api/instruments/${id}/note`
  const qc = useQueryClient()
  const note = useQuery({
    queryKey: ['note', id],
    queryFn: async () => {
      await (saveChains.get(id) ?? Promise.resolve()).catch(() => undefined)
      return api<Note>(path)
    },
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: 'always',
  })
  const [state, setState] = useState<SaveState>({ kind: 'idle' })
  const [ready, setReady] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const dirty = useRef(false)
  const loaded = useRef(false)
  const mounted = useRef(true)
  const seq = useRef(0)

  const editor = useEditor({
    extensions: [StarterKit, AiSection],
    content: '',
    editable: false,
    editorProps: { attributes: { class: 'note-editor', 'aria-label': '笔记编辑区' } },
  })

  const flush = useCallback(
    (html: string) => {
      dirty.current = false
      const mine = ++seq.current
      if (mounted.current) setState({ kind: 'saving' })
      const run = (saveChains.get(id) ?? Promise.resolve()).catch(() => undefined).then(async () => {
        try {
          const saved = await api<Note>(path, { method: 'PUT', body: JSON.stringify({ html }) })
          qc.setQueryData(['note', id], saved)
          if (mounted.current && mine === seq.current) setState({ kind: 'saved', at: (saved.updated_at ?? '').slice(11, 19) })
        } catch (e) {
          const reason = e instanceof ApiError ? e.message : '保存失败'
          if (mine === seq.current) dirty.current = true
          if (mounted.current) {
            if (mine === seq.current) setState({ kind: 'error', msg: reason })
          } else {
            void message.error('笔记保存失败：' + reason)
          }
        }
      })
      saveChains.set(id, run)
      return run
    },
    [id, path, qc],
  )

  // 载入已有笔记（仅一次，且不触发保存）
  useEffect(() => {
    if (!editor || !note.data || loaded.current) return
    loaded.current = true
    editor.commands.setContent(note.data.html || '', { emitUpdate: false })
    editor.setEditable(true, false)
    if (note.data.updated_at) setState({ kind: 'saved', at: note.data.updated_at.slice(11, 19) })
    setReady(true)
  }, [editor, note.data])

  useEffect(() => {
    if (!editor) return
    const onUpdate = () => {
      if (!loaded.current) return
      dirty.current = true
      if (timer.current) clearTimeout(timer.current)
      timer.current = setTimeout(() => void flush(editor.getHTML()), SAVE_DELAY)
    }
    editor.on('update', onUpdate)
    return () => {
      editor.off('update', onUpdate)
    }
  }, [editor, flush])

  // 切换工作空间前由 flushPendingNotes 立即保存
  useEffect(() => {
    if (!editor) return
    return registerEditor({
      flushNow: () => {
        if (timer.current) clearTimeout(timer.current)
        timer.current = null
        if (dirty.current && !editor.isDestroyed) void flush(editor.getHTML())
      },
      isDirty: () => dirty.current,
    })
  }, [editor, flush])

  // 卸载（切换标的 / 切换标签页）时先保存未保存内容
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      if (timer.current) clearTimeout(timer.current)
      if (dirty.current && editor && !editor.isDestroyed) void flush(editor.getHTML())
    }
  }, [editor, flush])

  const btn = (label: string, run: () => void, active?: boolean) => (
    <Button size="small" type={active ? 'primary' : 'default'} onClick={run} disabled={!editor || !ready}>
      {label}
    </Button>
  )
  const chain = () => editor!.chain().focus()

  return (
    <div>
      <Space wrap size={4} style={{ marginBottom: 8 }}>
        {btn('标题', () => chain().toggleHeading({ level: 2 }).run(), editor?.isActive('heading'))}
        {btn('粗体', () => chain().toggleBold().run(), editor?.isActive('bold'))}
        {btn('斜体', () => chain().toggleItalic().run(), editor?.isActive('italic'))}
        {btn('列表', () => chain().toggleBulletList().run(), editor?.isActive('bulletList'))}
        {btn('编号', () => chain().toggleOrderedList().run(), editor?.isActive('orderedList'))}
        {btn('引用', () => chain().toggleBlockquote().run(), editor?.isActive('blockquote'))}
        {btn('代码', () => chain().toggleCodeBlock().run(), editor?.isActive('codeBlock'))}
        <span className="g-muted" role="status" style={{ marginLeft: 8 }}>
          {state.kind === 'saving' && '保存中…'}
          {state.kind === 'saved' && `已保存 ${state.at}`}
          {state.kind === 'error' && <span style={{ color: '#e5484d' }}>保存失败：{state.msg}</span>}
        </span>
      </Space>
      {note.isError && <div className="g-muted">笔记加载失败，请稍后重试</div>}
      <div className="note-box">
        <EditorContent editor={editor} />
      </div>
    </div>
  )
}

function Attachments({ instrument }: { instrument: Instrument }) {
  const id = instrument.id
  const qc = useQueryClient()
  const files = useQuery({
    queryKey: ['files', id],
    queryFn: () => api<{ items: FileItem[] }>(`/api/instruments/${id}/files`),
  })
  const refresh = () => qc.invalidateQueries({ queryKey: ['files', id] })

  const remove = useMutation({
    mutationFn: (f: FileItem) => api(`/api/files/${f.id}`, { method: 'DELETE' }),
    onSuccess: () => void refresh(),
    onError: (e) => void message.error(e instanceof ApiError ? e.message : '删除失败'),
  })

  const open = async (f: FileItem) => {
    try {
      const blob = await apiBlob(`/api/files/${f.id}`)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = f.filename // 当前窗口下载；不用 target=_blank（WebView2 可能弹出空白窗口）
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 60_000)
    } catch (e) {
      void message.error(e instanceof ApiError ? e.message : '打开失败')
    }
  }

  return (
    <div style={{ marginTop: 16 }}>
      <h4 style={{ margin: '0 0 8px' }}>附件</h4>
      <Table<FileItem>
        size="small"
        rowKey="id"
        pagination={false}
        locale={{ emptyText: '暂无附件' }}
        dataSource={files.data?.items ?? []}
        columns={[
          { title: '文件名', dataIndex: 'filename' },
          { title: '大小', dataIndex: 'size', render: (v: number) => sizeText(v) },
          {
            title: '类别',
            dataIndex: 'category',
            render: (v: string) => <Tag color={v === 'research' ? 'blue' : 'default'}>{v === 'research' ? '研报' : '附件'}</Tag>,
          },
          { title: '上传时间', dataIndex: 'created_at', render: (v: string) => v.replace('T', ' ').slice(0, 19) },
          {
            title: '操作',
            render: (_: unknown, f) => (
              <Space>
                <Button size="small" type="link" onClick={() => void open(f)}>
                  打开
                </Button>
                <Popconfirm title="确认删除该文件？" okText="删除" cancelText="取消" onConfirm={() => remove.mutate(f)}>
                  <Button size="small" type="link" danger>
                    删除
                  </Button>
                </Popconfirm>
              </Space>
            ),
          },
        ]}
      />
      <Upload.Dragger
        style={{ marginTop: 8 }}
        multiple
        showUploadList={false}
        customRequest={async ({ file, onSuccess, onError }) => {
          const fd = new FormData()
          fd.append('file', file as File)
          try {
            await api(`/api/instruments/${id}/files`, { method: 'POST', body: fd })
            onSuccess?.({})
            void refresh()
          } catch (e) {
            void message.error(e instanceof ApiError ? e.message : '上传失败')
            onError?.(e as Error)
          }
        }}
      >
        <p className="g-muted" style={{ margin: 8 }}>
          点击或拖入文件上传到「{instrument.name}」
        </p>
      </Upload.Dragger>
    </div>
  )
}

export function NotesTab({ instrument }: { instrument: Instrument }) {
  return (
    <div>
      <NoteEditor instrument={instrument} />
      <Attachments instrument={instrument} />
    </div>
  )
}
