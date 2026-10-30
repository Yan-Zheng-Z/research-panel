import { Button, Card, message } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import type { Instrument, SearchHit, SearchResult } from '../../api/types'
import { invalidateLedger } from '../../format'
import { DataBlock } from '../DataBlock'
import { useBlock } from '../useBlock'

type Manager = {
  name: string
  company: string
  tenure: string
  aum: string
  best_return: string
  funds: { fund_code: string; fund_name: string }[]
}

function FundRow({ code, name }: { code: string; name: string }) {
  const qc = useQueryClient()
  const search = useQuery({
    queryKey: ['instrument-search', code],
    queryFn: () => api<SearchResult>('/api/instruments/search?q=' + encodeURIComponent(code)),
    staleTime: 60_000,
  })
  const hit: SearchHit | undefined = search.data?.items.find((h) => h.code === code && (h.kind === 'fund' || h.kind === 'etf'))
  const add = useMutation({
    mutationFn: (h: SearchHit) => api('/api/watchlist', { method: 'POST', body: JSON.stringify({ kind: h.kind, code: h.code, name: h.name }) }),
    onSuccess: () => {
      invalidateLedger(qc)
      void message.success('已加入关注')
    },
    onError: (e) => void message.error(e instanceof ApiError ? e.message : '加入关注失败'),
  })
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '2px 0' }}>
      <span style={{ minWidth: 70 }}>{code}</span>
      <span style={{ flex: 1 }}>{name}</span>
      <Button size="small" disabled={!hit} loading={add.isPending} onClick={() => hit && add.mutate(hit)}>
        加入关注
      </Button>
    </div>
  )
}

export function ManagerTab({ instrument }: { instrument: Instrument }) {
  const managers = useBlock<Manager[]>(instrument.id, 'managers')
  return (
    <DataBlock title="现任基金经理" block={managers.block} onRetry={() => void managers.refresh()}>
      {(rows) =>
        rows.length === 0 ? (
          <div className="g-muted">暂无</div>
        ) : (
          <div>
            <div className="g-muted" style={{ fontSize: 12, marginBottom: 8 }}>仅显示现任信息</div>
            {rows.map((m, i) => (
              <Card key={`${m.name}|${m.company}|${i}`} size="small" title={m.name} style={{ marginBottom: 12 }}>
                <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap', marginBottom: 8 }}>
                  <span>所属公司：{m.company || '—'}</span>
                  <span>累计从业时间：{m.tenure || '—'}</span>
                  <span>现任管理规模：{m.aum || '—'}</span>
                  <span>现任最佳回报：{m.best_return || '—'}</span>
                </div>
                <strong style={{ fontSize: 13 }}>现任管理的基金</strong>
                {m.funds.length === 0 ? (
                  <div className="g-muted">暂无</div>
                ) : (
                  m.funds.map((f) => <FundRow key={f.fund_code} code={f.fund_code} name={f.fund_name} />)
                )}
              </Card>
            ))}
          </div>
        )
      }
    </DataBlock>
  )
}
