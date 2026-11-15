import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Collapse, Input, Modal, Select, Space, Table, Tag, Typography } from 'antd'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type {
  DdSource,
  ResearchDetail,
  ResearchEstimate,
  ResearchKind,
  ResearchPoint,
  ResearchReportRecord,
  ResearchStatus,
  Source,
} from '../api/types'
import { AiText } from '../briefing/AiText'

const STATUS_TAG: Record<ResearchPoint['status'], { color: string; label: string }> = {
  grounded: { color: 'blue', label: '有依据' },
  missing: { color: 'gold', label: '资料不足' },
}

const err = (e: unknown, fallback = '操作失败') => (e instanceof Error && e.message ? e.message : fallback)
const when = (iso: string) => iso.replace('T', ' ').slice(0, 16)
const q = (kind: string, target: string) => `kind=${encodeURIComponent(kind)}&target=${encodeURIComponent(target)}`

function Conclusion({ pt, sources }: { pt: ResearchPoint; sources: Source[] }) {
  const [open, setOpen] = useState(false)
  if (!pt.text) return null
  const body = <AiText text={pt.text} checks={pt.checks} sources={sources} />
  if (pt.consistency?.consistent === false) {
    return (
      <div>
        <Button type="link" size="small" style={{ padding: 0 }} onClick={() => setOpen(!open)}>
          {open ? '复核未通过（点击收起）' : '复核未通过（点击展开）'}
        </Button>
        {pt.consistency.reason && <div className="g-muted" style={{ fontSize: 12 }}>{pt.consistency.reason}</div>}
        {open && <div>{body}</div>}
      </div>
    )
  }
  return body
}

function PointRow({ pt, byId, aiSources }: { pt: ResearchPoint; byId: Map<number, DdSource>; aiSources: Source[] }) {
  const tag = STATUS_TAG[pt.status] ?? STATUS_TAG.missing
  const own = pt.sources.map((id) => byId.get(id)).filter((s): s is DdSource => !!s)
  const data = own.filter((s) => s.fields)
  const docs = own.filter((s) => !s.fields)
  return (
    <div data-testid="research-point" style={{ padding: '8px 0', borderTop: '1px solid rgba(127,127,127,.16)' }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
        <Tag color={tag.color} style={{ flex: 'none' }}>
          {tag.label}
        </Tag>
        <strong>{pt.title}</strong>
      </div>
      <div style={{ marginTop: 4 }}>
        <Conclusion pt={pt} sources={aiSources} />
        {pt.status === 'missing' && pt.missing && <div className="g-muted">缺少：{pt.missing}</div>}
        {pt.reason && <div className="g-muted" style={{ fontSize: 12 }}>{pt.reason}</div>}
        {data.map((s) => (
          <div key={s.id} style={{ fontSize: 12, marginTop: 4 }}>
            <span className="g-muted">[{s.id}] {s.title}</span>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0 16px' }}>
              {Object.entries(s.fields ?? {}).map(([k, v]) => (
                <span key={k}>
                  <span className="g-muted">{k}：</span>
                  {v == null || v === '' ? '—' : String(v)}
                </span>
              ))}
            </div>
          </div>
        ))}
        {docs.length > 0 && (
          <div className="g-muted" style={{ fontSize: 12, marginTop: 4 }}>
            出处：{docs.map((s) => `[${s.id}] ${s.title}`).join('；')}
          </div>
        )}
      </div>
    </div>
  )
}

function ReportBody({ report }: { report: ResearchReportRecord }) {
  const content = report.content
  if (!content) return null
  const sources = Array.isArray(report.sources) ? report.sources : []
  const byId = new Map(sources.map((s) => [s.id, s]))
  const aiSources = sources.map((s) => ({ ...s, keywords: [] })) as Source[]
  const titles = new Map(content.parts.flatMap((p) => p.points).map((p) => [p.id, p.title]))
  const mats = content.checklists?.materials ?? []
  const v = content.verification
  return (
    <div>
      {content.library_error && (
        <Alert type="warning" showIcon style={{ marginBottom: 8 }} title={`资料库检索暂时不可用：${content.library_error}`} />
      )}
      <section style={{ marginBottom: 12, padding: 12, border: '1px solid rgba(127,127,127,.24)', borderRadius: 8 }}>
        <h4 style={{ margin: '0 0 4px' }}>{content.summary?.title || '摘要'}</h4>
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
          children: p.points.map((pt) => <PointRow key={pt.id} pt={pt} byId={byId} aiSources={aiSources} />),
        }))}
      />
      {mats.length > 0 && (
        <div style={{ marginTop: 16 }} data-testid="research-checklists">
          <h4>建议去找的资料</h4>
          <Table
            size="small"
            pagination={false}
            rowKey={(r) => `${r.point}:${r.text}`}
            dataSource={mats}
            columns={[
              { title: '要点', dataIndex: 'point', width: 200, render: (x: string) => titles.get(x) ?? x },
              { title: '资料', dataIndex: 'text' },
              { title: '说明', dataIndex: 'note', render: (x: string | null) => x ?? '—' },
            ]}
          />
        </div>
      )}
      {v && typeof v.total === 'number' && (
        <div className="g-muted" style={{ fontSize: 12, marginTop: 8 }}>
          核对数字 {v.total} 个，通过 {v.verified ?? 0} 个，未通过 {v.unverified ?? 0} 个
          {v.removed ? `，已删除 ${v.removed} 处` : ''}
        </div>
      )}
    </div>
  )
}

