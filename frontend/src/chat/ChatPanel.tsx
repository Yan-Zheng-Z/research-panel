import { useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Button, Empty, Input, Modal, Select, Space, Switch, Typography } from 'antd'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, apiUpload, ApiError } from '../api/client'
import type { ArchiveEntry, ChatContext, ChatConversation, ChatMessage, ChatSource, Instrument, LibraryItem } from '../api/types'
import { useInstruments, useOriginalViewer } from '../library/LibraryPage'
import { ConversationList } from './ConversationList'
import { MessageView } from './MessageView'
import { askStream, type StreamEvent } from './stream'

type Props = { instrument: Instrument | null; onOpenArchive?: (inst: Instrument, tabLabel: string) => void }

const err = (e: unknown, fallback = '请求失败') => (e instanceof Error && e.message ? e.message : fallback)
const list = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : [])

export function ChatPanel({ instrument, onOpenArchive }: Props) {
  const qc = useQueryClient()
  const instruments = useInstruments()
  const instrumentId = instrument?.id ?? null
  const [forceGeneral, setForceGeneral] = useState(false)
  const general = instrument == null || forceGeneral
  useEffect(() => setForceGeneral(false), [instrumentId])

  const [activeId, setActiveId] = useState<number | null>(null)
  const [draft, setDraft] = useState('')
  const [pending, setPending] = useState<{ cid: number; question: string; text: string; base: number } | null>(null)
  const [warnings, setWarnings] = useState<string[]>([])
  const [dragging, setDragging] = useState(false)
  const [picking, setPicking] = useState(false)
  const [sourceInfo, setSourceInfo] = useState<ChatSource | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const scrollRef = useRef<HTMLDivElement>(null)

  useEffect(() => () => abortRef.current?.abort(), [])

  const convKey = ['chat-convs', general ? 'general' : instrumentId]
  const convsQuery = useQuery({
    queryKey: convKey,
    queryFn: () => api<ChatConversation[]>(general ? '/api/chat/conversations?general=1' : `/api/chat/conversations?instrument_id=${instrumentId}`),
  })
  const convs = list<ChatConversation>(convsQuery.data)
  const active = convs.find((c) => c.id === activeId) ?? convs[0] ?? null

  const messagesQuery = useQuery({
    queryKey: ['chat-messages', active?.id],
    queryFn: () => api<ChatMessage[]>(`/api/chat/conversations/${active!.id}/messages`),
    enabled: active != null,
  })
  const messages = list<ChatMessage>(messagesQuery.data)

  const { openOriginal, viewerModal } = useOriginalViewer({
    instruments,
    onOpenArchive,
    onError: (m) => setWarnings([m]),
  })

  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [messages.length, pending?.text])

  const refreshConvs = () => qc.invalidateQueries({ queryKey: ['chat-convs'] })

  const createConversation = async (): Promise<ChatConversation> => {
    const c = await api<ChatConversation>('/api/chat/conversations', {
      method: 'POST',
      body: JSON.stringify(general ? {} : { instrument_id: instrumentId }),
    })
    setActiveId(c.id)
    await refreshConvs()
    return c
  }

  const guard = async (fn: () => Promise<unknown>, fallback: string) => {
    try {
      await fn()
    } catch (e) {
      setWarnings([err(e, fallback)])
    }
  }

  const patch = (cid: number, body: { title?: string; context?: Partial<ChatContext> }) =>
    guard(async () => {
      await api(`/api/chat/conversations/${cid}`, { method: 'PATCH', body: JSON.stringify(body) })
      await refreshConvs()
    }, '保存设置失败')

  const remove = (cid: number) =>
    guard(async () => {
      await api(`/api/chat/conversations/${cid}`, { method: 'DELETE' })
      setActiveId(null)
      await refreshConvs()
    }, '删除失败')

  const send = async () => {
    const question = draft.trim()
    if (!question || pending) return
    setWarnings([])
    let conv = active
    try {
      conv ??= await createConversation()
    } catch (e) {
      setWarnings([err(e, '新建对话失败')])
      return
    }
    setDraft('')
    setPending({ cid: conv.id, question, text: '', base: messages.length })
    const ac = new AbortController()
    abortRef.current = ac
    const onEvent = (e: StreamEvent) => {
      if (e.type === 'delta') setPending((p) => (p && p.cid === conv.id ? { ...p, text: p.text + e.text } : p))
      else if (e.type === 'reset') setPending((p) => (p && p.cid === conv.id ? { ...p, text: '' } : p))
      else if (e.type === 'error') setWarnings([e.message])
      else if (e.type === 'done' && e.warnings?.length) setWarnings(e.warnings)
    }
    try {
      await askStream(conv.id, question, onEvent, ac.signal)
    } catch (e) {
      if (!ac.signal.aborted) setWarnings([e instanceof ApiError ? e.message : '连接中断，回答可能已保存，请稍后刷新查看'])
    } finally {
      // 先取回已保存的消息再撤掉“回答中”，避免问题闪一下消失
      await qc.invalidateQueries({ queryKey: ['chat-messages', conv.id] })
      setPending(null)
    }
  }

  const upload = async (files: File[]) => {
    if (files.length === 0) return
    try {
      const conv = active ?? (await createConversation())
      const notes: string[] = []
      for (const f of files) {
        const form = new FormData()
        form.append('file', f)
        try {
          await apiUpload(`/api/chat/conversations/${conv.id}/upload`, form)
        } catch (e) {
          notes.push(`${f.name}：${err(e, '上传失败')}`)
        }
      }
      setWarnings(notes)
      await refreshConvs()
      void qc.invalidateQueries({ queryKey: ['library-items'] })
    } catch (e) {
      setWarnings([err(e, '上传失败')])
    }
  }

  const openSource = (s: ChatSource) => {
    if (s.item_id != null) void openOriginal(s.item_id, s.title, s.page)
    else setSourceInfo(s)
  }

  const context = active?.context
  const added = (context?.items.length ?? 0) + (context?.archive.length ?? 0)
  const instrumentOptions = useMemo(() => instruments.map((i) => ({ value: i.id, label: `${i.name} ${i.code}` })), [instruments])

  return (
    <div
      data-testid="chat-panel"
      onDragOver={(e) => {
        e.preventDefault()
        setDragging(true)
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault()
        setDragging(false)
        void upload(Array.from(e.dataTransfer?.files ?? []))
      }}
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 8,
        flex: 1,
        minHeight: 0,
        outline: dragging ? '2px dashed #1677ff' : 'none',
        outlineOffset: -2,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <strong style={{ flex: 1 }}>{general ? '综合工作区' : `当前标的：${instrument?.name}`}</strong>
        {instrument && (
          <Button size="small" type="link" onClick={() => setForceGeneral(!forceGeneral)}>
            {general ? '切换到当前标的' : '切换到综合工作区'}
          </Button>
        )}
      </div>

      <ConversationList
        conversations={convs}
        activeId={active?.id ?? null}
        onSelect={setActiveId}
        onCreate={() => void guard(createConversation, '新建对话失败')}
        onRename={(id, title) => void patch(id, { title })}
        onDelete={(id) => void remove(id)}
        deleteDisabled={pending?.cid === active?.id}
      />

      {active && context && (
        <Space size={[12, 4]} wrap style={{ fontSize: 12 }}>
          <label>
            <Switch size="small" aria-label="档案数据" checked={context.instrument_data} onChange={(v) => void patch(active.id, { context: { instrument_data: v } })} /> 档案数据
          </label>
          <label>
            <Switch size="small" aria-label="资料库检索" checked={context.library} onChange={(v) => void patch(active.id, { context: { library: v } })} /> 资料库检索
          </label>
          <label>
            <Switch size="small" aria-label="今日晨报" checked={context.briefing} onChange={(v) => void patch(active.id, { context: { briefing: v } })} /> 今日晨报
          </label>
          <Button size="small" onClick={() => setPicking(true)}>
            加入资料
          </Button>
          {added > 0 && <span className="g-muted">已加入 {added} 份</span>}
        </Space>
      )}
      {active && context && general && (
        <Select
          mode="multiple"
          allowClear
          size="small"
          aria-label="纳入标的"
          placeholder="选择要纳入的标的"
          value={context.instruments}
          options={instrumentOptions}
          onChange={(v: number[]) => void patch(active.id, { context: { instruments: v } })}
        />
      )}

      {warnings.length > 0 && (
        <Alert
          type="warning"
          showIcon
          closable
          onClose={() => setWarnings([])}
          message={warnings.map((w) => (
            <div key={w}>{w}</div>
          ))}
        />
      )}

      <div ref={scrollRef} style={{ flex: 1, minHeight: 0, overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 10 }}>
        {messages.length === 0 && !pending && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="问点什么吧；也可以把文件拖到这里加入对话" />}
        {messages.map((m) => (
          <MessageView
            key={m.id}
            message={m}
            general={active?.instrument_id == null}
            onOpenSource={openSource}
            onChanged={() => void qc.invalidateQueries({ queryKey: ['chat-messages', active?.id] })}
          />
        ))}
        {pending && pending.cid === active?.id && (
          <>
            {messages.length <= pending.base && (
              <div style={{ alignSelf: 'flex-end', maxWidth: '92%', padding: '6px 10px', borderRadius: 8, background: 'rgba(22,119,255,.12)', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
                {pending.question}
              </div>
            )}
            <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
              {pending.text || <span className="g-muted">回答中…</span>}
            </div>
          </>
        )}
      </div>

      <Space.Compact style={{ width: '100%' }}>
        <Input.TextArea
          autoSize={{ minRows: 1, maxRows: 5 }}
          placeholder="向 AI 提问"
          aria-label="向 AI 提问"
          maxLength={4000}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onPressEnter={(e) => {
            // 输入法组字时的回车是确认候选词，不是发送
            if (e.nativeEvent.isComposing || e.keyCode === 229) return
            if (!e.shiftKey) {
              e.preventDefault()
              void send()
            }
          }}
        />
        <Button type="primary" aria-label="发送" disabled={!draft.trim() || pending != null} onClick={() => void send()}>
          发送
        </Button>
      </Space.Compact>

      <ContextPicker
        open={picking}
        context={context}
        onClose={() => setPicking(false)}
        onChange={(c) => active && void patch(active.id, { context: c })}
      />

      <Modal title={sourceInfo?.title} open={sourceInfo != null} footer={null} onCancel={() => setSourceInfo(null)} destroyOnHidden>
        {sourceInfo && (
          <div>
            {sourceInfo.time && <div className="g-muted">时间：{sourceInfo.time}</div>}
            {sourceInfo.url ? <Typography.Link href={sourceInfo.url} target="_blank" rel="noreferrer">{sourceInfo.url}</Typography.Link> : <div className="g-muted">没有可打开的原文</div>}
          </div>
        )}
      </Modal>
      {viewerModal}
    </div>
  )
}

/** “加入资料”：从资料库检索结果和归档列表里挑，写入对话的上下文 */
function ContextPicker({
  open,
  context,
  onClose,
  onChange,
}: {
  open: boolean
  context: ChatContext | undefined
  onClose: () => void
  onChange: (c: Partial<ChatContext>) => void
}) {
  const [q, setQ] = useState('')
  const items = useQuery({
    queryKey: ['chat-pick-items', q],
    queryFn: () => api<{ items: LibraryItem[] }>(`/api/library/items${q ? `?q=${encodeURIComponent(q)}` : ''}`),
    enabled: open,
  })
  const archive = useQuery({ queryKey: ['chat-pick-archive'], queryFn: () => api<ArchiveEntry[]>('/api/library/archive'), enabled: open })
  const itemRows = list<LibraryItem>(items.data?.items).filter((i) => i.status === 'indexed')
  const archiveRows = list<ArchiveEntry>(archive.data)

  const toggle = (key: 'items' | 'archive', id: number) => {
    const cur = context?.[key] ?? []
    onChange({ [key]: cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id] })
  }
  const row = (key: 'items' | 'archive', id: number, title: string) => {
    const on = (context?.[key] ?? []).includes(id)
    return (
      <div key={`${key}${id}`} style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '4px 0' }}>
        <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{title}</span>
        <Button size="small" aria-label={`${on ? '移除' : '加入'} ${title}`} onClick={() => toggle(key, id)}>
          {on ? '移除' : '加入'}
        </Button>
      </div>
    )
  }

  return (
    <Modal title="加入资料" open={open} footer={null} onCancel={onClose} destroyOnHidden>
      <Input.Search placeholder="按标题搜索资料库" allowClear onSearch={(v) => setQ(v.trim())} style={{ marginBottom: 8 }} />
      <Typography.Text strong>资料库</Typography.Text>
      {itemRows.length === 0 ? <div className="g-muted">没有可加入的资料</div> : itemRows.map((i) => row('items', i.id, i.title))}
      <Typography.Text strong style={{ display: 'block', marginTop: 8 }}>
        归档区
      </Typography.Text>
      {archiveRows.length === 0 ? <div className="g-muted">归档区是空的</div> : archiveRows.map((a) => row('archive', a.id, a.title))}
    </Modal>
  )
}
