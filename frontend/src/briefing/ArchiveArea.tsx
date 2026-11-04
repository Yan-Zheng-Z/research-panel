import { useState } from 'react'
import { Alert, Button, Empty, Popconfirm, Skeleton } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type { BriefingRecord } from '../api/types'
import { mdHm } from '../format'
import { BriefingView } from './BriefingView'

/** 资料库归档区里的一条（后端 briefing/archive.py） */
export type ArchiveItem = { id: number; kind: string; ref: string; title: string; archived_at: string }

const noop = () => {}

/** 归档区：列出归档的晨报，可只读查看、恢复到晨报列表、彻底删除 */
export function ArchiveArea({ onRestored }: { onRestored: (day: string) => void }) {
  const qc = useQueryClient()
  const [viewing, setViewing] = useState<number | null>(null)
  const list = useQuery({
    queryKey: ['library-archive', 'briefing'],
    queryFn: () => api<ArchiveItem[]>('/api/library/archive?kind=briefing'),
    retry: false,
  })
  const detail = useQuery({
    queryKey: ['library-archive-item', viewing],
    queryFn: () => api<ArchiveItem & { payload: BriefingRecord }>(`/api/library/archive/${viewing}`),
    enabled: viewing != null,
    retry: false,
  })
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['library-archive'] })
    void qc.invalidateQueries({ queryKey: ['briefings'] })
  }
  const restore = useMutation({
    mutationFn: (item: ArchiveItem) => api(`/api/library/archive/${item.id}/restore`, { method: 'POST' }),
    onSuccess: (_data, item) => {
      refresh()
      void qc.invalidateQueries({ queryKey: ['briefing', item.ref] })
      setViewing(null)
      onRestored(item.ref)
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
  const items = Array.isArray(list.data) ? list.data : []

  if (viewing != null) {
    return (
      <div data-testid="archive-viewer">
        <Button size="small" style={{ marginBottom: 8 }} onClick={() => setViewing(null)}>
          返回归档区
        </Button>
        {detail.data ? (
          <BriefingView
            record={detail.data.payload}
            generating={false}
            busy={false}
            canRegenerate={false}
            generateError={null}
            actionError={null}
            onRegenerate={noop}
            onStrip={noop}
            onRestore={noop}
            readOnly
          />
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
        归档的晨报已去掉所有未核实数字，属于资料库的一部分；可以恢复到晨报列表，或彻底删除。
      </div>
      {error && (
        <Alert type="error" showIcon title={error instanceof Error ? error.message : String(error)} style={{ marginBottom: 8 }} />
      )}
      {list.isPending ? (
        <Skeleton active paragraph={{ rows: 3 }} />
      ) : items.length === 0 ? (
        <Empty description="归档区还没有晨报" />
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
            <Button size="small" loading={restore.isPending && restore.variables?.id === item.id} onClick={() => restore.mutate(item)}>
              恢复
            </Button>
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