export function ResearchReport({ kind, target, title }: { kind: ResearchKind; target: string; title: string }) {
  const qc = useQueryClient()
  const key = [kind, target]
  const detail = useQuery({
    queryKey: ['industry-research', 'detail', ...key],
    queryFn: () => api<ResearchDetail>(`/api/industry-research/detail?${q(kind, target)}`),
  })
  const status = useQuery({
    queryKey: ['industry-research', 'status', ...key],
    queryFn: () => api<ResearchStatus>(`/api/industry-research/status?${q(kind, target)}`),
    refetchInterval: (s) => (s.state.data?.state === 'running' ? 2000 : false),
  })
  const rows = [...(detail.data?.reports ?? [])].sort((a, b) =>
    a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : b.id - a.id,
  )
  const [picked, setPicked] = useState<number | undefined>()
  const selectedId = picked != null && rows.some((r) => r.id === picked) ? picked : rows[0]?.id
  const report = useQuery({
    queryKey: ['industry-research', 'report', selectedId],
    queryFn: () => api<ResearchReportRecord>(`/api/industry-research/reports/${selectedId}`),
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
    return (status.data.report_id === id ? status.data.error : null) ?? '上次生成被中断'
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
      void qc.invalidateQueries({ queryKey: ['industry-research', 'detail', kind, target] })
      void qc.invalidateQueries({ queryKey: ['archive'] })
      if (status.data?.report_id != null) {
        void qc.invalidateQueries({ queryKey: ['industry-research', 'report', status.data.report_id] })
        setPicked(status.data.report_id)
      }
      if (state === 'error') setNote(status.data?.error ?? '生成失败')
    }
    prev.current = state
  }, [status.data, qc, kind, target])

  // 从点击到整个流程结束都保持 starting，避免重复提交和弹出多个确认框
  const submit = async (confirmed: boolean) => {
    setStarting(true)
    setNote(null)
    let reask = false
    try {
      const r = await api<{ report_id: number }>('/api/industry-research/generate', {
        method: 'POST',
        body: JSON.stringify({ kind, target, confirmed }),
      })
      launched.current = r?.report_id ?? null
      await qc.invalidateQueries({ queryKey: ['industry-research', 'status', ...key] })
    } catch (e) {
      const x = e as { status?: number; field?: string }
      if (x.status === 409 && x.field === 'confirmed' && !confirmed) {
        reask = true
        void estimateThenSubmit(true)
      } else {
        setNote(err(e, '生成失败'))
        void qc.invalidateQueries({ queryKey: ['industry-research', 'status', ...key] })
      }
    } finally {
      if (!reask) setStarting(false)
    }
  }

  const estimateThenSubmit = async (force = false) => {
    setStarting(true)
    let est: ResearchEstimate
    try {
      est = await api<ResearchEstimate>(`/api/industry-research/estimate?${q(kind, target)}`)
    } catch (e) {
      setNote(err(e, '无法估算用量'))
      setStarting(false)
      return
    }
    if (est.needs_confirm || force) {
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
      await api(`/api/industry-research/reports/${selectedId}/export`, {
        method: 'POST',
        body: JSON.stringify({ format: fmt, dest: path, overwrite: over }),
      })
      setOverwrite(null)
      setExported(`已导出到 ${path}`)
    } catch (e) {
      const x = e as { status?: number; field?: string }
      if (x.status === 409 && x.field === 'dest') setOverwrite({ fmt, path, message: err(e) })
      else setNote(err(e))
    } finally {
      setExportBusy(false)
    }
  }

  const exportTo = (fmt: 'docx' | 'pdf', chosen: string) => {
    const p = chosen.trim()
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
    <section data-testid="research-report-area" style={{ marginTop: 16 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: 8 }}>
        <h4 style={{ margin: 0 }}>{title} AI 研究报告</h4>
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
        {rec && <span className="g-muted" style={{ fontSize: 12 }}>更新于 {when(rec.created_at)}</span>}
      </div>

      {running && (
        <Alert type="info" showIcon style={{ marginBottom: 8 }} title={progress ? `正在生成：${progress}` : '正在生成…'} description="离开本页不影响生成。" />
      )}
      {note && <Alert type="warning" showIcon style={{ marginBottom: 8 }} title={note} />}

      {exportFmt && (
        <Space.Compact style={{ width: '100%', marginBottom: 8 }}>
          <Input
            aria-label="保存位置"
            placeholder={`保存位置，例如 C:\\Users\\我\\Desktop\\行业研究.${exportFmt}`}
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
