import { useState } from 'react'
import { Alert, Button, Card, Popconfirm, Table, Tooltip } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import { KIND_LABEL, TX_LABEL, type Account, type PositionRow, type Transaction } from '../api/types'
import { invalidateLedger, money, qty } from '../format'
import { useSelection } from '../state/selection'
import { TransactionDialog } from './TransactionDialog'

const HINT = '摊薄成本：把卖出收回的钱和分红都算进成本，与券商 App 显示一致。持仓均价：只按买入价格平均。'

export function PositionPanel() {
  const { selected } = useSelection()
  const qc = useQueryClient()
  const [adding, setAdding] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const id = selected?.id

  const positions = useQuery({ queryKey: ['positions'], queryFn: () => api<PositionRow[]>('/api/positions') })
  const txs = useQuery({
    queryKey: ['transactions', id],
    queryFn: () => api<Transaction[]>('/api/transactions?instrument_id=' + id),
    enabled: id !== undefined,
  })
  const accounts = useQuery({ queryKey: ['accounts'], queryFn: () => api<Account[]>('/api/accounts') })

  const remove = useMutation({
    mutationFn: (txId: number) => api('/api/transactions/' + txId, { method: 'DELETE' }),
    onSuccess: () => {
      setError(null)
      invalidateLedger(qc)
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : '删除失败'),
  })

  if (!selected) return null
  const rows = (Array.isArray(positions.data) ? positions.data : []).filter((p) => p.instrument.id === selected.id)
  const txList = Array.isArray(txs.data) ? txs.data : []
  const accountName = (aid: number) =>
    (Array.isArray(accounts.data) ? accounts.data : []).find((a) => a.id === aid)?.name ?? String(aid)

  return (
    <div style={{ padding: 16, overflow: 'auto', height: '100%', boxSizing: 'border-box' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 12 }}>
        <h3 style={{ margin: 0 }}>
          {selected.name}（{selected.code}）· {KIND_LABEL[selected.kind]}
        </h3>
        <Button type="primary" onClick={() => setAdding(true)}>
          录入流水
        </Button>
      </div>
      {rows.length === 0 && <div style={{ color: 'var(--ink-2)', marginBottom: 12 }}>暂无持仓，点击“录入流水”添加。</div>}
      {rows.map((p) => (
        <Card key={p.account.id} size="small" title={p.account.name + (p.closed ? '（已清仓）' : '')} style={{ marginBottom: 12 }}>
          <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap' }}>
            <div>数量：{qty(p.quantity)}</div>
            <div>
              摊薄成本：{money(p.diluted_unit)}
              <Tooltip title={HINT}>
                <span role="img" aria-label="成本说明" style={{ marginLeft: 4, cursor: 'help', color: 'var(--accent)' }}>
                  (?)
                </span>
              </Tooltip>
            </div>
            <div>持仓均价：{money(p.avg_unit)}</div>
            <div>已实现盈亏：{money(p.realized_pnl)}</div>
          </div>
        </Card>
      ))}
      {error && <Alert role="alert" type="error" showIcon title={error} style={{ marginBottom: 12 }} />}
      <Table<Transaction>
        size="small"
        rowKey="id"
        pagination={false}
        dataSource={txList}
        locale={{ emptyText: '暂无流水' }}
        columns={[
          { title: '日期', dataIndex: 'trade_date', render: (v: string | null) => v ?? '—' },
          { title: '账户', dataIndex: 'account_id', render: (v: number) => accountName(v) },
          { title: '类型', dataIndex: 'type', render: (v: Transaction['type'], r) => TX_LABEL[v] + (r.is_dca ? '（定投）' : '') },
          { title: '数量', dataIndex: 'quantity', render: (v: string | null) => qty(v) },
          { title: '价格', dataIndex: 'price', render: (v: string | null) => money(v) },
          { title: '金额', dataIndex: 'amount', render: (v: string | null) => money(v) },
          { title: '手续费', dataIndex: 'fee', render: (v: string | null) => money(v) },
          { title: '比例', dataIndex: 'ratio', render: (v: string | null) => qty(v) },
          {
            title: '操作',
            render: (_, r) => (
              <Popconfirm title="确定删除这条流水？" okText="删除" cancelText="取消" onConfirm={() => remove.mutate(r.id)}>
                <Button size="small" type="link" danger>
                  删除
                </Button>
              </Popconfirm>
            ),
          },
        ]}
      />
      <TransactionDialog open={adding} instrument={selected} onClose={() => setAdding(false)} />
    </div>
  )
}
