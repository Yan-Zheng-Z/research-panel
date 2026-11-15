import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Alert, Button, Empty, Input, Modal, Popconfirm, Progress, Select, Space, Table, Tag, Typography, message } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, apiBlob, apiUpload } from '../api/client'
import type { DdSubject, Instrument, LibraryChunk, LibraryItem, LibrarySearchResult, LibraryStatus, PositionRow, WatchItem } from '../api/types'

export const KIND_LABELS: Record<string, string> = {
  upload: '上传文件',
  url: '网页',
  research: '研报',
  document: '附件',
  news: '新闻',
  notice: '公告',
  note: '笔记',
}
const KIND_OPTIONS = Object.entries(KIND_LABELS).map(([value, label]) => ({ value, label }))

/** 后端 original 接口的 redirect.tab → 档案页标签名（股票的新闻与公告同在“新闻公告”，基金公告为“公告”） */
export const ARCHIVE_TAB: Record<string, string> = {
  news: '新闻公告',
  notices: '新闻公告',
  announcements: '公告',
  notes: '我的笔记',
}

type Redirect = { redirect: { module: string; instrument_id: number | null; tab: string } }
type Props = { pollMs?: number; onOpenArchive?: (inst: Instrument, tabLabel: string) => void }

const err = (e: unknown, fallback = '请求失败') => (e instanceof Error && e.message ? e.message : fallback)

function highlight(text: string, query: string): ReactNode {
  const words = query.split(/\s+/).filter(Boolean)
  if (words.length === 0) return text
  const re = new RegExp(`(${words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'gi')
  const first = text.search(re)
  const start = first > 60 ? first - 60 : 0
  const cut = text.slice(start, start + 260)
  const parts = cut.split(re)
  return (
    <>
      {start > 0 && '…'}
      {parts.map((p, i) => (i % 2 === 1 ? <mark key={i}>{p}</mark> : <span key={i}>{p}</span>))}
    </>
  )
}

export function useInstruments(): Instrument[] {
  const watch = useQuery({ queryKey: ['watchlist'], queryFn: () => api<WatchItem[]>('/api/watchlist') })
  const positions = useQuery({ queryKey: ['positions'], queryFn: () => api<PositionRow[]>('/api/positions') })
  return useMemo(() => {
    const map = new Map<number, Instrument>()
    for (const w of Array.isArray(watch.data) ? watch.data : []) map.set(w.id, { id: w.id, kind: w.kind, code: w.code, name: w.name, exchange: w.exchange })
    for (const p of Array.isArray(positions.data) ? positions.data : []) map.set(p.instrument.id, p.instrument)
    return [...map.values()]
  }, [watch.data, positions.data])
}

type ViewerOptions = {
  instruments: Instrument[]
  onOpenArchive?: (inst: Instrument, tabLabel: string) => void
  onError: (message: string) => void
}

/** 资料库与 AI 侧栏共用的“打开原文”：PDF / 网页 / 文本在弹窗里看（PDF 可带页码），其它文件下载，档案类跳到档案页 */
export function useOriginalViewer({ instruments, onOpenArchive, onError }: ViewerOptions) {
  const [viewer, setViewer] = useState<{ src: string; title: string; pdf: boolean } | null>(null)

  const closeViewer = () => {
    if (viewer) URL.revokeObjectURL(viewer.src.split('#')[0])
    setViewer(null)
  }

  const openOriginal = async (id: number, title: string, page?: number | null) => {
    try {
      const blob = await apiBlob(`/api/library/items/${id}/original`)
      if (blob.type.includes('application/json')) {
        const body = JSON.parse(await blob.text()) as Redirect
        const r = body.redirect
        const inst = instruments.find((i) => i.id === r.instrument_id)
        if (!inst || !onOpenArchive) {
          onError('该标的不在自选或持仓里，请先添加到标的列表后再从档案查看')
          return
        }
        onOpenArchive(inst, ARCHIVE_TAB[r.tab] ?? '概览')
        return
      }
      const src = URL.createObjectURL(blob)
      if (/pdf|html|text\/plain/.test(blob.type)) {
        const pdf = blob.type.includes('pdf')
        setViewer({ src: pdf && page ? `${src}#page=${page}` : src, title, pdf })
      } else {
        const a = document.createElement('a')
        a.href = src
        a.download = title
        a.click()
        setTimeout(() => URL.revokeObjectURL(src), 10_000)
      }
    } catch (e) {
      onError(err(e, '打开原文失败'))
    }
  }

  const viewerModal = (
    <Modal title={viewer?.title} open={viewer != null} footer={null} width="80vw" onCancel={closeViewer} destroyOnHidden>
      {viewer && (
        <>
          {/* PDF 要用浏览器内置查看器，沙箱会让它空白；网页 / 文本保持沙箱（不运行脚本） */}
          {viewer.pdf ? (
            <iframe title="原文" src={viewer.src} style={{ width: '100%', height: '72vh', border: 0 }} />
          ) : (
            <iframe title="原文" src={viewer.src} sandbox="" style={{ width: '100%', height: '72vh', border: 0 }} />
          )}
          <a href={viewer.src.split('#')[0]} download={viewer.title}>
            下载原文
          </a>
        </>
      )}
    </Modal>
  )

  return { openOriginal, viewerModal }
}

