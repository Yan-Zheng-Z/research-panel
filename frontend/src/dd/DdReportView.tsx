import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Collapse, Input, Modal, Select, Space, Table, Tag, Typography } from 'antd'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import type { DdCheckpoint, DdEstimate, DdReport, DdSource, DdStatus, DdSubjectDetail, Source } from '../api/types'
import { AiText } from '../briefing/AiText'

const STATUS_TAG: Record<DdCheckpoint['status'], { color: string; label: string }> = {
  grounded: { color: 'blue', label: '有依据' },
  missing: { color: 'gold', label: '待补充' },
  interview: { color: 'purple', label: '需要访谈' },
}

const err = (e: unknown, fallback = '操作失败') => (e instanceof Error && e.message ? e.message : fallback)
const when = (iso: string) => iso.replace('T', ' ').slice(0, 16)

function DataList({ sources }: { sources: DdSource[] }) {
  if (sources.length === 0) return null
  return (
    <div style={{ marginTop: 4 }}>
      {sources.map((s) => (
        <div key={s.id} style={{ fontSize: 12, marginBottom: 4 }}>
          <span className="g-muted">
            [{s.id}] {s.title}
          </span>
          {s.fields && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0 16px' }}>
              {Object.entries(s.fields).map(([k, v]) => (
                <span key={k}>
                  <span className="g-muted">{k}：</span>
                  {v == null || v === '' ? '—' : String(v)}
                </span>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

function Conclusion({ cp, sources }: { cp: DdCheckpoint; sources: Source[] }) {
  const [open, setOpen] = useState(false)
  if (!cp.text) return null
  const body = <AiText text={cp.text} checks={cp.checks} sources={sources} />
  if (cp.consistency?.consistent === false) {
    return (
      <div>
        <Button type="link" size="small" style={{ padding: 0 }} onClick={() => setOpen(!open)}>
          {open ? '复核未通过（点击收起）' : '复核未通过（点击展开）'}
        </Button>
        {cp.consistency.reason && <div className="g-muted" style={{ fontSize: 12 }}>{cp.consistency.reason}</div>}
        {open && <div>{body}</div>}
      </div>
    )
  }
  return body
}

function CheckpointRow({ cp, byId, aiSources }: { cp: DdCheckpoint; byId: Map<number, DdSource>; aiSources: Source[] }) {
  const tag = STATUS_TAG[cp.status] ?? STATUS_TAG.missing
  const own = cp.sources.map((id) => byId.get(id)).filter((s): s is DdSource => !!s)
  const data = (ids: number[]) => ids.map((id) => byId.get(id)).filter((s): s is DdSource => !!s && s.kind === 'data')
  const library = own.filter((s) => s.kind !== 'data')
  return (
    <div data-testid="dd-checkpoint" style={{ padding: '8px 0', borderTop: '1px solid rgba(127,127,127,.16)' }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
        <Tag color={tag.color} style={{ flex: 'none' }}>
          {tag.label}
        </Tag>
        <strong>{cp.title}</strong>
      </div>
      <div style={{ marginTop: 4 }}>
        <Conclusion cp={cp} sources={aiSources} />
        {cp.status === 'missing' && cp.missing && <div className="g-muted">缺少：{cp.missing}</div>}
        {cp.reason && <div className="g-muted" style={{ fontSize: 12 }}>{cp.reason}</div>}
        {cp.questions.length > 0 && (
          <ul style={{ margin: '4px 0 0', paddingLeft: 20 }}>
            {cp.questions.map((q) => (
              <li key={q}>{q}</li>
            ))}
          </ul>
        )}
        {cp.groups.length > 0 ? (
          cp.groups.map((g) => {
            const list = data(g.sources)
            return list.length === 0 ? null : (
              <div key={g.name} style={{ marginTop: 4 }}>
                <div style={{ fontSize: 12, fontWeight: 600 }}>{g.name}</div>
                <DataList sources={list} />
              </div>
            )
          })
        ) : (
          <DataList sources={data(cp.sources)} />
        )}
        {library.length > 0 && (
          <div className="g-muted" style={{ fontSize: 12, marginTop: 4 }}>
            出处：{library.map((s) => `[${s.id}] ${s.title}`).join('；')}
          </div>
        )}
      </div>
    </div>
  )
}

function ReportBody({ report }: { report: DdReport }) {
  const content = report.content
  if (!content) return null
  const sources = Array.isArray(report.sources) ? report.sources : []
  const byId = new Map(sources.map((s) => [s.id, s]))
  const aiSources = sources.map((s) => ({ ...s, keywords: [] })) as Source[]
  const titles = new Map(content.parts.flatMap((p) => p.checkpoints).map((c) => [c.id, c.title]))
  const mats = content.checklists?.materials ?? []
  const qs = content.checklists?.questions ?? []
  return (
    <div>
      <section style={{ marginBottom: 12 }}>
        <h4 style={{ margin: '0 0 4px' }}>摘要</h4>
        {content.summary ? (
          <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
            <AiText text={content.summary.text} checks={content.summary.checks} sources={aiSources} />
          </div>
        ) : (
          <div className="g-muted">{content.summary_error ? '摘要生成失败，可重新生成' : '暂无摘要'}</div>
        )}
      </section>
      <Collapse
        defaultActiveKey={content.parts.map((p) => p.key)}
        items={content.parts.map((p) => ({
          key: p.key,
          label: (
            <span>
              {p.title}
              {p.error && (
                <span className="g-muted" style={{ marginLeft: 8, fontSize: 12 }}>
                  本部分生成失败，可重新生成
                </span>
              )}
            </span>
          ),
          children: p.checkpoints.map((cp) => <CheckpointRow key={cp.id} cp={cp} byId={byId} aiSources={aiSources} />),
        }))}
      />
      {(mats.length > 0 || qs.length > 0) && (
        <div style={{ marginTop: 16 }} data-testid="dd-checklists">
          {mats.length > 0 && (
            <>
              <h4>待补充材料</h4>
              <Table
                size="small"
                pagination={false}
                rowKey={(r) => r.checkpoint}
                dataSource={mats}
                columns={[
                  { title: '检查点', dataIndex: 'checkpoint', width: 200, render: (v: string) => titles.get(v) ?? v },
                  { title: '需要的材料', dataIndex: 'text' },
                  { title: '说明', dataIndex: 'note', render: (v: string | null) => v ?? '—' },
                ]}
              />
            </>
          )}
          {qs.length > 0 && (
            <>
              <h4>访谈问题</h4>
              <Table
                size="small"
                pagination={false}
                rowKey={(r) => `${r.checkpoint}:${r.text}`}
                dataSource={qs}
                columns={[
                  { title: '检查点', dataIndex: 'checkpoint', width: 200, render: (v: string) => titles.get(v) ?? v },
                  { title: '问题', dataIndex: 'text' },
                ]}
              />
            </>
          )}
        </div>
      )}
    </div>
  )
}

export function DdReportView({ subjectId }: { subjectId: number }) {
  const qc = useQueryClient()
  const detail = useQuery({
    queryKey: ['dd', 'subject', subjectId],
    queryFn: () => api<DdSubjectDetail>(`/api/dd/subjects/${subjectId}`),
  })
  const status = useQuery({
    queryKey: ['dd', 'status', subjectId],
    queryFn: () => api<DdStatus>(`/api/dd/subjects/${subjectId}/status`),
    refetchInterval: (q) => (q.state.data?.state === 'running' ? 2000 : false),
  })
  const rows = [...(detail.data?.reports ?? [])].sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : b.id - a.id))
  const [picked, setPicked] = useState<number | undefined>()
  const selectedId = picked != null && rows.some((r) => r.id === picked) ? picked : rows[0]?.id
  const report = useQuery({
    queryKey: ['dd', 'report', selectedId],
    queryFn: () => api<DdReport>(`/api/dd/reports/${selectedId}`),
    enabled: selectedId != null,
  })
  const rec = report.data && report.data.id === selectedId ? report.data : undefined

  const [note, setNote] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const [exportFmt, setExportFmt] = useState<'docx' | 'pdf' | null>(null)
  const [dest, setDest] = useState('')
  const [exportBusy, setExportBusy] = useState(false)
  const [overwrite, setOverwrite] = useState<{ fmt: 'docx' | 'pdf'; path: string; message: string } | null>(null)
  const [exported, setExported] = useState<string | null>(null)

  const running = status.data?.state === 'running'
  // 后端已不在生成、库里却还留着 running 的版本：那一版是上次被中断的
  const interrupted = (id: number): string | null => {
    if (!status.data || (running && status.data.report_id === id)) return null
    return (status.data.report_id === id ? status.data.message : null) ?? '上次生成被中断'
  }
  const statusLabel = (r: { id: number; status: string }) =>
    r.status === 'done' ? '' : `（${r.status === 'error' ? '失败' : r.status === 'running' ? (interrupted(r.id) ?? '生成中') : r.status}）`
  const prev = useRef<string | undefined>(undefined)
  const launched = useRef<number | null>(null)
  useEffect(() => {
    const state = status.data?.state
    const finishedLaunched = launched.current != null && status.data?.report_id === launched.current && (state === 'done' || state === 'error')
    if ((prev.current === 'running' && state && state !== 'running') || finishedLaunched) {
      launched.current = null
      void qc.invalidateQueries({ queryKey: ['dd', 'subject', subjectId] })
      void qc.invalidateQueries({ queryKey: ['dd', 'subjects'] })
      if (status.data?.report_id != null) {
        void qc.invalidateQueries({ queryKey: ['dd', 'report', status.data.report_id] })
        setPicked(status.data.report_id)
      }
      if (state === 'error') setNote(status.data?.message ?? '生成失败')
    }
    prev.current = state
  }, [status.data, qc, subjectId])

  // 从点击到整个流程结束都保持 starting，避免重复提交和弹出多个确认框
  const submit = async (confirmed: boolean) => {
    setStarting(true)
    setNote(null)
    let reask = false
    try {
      const r = await api<{ report_id: number }>(`/api/dd/subjects/${subjectId}/generate`, { method: 'POST', body: JSON.stringify({ confirmed }) })
      launched.current = r?.report_id ?? null
      await qc.invalidateQueries({ queryKey: ['dd', 'status', subjectId] })
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.field === 'confirmed' && !confirmed) {
        reask = true
        void estimateThenSubmit(true)
      } else {
        setNote(err(e, '生成失败'))
        void qc.invalidateQueries({ queryKey: ['dd', 'status', subjectId] })
      }
    } finally {
      if (!reask) setStarting(false)
    }
  }

  const estimateThenSubmit = async (force = false) => {
    setStarting(true)
    let est: DdEstimate
    try {
      est = await api<DdEstimate>(`/api/dd/subjects/${subjectId}/estimate`)
    } catch (e) {
      setNote(err(e, '无法估算用量'))
      setStarting(false)
      return
    }
    if (est.confirm || force) {
      Modal.confirm({
        title: '本次生成用量较大，确认继续？',
        content: (
          <div>
            <div>今日已用：{est.used} tokens</div>
            <div>本次预计：{est.estimate} tokens</div>
            <div>每日上限：{est.cap} tokens</div>
          </div>
        ),
        okText: '确认生成',
        cancelText: '取消',
        onOk: () => submit(true),
        onCancel: () => setStarting(false),
      })
    } else {
      await submit(false)
    }
  }

  const doExport = async (fmt: 'docx' | 'pdf', path: string, over: boolean) => {
    if (selectedId == null) return
    setExportBusy(true)
    setExported(null)
    try {
      await api(`/api/dd/reports/${selectedId}/export`, { method: 'POST', body: JSON.stringify({ format: fmt, dest: path, overwrite: over }) })
      setOverwrite(null)
      setExported(`已导出到 ${path}`)
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.field === 'dest') setOverwrite({ fmt, path, message: e.message })
      else setNote(err(e))
    } finally {
      setExportBusy(false)
    }
  }

  const exportTo = (fmt: 'docx' | 'pdf', picked0: string) => {
    const p = picked0.trim()
    const path = p.toLowerCase().endsWith(`.${fmt}`) ? p : `${p}.${fmt}`
    return doExport(fmt, path, false)
  }

  const startExport = async (fmt: 'docx' | 'pdf') => {
    setNote(null)
    const pick = window.pywebview?.api?.pick_save_path
    if (!pick) {
      setDest('')
      setExportFmt(fmt)
      return
    }
    try {
      const chosen = await pick()
      if (chosen) await exportTo(fmt, chosen)
    } catch (e) {
      setNote(err(e))
    }
  }

  const submitDest = () => {
    if (!exportFmt || !dest.trim() || exportBusy) return
    const fmt = exportFmt
    setExportFmt(null)
    void exportTo(fmt, dest)
  }

  const canExport = rec?.status === 'done' && !exportBusy
  const progress = typeof status.data?.progress === 'string' && status.data.progress ? status.data.progress : null
  const tokens = rec && rec.prompt_tokens != null ? `本次用量：输入 ${rec.prompt_tokens} / 输出 ${rec.completion_tokens ?? 0}` : null

  return (
    <section data-testid="dd-report-area" style={{ marginTop: 16 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: 8 }}>
        <h4 style={{ margin: 0 }}>尽调报告</h4>
        <Button type="primary" size="small" loading={starting} disabled={running || starting} onClick={() => void estimateThenSubmit()}>
          {rows.length > 0 ? '重新生成' : '生成报告'}
        </Button>
        {rows.length > 0 && (
          <Select
            size="small"
            aria-label="报告版本"
            style={{ minWidth: 190 }}
            value={selectedId}
            onChange={setPicked}
            options={rows.map((r) => ({ value: r.id, label: `${when(r.created_at)}${statusLabel(r)}` }))}
          />
        )}
        <Button size="small" disabled={!canExport} onClick={() => void startExport('docx')}>
          导出 Word
        </Button>
        <Button size="small" disabled={!canExport} onClick={() => void startExport('pdf')}>
          导出 PDF
        </Button>
        {tokens && <span className="g-muted" style={{ fontSize: 12 }}>{tokens}</span>}
      </div>

      {running && (
        <Alert type="info" showIcon style={{ marginBottom: 8 }} title={progress ? `正在生成：${progress}` : '正在生成…'} description="离开本页不影响生成。" />
      )}
      {note && <Alert type="warning" showIcon style={{ marginBottom: 8 }} title={note} />}

      {exportFmt && (
        <Space.Compact style={{ width: '100%', marginBottom: 8 }}>
          <Input
            aria-label="保存位置"
            placeholder={`保存位置，例如 C:\\Users\\我\\Desktop\\尽调报告.${exportFmt}`}
            value={dest}
            onChange={(e) => setDest(e.target.value)}
            onPressEnter={(e) => {
              // 输入法组字时的回车是确认候选词，不是导出
              if (e.nativeEvent.isComposing || e.keyCode === 229) return
              e.preventDefault()
              submitDest()
            }}
          />
          <Button type="primary" aria-label="导出" disabled={!dest.trim() || exportBusy} onClick={submitDest}>
            导出
          </Button>
          <Button onClick={() => setExportFmt(null)}>取消</Button>
        </Space.Compact>
      )}
      {overwrite && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 8 }}
          title={overwrite.message}
          action={
            <Space>
              <Button size="small" type="primary" onClick={() => void doExport(overwrite.fmt, overwrite.path, true)}>
                确认覆盖
              </Button>
              <Button size="small" onClick={() => setOverwrite(null)}>
                取消
              </Button>
            </Space>
          }
        />
      )}
      {exported && (
        <Typography.Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 8 }}>
          {exported}
        </Typography.Text>
      )}

      {rows.length === 0 && !running ? (
        <div className="g-muted">还没有生成过报告。</div>
      ) : rec ? (
        rec.status === 'done' ? (
          <ReportBody report={rec} />
        ) : rec.status === 'error' ? (
          <Alert type="warning" showIcon title={rec.error ?? '这一版生成失败，可重新生成'} />
        ) : interrupted(rec.id) ? (
          <div className="g-muted">{interrupted(rec.id)}，可重新生成。</div>
        ) : (
          <div className="g-muted">这一版还在生成中。</div>
        )
      ) : report.isError ? (
        <Alert type="warning" showIcon title={err(report.error, '报告加载失败')} />
      ) : null}
    </section>
  )
}
