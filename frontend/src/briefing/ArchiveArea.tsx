import { useState } from 'react'
import { Alert, Button, Empty, Popconfirm, Skeleton } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type { BriefingRecord, ReportRecord } from '../api/types'
import { mdHm } from '../format'
import { BriefingView } from './BriefingView'
import { ReportView } from './ReportView'

/** 资料库归档区里的一条（后端 briefing/archive.py） */
export type ArchiveItem = { id: number; kind: string; ref: string; title: string; archived_at: string }

/** 归档区里的三类报告：后端 kind → 界面名 */
const KIND_LABEL: Record<string, string> = { briefing: '晨报', midday: '午报', close: '复盘', dd: '尽调', industry: '行业研究' }
const KNOWN_KINDS = new Set(Object.keys(KIND_LABEL))
export type ArchiveKind = 'briefing' | 'midday' | 'close'

const noop = () => {}

/** 尽调归档里的一条出处，与导出文件的“出处”行一致（后端 library/export.source_line） */
type DdCitation = { id: number; title?: string | null; time?: string | null; url?: string | null; page?: number | null }
type DdPayload = { text: string; citations?: DdCitation[] }
const citationLine = (c: DdCitation) =>
  [`[${c.id}]`, c.title || '资料', c.page ? `第 ${c.page} 页` : '', c.url ?? '', c.time ?? ''].filter(Boolean).join(' ')

function DdArchived({ payload }: { payload: DdPayload }) {
  const cites = Array.isArray(payload.citations) ? payload.citations : []
  return (
    <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
      <div>{payload.text}</div>
      {cites.length > 0 && (
        <>
          <h4 style={{ margin: '12px 0 4px' }}>出处</h4>
          {cites.map((c) => (
            <div key={c.id} className="g-muted" style={{ fontSize: 12 }}>
              {citationLine(c)}
            </div>
          ))}
        </>
      )}
    </div>
  )
}

/** 归档区：列出归档的晨报 / 午报 / 复盘，可只读查看、恢复到各自的列表、彻底删除 */
export function ArchiveArea({
  onRestored,
  onOpenIndustryResearch,
}: {
  onRestored: (day: string, kind: ArchiveKind) => void
  /** 行业研究归档条目的“打开”：ref 为 <对象类型>:<对象>:<报告id> */
  onOpenIndustryResearch?: (kind: string, target: string) => void
}) {
  const qc = useQueryClient()
  const [viewing, setViewing] = useState<number | null>(null)
  const list = useQuery({
    queryKey: ['library-archive', 'all'],
    queryFn: () => api<ArchiveItem[]>('/api/library/archive'),
    retry: false,
  })
  const detail = useQuery({
    queryKey: ['library-archive-item', viewing],
    queryFn: () => api<ArchiveItem & { payload: BriefingRecord | ReportRecord | DdPayload }>(`/api/library/archive/${viewing}`),
    enabled: viewing != null,
    retry: false,
  })
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['library-archive'] })
    void qc.invalidateQueries({ queryKey: ['briefings'] })
    void qc.invalidateQueries({ queryKey: ['reports'] })
  }
  const restore = useMutation({
    mutationFn: (item: ArchiveItem) => api(`/api/library/archive/${item.id}/restore`, { method: 'POST' }),
    onSuccess: (_data, item) => {
      refresh()
      void qc.invalidateQueries({ queryKey: item.kind === 'briefing' ? ['briefing', item.ref] : ['report', item.kind, item.ref] })
      setViewing(null)
      onRestored(item.ref, item.kind as ArchiveKind)
    },
  })
  const remove = useMutation({
    mutationFn: (item: ArchiveItem) => api(`/api/library/archive/${item.id}`, { method: 'DELETE' }),
    onSuccess: () => {
      refresh()
      setViewing(null)
    },
  })
  const error = restore.error ?? remove.error
  const items = (Array.isArray(list.data) ? list.data : []).filter((item) => KNOWN_KINDS.has(item.kind))

  if (viewing != null) {
    return (
      <div data-testid="archive-viewer">
        <Button size="small" style={{ marginBottom: 8 }} onClick={() => setViewing(null)}>
          返回归档区
        </Button>
        {detail.data ? (
          detail.data.kind === 'briefing' ? (
            <BriefingView
              record={detail.data.payload as BriefingRecord}
              generating={false}
              busy={false}
              canRegenerate={false}
              generateError={null}
              actionError={null}
              onRegenerate={noop}
              readOnly
            />
          ) : detail.data.kind === 'dd' || detail.data.kind === 'industry' ? (
            <DdArchived payload={detail.data.payload as DdPayload} />
          ) : (
            <ReportView
              record={detail.data.payload as ReportRecord}
              kind={detail.data.kind === 'close' ? 'close' : 'midday'}
              generating={false}
              busy={false}
              canRegenerate={false}
              generateError={null}
              actionError={null}
              onRegenerate={noop}
              readOnly
            />
          )
        ) : (
          <Skeleton active paragraph={{ rows: 6 }} />
        )}
      </div>
    )
  }

  return (
    <section data-testid="archive-area">
      <h3 style={{ margin: '0 0 4px' }}>归档区</h3>
      <div className="g-muted" style={{ fontSize: 12, marginBottom: 12 }}>
        归档的晨报、午报和复盘只含已核实数字，与 AI 检索隔离：只有你手动加入 AI 工作区时才会被分析。可以恢复到各自的列表，或彻底删除。
      </div>
      {error && (
        <Alert type="error" showIcon title={error instanceof Error ? error.message : String(error)} style={{ marginBottom: 8 }} />
      )}
      {list.isPending ? (
        <Skeleton active paragraph={{ rows: 3 }} />
      ) : items.length === 0 ? (
        <Empty description="归档区还没有报告" />
      ) : (
        items.map((item) => (
          <div
            key={item.id}
            data-testid="archive-row"
            style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '8px 0', borderTop: '1px solid rgba(127, 127, 127, 0.16)' }}
          >
            <span style={{ flex: 1 }}>{item.title}</span>
            <span className="g-muted" style={{ fontSize: 12 }}>
              归档于 {mdHm(item.archived_at)}
            </span>
            <Button size="small" onClick={() => setViewing(item.id)}>
              查看
            </Button>
            {item.kind === 'industry' && onOpenIndustryResearch && (
              <Button
                size="small"
                onClick={() => {
                  const parts = item.ref.split(':')
                  if (parts.length >= 3) onOpenIndustryResearch(parts[0], parts.slice(1, -1).join(':'))
                }}
              >
                打开
              </Button>
            )}
            {item.kind !== 'dd' && item.kind !== 'industry' && (
              <Button size="small" loading={restore.isPending && restore.variables?.id === item.id} onClick={() => restore.mutate(item)}>
                恢复
              </Button>
            )}
            <Popconfirm
              title="彻底删除这份归档？"
              description="连同历史版本一起删除，不能恢复。"
              okText="彻底删除"
              okButtonProps={{ danger: true }}
              cancelText="取消"
              onConfirm={() => remove.mutate(item)}
            >
              <Button size="small" danger>
                彻底删除
              </Button>
            </Popconfirm>
          </div>
        ))
      )}
    </section>
  )
}