export function LibraryPage({ pollMs = 2000, onOpenArchive }: Props) {
  const qc = useQueryClient()
  const instruments = useInstruments()
  const [instrumentId, setInstrumentId] = useState<number | undefined>()
  const [kind, setKind] = useState<string | undefined>()
  const [ddSubjectId, setDdSubjectId] = useState<number | undefined>()
  const [industry, setIndustry] = useState('')
  const [dateFrom, setDateFrom] = useState('')
  const [dateTo, setDateTo] = useState('')
  const [draft, setDraft] = useState('')
  const [query, setQuery] = useState('')
  const [notes, setNotes] = useState<string[]>([])
  const [urlOpen, setUrlOpen] = useState(false)
  const [url, setUrl] = useState('')
  const [dragging, setDragging] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const { openOriginal, viewerModal } = useOriginalViewer({
    instruments,
    onOpenArchive,
    onError: (m) => setNotes([m]),
  })
  const ddSubjects = useQuery({ queryKey: ['dd', 'subjects'], queryFn: () => api<DdSubject[]>('/api/dd/subjects'), retry: false })
  const names = useMemo(() => new Map(instruments.map((i) => [i.id, i.name])), [instruments])

  const status = useQuery({
    queryKey: ['library-status'],
    queryFn: () => api<LibraryStatus>('/api/library/status'),
    refetchInterval: (q) => (q.state.data && (q.state.data.state === 'running' || q.state.data.queue > 0) ? pollMs : false),
  })
  const busy = !!status.data && (status.data.state === 'running' || status.data.queue > 0)
  const current = status.data?.current ?? null

  // 入库队列由忙变闲时刷新一次列表
  const wasBusy = useRef(false)
  useEffect(() => {
    if (wasBusy.current && !busy) void qc.invalidateQueries({ queryKey: ['library-items'] })
    wasBusy.current = busy
  }, [busy, qc])

  // 入库进行中：每完成 / 失败一份就刷新列表，让行从“待处理”变成“已入库 / 解析失败”
  const progress = (status.data?.done ?? 0) + (status.data?.failed ?? 0)
  const lastProgress = useRef(progress)
  useEffect(() => {
    if (progress !== lastProgress.current) void qc.invalidateQueries({ queryKey: ['library-items'] })
    lastProgress.current = progress
  }, [progress, qc])

  const filters = new URLSearchParams()
  if (instrumentId != null) filters.set('instrument_id', String(instrumentId))
  if (kind) filters.set('kind', kind)
  if (ddSubjectId != null) filters.set('dd_subject_id', String(ddSubjectId))
  if (dateFrom) filters.set('date_from', dateFrom)
  if (dateTo) filters.set('date_to', dateTo)

  const items = useQuery({
    queryKey: ['library-items', instrumentId, kind, dateFrom, dateTo, ddSubjectId],
    queryFn: () => api<{ items: LibraryItem[] }>(`/api/library/items?${filters}`),
  })
  const searchParams = new URLSearchParams(filters)
  searchParams.set('q', query)
  if (industry.trim()) searchParams.set('industry', industry.trim())
  const search = useQuery({
    queryKey: ['library-search', query, instrumentId, kind, dateFrom, dateTo, industry.trim(), ddSubjectId],
    queryFn: () => api<LibrarySearchResult>(`/api/library/search?${searchParams}`),
    enabled: query.trim() !== '',
    retry: false,
  })

  const refreshAll = () => {
    void qc.invalidateQueries({ queryKey: ['library-status'] })
    void qc.invalidateQueries({ queryKey: ['library-items'] })
  }

  const upload = useMutation({
    mutationFn: async (files: File[]) => {
      const out: string[] = []
      for (const f of files) {
        const form = new FormData()
        form.append('file', f)
        if (instrumentId != null) form.append('instrument_id', String(instrumentId))
        if (industry.trim()) form.append('industry', industry.trim())
        try {
          const r = await apiUpload<{ item_id: number; duplicate?: boolean }>('/api/library/files', form)
          if (r.duplicate) out.push(`${f.name}：已在资料库中`)
        } catch (e) {
          out.push(`${f.name}：${err(e, '上传失败')}`)
        }
      }
      return out
    },
    onSuccess: (out) => {
      setNotes(out)
      refreshAll()
    },
  })

  const addUrl = useMutation({
    mutationFn: () =>
      api<{ item_id: number; duplicate?: boolean }>('/api/library/url', {
        method: 'POST',
        body: JSON.stringify({
          url: url.trim(),
          ...(instrumentId != null ? { instrument_id: instrumentId } : {}),
          ...(industry.trim() ? { industry: industry.trim() } : {}),
        }),
      }),
    onSuccess: (r) => {
      setUrlOpen(false)
      setUrl('')
      setNotes(r.duplicate ? ['该网页已在资料库中'] : [])
      refreshAll()
    },
  })

  const sync = useMutation({
    mutationFn: () => api<{ queued: number }>('/api/library/sync', { method: 'POST', body: JSON.stringify({}) }),
    onSuccess: (r) => {
      void message.info(`已排入 ${r.queued} 份已有资料`)
      refreshAll()
    },
    onError: (e) => setNotes([err(e, '同步失败')]),
  })

  const retry = useMutation({
    mutationFn: (id: number) => api(`/api/library/items/${id}/retry`, { method: 'POST' }),
    onSuccess: refreshAll,
    onError: (e) => setNotes([err(e, '重试失败')]),
  })

  const remove = useMutation({
    mutationFn: (id: number) => api(`/api/library/items/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      setNotes([])
      refreshAll()
    },
    onError: (e) => setNotes([err(e, '删除失败')]),
  })

  const pickFiles = (list: FileList | null) => {
    const files = list ? Array.from(list) : []
    if (files.length > 0) upload.mutate(files)
  }

  const itemStatus = (it: LibraryItem) => {
    if (it.id === current) return <Tag color="processing">解析中</Tag>
    if (it.status === 'indexed') return <Tag color="success">已入库</Tag>
    if (it.status === 'failed')
      return (
        <span>
          <Tag color="warning">解析失败</Tag>
          {it.error && (
            <Typography.Text type="warning" style={{ fontSize: 12 }}>
              {it.error}
            </Typography.Text>
          )}
        </span>
      )
    return <Tag>待处理</Tag>
  }

  const visibleItems = (items.data?.items ?? []).filter((it) => !industry.trim() || (it.industry ?? '').includes(industry.trim()))
  const searching = query.trim() !== ''
  const done = (status.data?.done ?? 0) + (status.data?.failed ?? 0)
  const total = done + (status.data?.queue ?? 0) + (current != null ? 1 : 0)
  const percent = total > 0 ? Math.round((done / total) * 100) : 0

  return (
    <div style={{ padding: 16, height: '100%', overflow: 'auto', boxSizing: 'border-box' }}>
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search
          placeholder="搜索资料库"
          allowClear
          style={{ width: 320 }}
          value={draft}
          onChange={(e) => {
            setDraft(e.target.value)
            if (!e.target.value) setQuery('')
          }}
          onSearch={(v) => setQuery(v.trim())}
        />
        <Select
          allowClear
          placeholder="标的"
          aria-label="标的"
          style={{ width: 150 }}
          value={instrumentId}
          onChange={setInstrumentId}
          options={instruments.map((i) => ({ value: i.id, label: `${i.name} ${i.code}` }))}
        />
 <Select
          allowClear
          placeholder="尽调对象"
          aria-label="尽调对象"
          style={{ width: 150 }}
          value={ddSubjectId}
          onChange={setDdSubjectId}
          options={(Array.isArray(ddSubjects.data) ? ddSubjects.data : []).map((s) => ({ value: s.id, label: s.name }))}
        />
        <Select allowClear placeholder="类型" aria-label="类型" style={{ width: 120 }} value={kind} onChange={setKind} options={KIND_OPTIONS} />
        <Input aria-label="起始日期" type="date" style={{ width: 140 }} value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
        <Input aria-label="截止日期" type="date" style={{ width: 140 }} value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
        <Input aria-label="行业" placeholder="行业" allowClear style={{ width: 120 }} value={industry} onChange={(e) => setIndustry(e.target.value)} />
      </Space>

      <div
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDragging(false)
          pickFiles(e.dataTransfer.files)
        }}
        style={{ border: `1px dashed ${dragging ? '#1677ff' : 'rgba(128,128,128,.5)'}`, borderRadius: 8, padding: 12, marginBottom: 12 }}
      >
        <Space wrap>
          <input
            ref={fileInput}
            aria-label="选择文件"
            type="file"
            multiple
            hidden
            onChange={(e) => {
              pickFiles(e.target.files)
              e.target.value = ''
            }}
          />
          <Button loading={upload.isPending} onClick={() => fileInput.current?.click()}>
            上传文件
          </Button>
          <Button onClick={() => setUrlOpen(true)}>贴网址</Button>
          <Button loading={sync.isPending} onClick={() => sync.mutate()}>
            同步已有资料
          </Button>
          <span className="g-muted">把文件拖到这里也可以（PDF、网页、文本；单个不超过 50 MB）</span>
        </Space>
      </div>

      {busy && (
        <div style={{ marginBottom: 12 }}>
          <Progress percent={percent} size="small" status="active" />
          <span className="g-muted">
            入库中：已完成 {status.data?.done ?? 0}，排队 {status.data?.queue ?? 0}，失败 {status.data?.failed ?? 0}
          </span>
        </div>
      )}
      {notes.length > 0 && (
        <Alert
          type="warning"
          showIcon
          closable
          onClose={() => setNotes([])}
          style={{ marginBottom: 12 }}
          message={notes.map((n) => (
            <div key={n}>{n}</div>
          ))}
        />
      )}

      {searching ? (
        search.isError ? (
          <Alert type="warning" showIcon message={err(search.error, '检索失败')} />
        ) : (
          <SearchResults loading={search.isLoading} chunks={search.data?.chunks ?? []} query={query} onOpen={(c) => void openOriginal(c.item_id, c.title, c.page)} />
        )
      ) : (
        <Table<LibraryItem>
          size="small"
          loading={items.isLoading}
          rowKey="id"
          pagination={{ pageSize: 20, hideOnSinglePage: true }}
          locale={{ emptyText: <Empty description="资料库还是空的，上传文件或点“同步已有资料”" /> }}
          dataSource={visibleItems}
          columns={[
            { title: '标题', dataIndex: 'title', render: (t: string, it) => <a onClick={() => void openOriginal(it.id, t)}>{t}</a> },
            { title: '类型', dataIndex: 'kind', width: 90, render: (k: string) => KIND_LABELS[k] ?? k },
            { title: '标的', dataIndex: 'instrument_id', width: 110, render: (v: number | null) => (v == null ? '—' : (names.get(v) ?? `#${v}`)) },
            { title: '日期', key: 'date', width: 110, render: (_: unknown, it) => it.doc_date ?? it.added_at.slice(0, 10) },
            { title: '状态', key: 'status', render: (_: unknown, it) => itemStatus(it) },
            {
              title: '操作',
              key: 'ops',
              width: 130,
              render: (_: unknown, it) => (
                <Space size={4}>
                  {it.status === 'failed' && it.id !== current && (
                    <Button size="small" aria-label="重试" onClick={() => retry.mutate(it.id)}>
                      重试
                    </Button>
                  )}
                  <Popconfirm title="确定删除这份资料？" okText="确定删除" cancelText="取消" onConfirm={() => remove.mutate(it.id)}>
                    <Button size="small" aria-label="删除">
                      删除
                    </Button>
                  </Popconfirm>
                </Space>
              ),
            },
          ]}
        />
      )}
      {!searching && items.data && (
        <div className="g-muted" style={{ fontSize: 12, marginTop: 6 }}>
          更新于 {new Date(items.dataUpdatedAt).toLocaleTimeString('zh-CN', { hour12: false })}
        </div>
      )}

      <Modal
        title="贴网址"
        open={urlOpen}
        okText="加入资料库"
        cancelText="取消"
        confirmLoading={addUrl.isPending}
        onOk={() => addUrl.mutate()}
        onCancel={() => setUrlOpen(false)}
        okButtonProps={{ disabled: !url.trim() }}
      >
        <Input aria-label="网址" placeholder="https://" value={url} onChange={(e) => setUrl(e.target.value)} onPressEnter={() => url.trim() && addUrl.mutate()} />
        {addUrl.isError && (
          <Typography.Text type="warning" style={{ display: 'block', marginTop: 8 }}>
            {err(addUrl.error, '添加失败')}
          </Typography.Text>
        )}
      </Modal>

      {viewerModal}
    </div>
  )
}

function SearchResults({ loading, chunks, query, onOpen }: { loading: boolean; chunks: LibraryChunk[]; query: string; onOpen: (c: LibraryChunk) => void }) {
  if (loading) return <div className="g-muted">检索中…</div>
  if (chunks.length === 0) return <Empty description="没有找到相关内容" />
  return (
    <div>
      {chunks.map((c) => (
        <div key={c.chunk_id} style={{ padding: '8px 0', borderBottom: '1px solid rgba(128,128,128,.2)' }}>
          <div>
            <a onClick={() => onOpen(c)}>{c.title}</a> <Tag>{KIND_LABELS[c.kind] ?? c.kind}</Tag>
            {c.ocr && <Tag color="warning">OCR</Tag>}
            {c.page != null && <span className="g-muted">第 {c.page} 页</span>}
            {c.doc_date && (
              <span className="g-muted" style={{ marginLeft: 8 }}>
                {c.doc_date}
              </span>
            )}
          </div>
          <div style={{ fontSize: 13 }}>{highlight(c.body, query)}</div>
        </div>
      ))}
    </div>
  )
}
