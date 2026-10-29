import { useState } from 'react'
import { Button, Tag } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import { KIND_LABEL, type Instrument, type PositionRow, type WatchItem } from '../api/types'
import { invalidateLedger } from '../format'
import { useSelection } from '../state/selection'
import { AddInstrumentDialog } from './AddInstrumentDialog'

function Row({ inst, closed, onRemove }: { inst: Instrument; closed?: boolean; onRemove?: () => void }) {
  const { selected, select } = useSelection()
  const active = selected?.id === inst.id
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => select(inst)}
      onKeyDown={(e) => e.key === 'Enter' && select(inst)}
      style={{
        cursor: 'pointer',
        padding: '4px 6px',
        borderRadius: 4,
        opacity: closed ? 0.5 : 1,
        background: active ? 'rgba(22,119,255,0.12)' : undefined,
        display: 'flex',
        alignItems: 'center',
        gap: 4,
      }}
    >
      <span style={{ flex: 1, minWidth: 0 }}>
        {inst.name} <span style={{ color: '#8c8c8c' }}>{inst.code}</span>
      </span>
      <Tag style={{ margin: 0 }}>{KIND_LABEL[inst.kind]}</Tag>
      {closed && <Tag style={{ margin: 0 }}>已清仓</Tag>}
      {onRemove && (
        <Button
          size="small"
          type="text"
          onClick={(e) => {
            e.stopPropagation()
            onRemove()
          }}
        >
          取消关注
        </Button>
      )}
    </div>
  )
}

export function InstrumentList() {
  const qc = useQueryClient()
  const [adding, setAdding] = useState(false)
  const positions = useQuery({ queryKey: ['positions'], queryFn: () => api<PositionRow[]>('/api/positions') })
  const watch = useQuery({ queryKey: ['watchlist'], queryFn: () => api<WatchItem[]>('/api/watchlist') })
  const unwatch = useMutation({
    mutationFn: (id: number) => api('/api/watchlist/' + id, { method: 'DELETE' }),
    onSuccess: () => invalidateLedger(qc),
  })

  const rows = Array.isArray(positions.data) ? positions.data : []
  const watchList = Array.isArray(watch.data) ? watch.data : []
  const groups = new Map<string, PositionRow[]>()
  for (const r of rows) groups.set(r.account.name, [...(groups.get(r.account.name) ?? []), r])

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <h3 style={{ margin: 0 }}>我的标的</h3>
        <Button size="small" type="primary" onClick={() => setAdding(true)}>
          添加标的
        </Button>
      </div>
      <h4 style={{ margin: '12px 0 4px' }}>持仓</h4>
      {groups.size === 0 && <div style={{ color: '#8c8c8c' }}>暂无持仓</div>}
      {[...groups].map(([account, list]) => (
        <div key={account}>
          <div style={{ color: '#8c8c8c', fontSize: 12, margin: '6px 0 2px' }}>{account}</div>
          {list.map((p) => (
            <Row key={p.instrument.id} inst={p.instrument} closed={p.closed} />
          ))}
        </div>
      ))}
      <h4 style={{ margin: '12px 0 4px' }}>关注</h4>
      {watchList.length === 0 && <div style={{ color: '#8c8c8c' }}>暂无关注</div>}
      {watchList.map((w) => (
        <Row key={w.id} inst={w} onRemove={() => unwatch.mutate(w.id)} />
      ))}
      <AddInstrumentDialog open={adding} onClose={() => setAdding(false)} />
    </div>
  )
}
