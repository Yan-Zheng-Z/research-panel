import { useState } from 'react'
import { Button, Popconfirm, Tag } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import { KIND_LABEL, type Instrument, type PositionRow, type Settle, type WatchItem } from '../api/types'
import { invalidateLedger } from '../format'
import { useSelection } from '../state/selection'
import { AddInstrumentDialog } from './AddInstrumentDialog'
import { SettleTag } from './SettleTag'

type RowProps = {
  inst: Instrument
  closed?: boolean
  onRemove?: () => void
  /** 持仓行：删除前二次确认的文字 */
  confirm?: string
  settle?: Settle
}

function Row({ inst, closed, onRemove, confirm, settle }: RowProps) {
  const { selected, select } = useSelection()
  const active = selected?.id === inst.id
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => select(inst)}
      onKeyDown={(e) => e.key === 'Enter' && select(inst)}
      className={active ? 'g-row on' : 'g-row'}
      style={{ cursor: 'pointer', opacity: closed ? 0.5 : 1 }}
    >
      {/* 两行：名称 + 代码；标签 + 操作。左栏窄时名称不会被标签挤成一列 */}
      <div style={{ overflowWrap: 'anywhere' }}>
        {inst.name} <span className="g-muted">{inst.code}</span>
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexWrap: 'wrap', marginTop: 4 }}>
      <Tag style={{ margin: 0 }}>{KIND_LABEL[inst.kind]}</Tag>
      <SettleTag settle={settle} />
      {closed && <Tag style={{ margin: 0 }}>已清仓</Tag>}
      <span style={{ flex: 1 }} />
      {onRemove && confirm && (
        <span onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
          <Popconfirm title={confirm} okText="确认移除" cancelText="取消" okButtonProps={{ danger: true }} onConfirm={onRemove}>
            <Button size="small" type="text">
              移除
            </Button>
          </Popconfirm>
        </span>
      )}
      {onRemove && !confirm && (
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
  const removeHolding = useMutation({
    mutationFn: (p: PositionRow) =>
      api(`/api/positions/${p.instrument.id}?account_id=${p.account.id}`, { method: 'DELETE' }),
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
      {groups.size === 0 && <div className="g-muted">暂无持仓</div>}
      {[...groups].map(([account, list]) => (
        <div key={account}>
          <div className="g-muted" style={{ fontSize: 12, margin: '10px 0 4px' }}>{account}</div>
          {list.map((p) => (
            <Row
              key={p.instrument.id}
              inst={p.instrument}
              closed={p.closed}
              settle={p.settle}
              onRemove={() => removeHolding.mutate(p)}
              confirm={`删除「${p.instrument.name}」在「${p.account.name}」下的全部流水？删除后不能恢复。`}
            />
          ))}
        </div>
      ))}
      <h4 style={{ margin: '12px 0 4px' }}>关注</h4>
      {watchList.length === 0 && <div className="g-muted">暂无关注</div>}
      {watchList.map((w) => (
        <Row key={w.id} inst={w} settle={w.settle} onRemove={() => unwatch.mutate(w.id)} />
      ))}
      <AddInstrumentDialog open={adding} onClose={() => setAdding(false)} />
    </div>
  )
}
