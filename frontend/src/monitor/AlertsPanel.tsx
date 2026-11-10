import { Button } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type { AlertsData, Block } from '../api/types'
import { mdHm } from '../format'

export function BlockMeta({ block }: { block: Block<unknown> | undefined }) {
  if (!block) return null
  return (
    <span className="g-muted" style={{ fontSize: 12, fontWeight: 400 }}>
      更新于 {mdHm(block.fetched_at)}
      {block.stale && (
        <span data-testid="stale-hint" style={{ color: '#d48806', marginLeft: 6 }}>
          数据已过期，请先刷新持仓行情
        </span>
      )}
    </span>
  )
}

/** 提醒列表：未读加粗，可标为已读 */
export function AlertsPanel() {
  const qc = useQueryClient()
  const query = useQuery({
    queryKey: ['monitor-alerts'],
    queryFn: () => api<Block<AlertsData>>('/api/monitor/alerts'),
    retry: false,
  })
  const read = useMutation({
    mutationFn: (ids?: number[]) =>
      api('/api/monitor/alerts/read', { method: 'POST', body: JSON.stringify(ids ? { ids } : {}) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['monitor-alerts'] }),
  })
  const items = query.data?.data?.items ?? []
  const unread = query.data?.data?.unread ?? 0
  return (
    <section data-section="alerts" style={{ marginBottom: 20 }}>
      <h3 style={{ margin: '0 0 8px', display: 'flex', alignItems: 'baseline', gap: 8 }}>
        提醒{unread > 0 && <span style={{ fontSize: 12, color: '#cf1322' }}>{unread} 条未读</span>}
        {query.data && (
          <span className="g-muted" style={{ fontSize: 12, fontWeight: 400 }}>
            更新于 {mdHm(query.data.fetched_at ?? new Date(query.dataUpdatedAt + 8 * 3600 * 1000).toISOString())}
          </span>
        )}
        {unread > 0 && (
          <Button size="small" style={{ marginLeft: 'auto' }} loading={read.isPending} onClick={() => read.mutate(undefined)}>
            全部标为已读
          </Button>
        )}
      </h3>
      {query.isError && <div style={{ color: '#cf1322' }}>提醒读取失败：{(query.error as Error).message}</div>}
      {query.data && items.length === 0 && <div className="g-muted">暂无提醒</div>}
      {items.map((a) => {
        const isUnread = a.read_at == null
        return (
          <div
            key={a.id}
            data-testid="alert-row"
            data-unread={isUnread}
            style={{ display: 'flex', gap: 8, alignItems: 'baseline', padding: '6px 0', borderTop: '1px solid rgba(127, 127, 127, 0.16)', fontSize: 14 }}
          >
            <span className="g-muted" style={{ width: 90, flex: 'none', fontSize: 12 }}>
              {mdHm(a.created_at)}
            </span>
            <span style={{ flex: 1, minWidth: 0, fontWeight: isUnread ? 700 : 400 }}>
              {a.title}
              {a.body && <span className="g-muted" style={{ fontWeight: 400 }}> · {a.body}</span>}
            </span>
            {isUnread && (
              <Button size="small" type="link" disabled={read.isPending} onClick={() => read.mutate([a.id])}>
                标为已读
              </Button>
            )}
          </div>
        )
      })}
    </section>
  )
}
