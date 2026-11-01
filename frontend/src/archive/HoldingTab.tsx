import { useState } from 'react'
import { Alert, Button, Card, Popconfirm, Table, Tooltip } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import { TX_LABEL, type Account, type HoldingRow, type Instrument, type PriceKind, type Transaction } from '../api/types'
import { invalidateLedger, mdHm, money, pnlColor, qty } from '../format'
import { TransactionDialog } from '../ledger/TransactionDialog'

const HINT = '摊薄成本：把卖出收回的钱和分红都算进成本，与券商 App 显示一致。持仓均价：只按买入价格平均。'
const KIND_TEXT: Record<PriceKind, string> = { realtime: '实时', close: '收盘', nav: '净值', estimate: '估算' }

/** 净值 / 估算价按 4 位小数显示，其余 2 位 */
const priceText = (v: string | null, kind: PriceKind | null) =>
  v != null && v !== '' && (kind === 'nav' || kind === 'estimate') && Number.isFinite(Number(v)) ? Number(v).toFixed(4) : money(v)

const signed = (v: string | null, text: string) => (v != null && Number(v) > 0 ? '+' + text : text)

export function HoldingTab({ instrument }: { instrument: Instrument }) {
  const qc = useQueryClient()
  const [adding, setAdding] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const id = instrument.id
  // 场外基金的单位成本按净值口径显示 4 位小数
  const unitKind: PriceKind | null = instrument.kind === 'fund' ? 'nav' : null

  const holding = useQuery({ queryKey: ['holding', id], queryFn: () => api<HoldingRow[]>(`/api/archive/${id}/holding`) })
  const txs = useQuery({ queryKey: ['transactions', id], queryFn: () => api<Transaction[]>('/api/transactions?instrument_id=' + id) })
  const accounts = useQuery({ queryKey: ['accounts'], queryFn: () => api<Account[]>('/api/accounts') })

  const remove = useMutation({
    mutationFn: (txId: number) => api('/api/transactions/' + txId, { method: 'DELETE' }),
    onSuccess: () => {
      setError(null)
      invalidateLedger(qc)
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : '删除失败'),
  })

  const rows = Array.isArray(holding.data) ? holding.data : []
  const txList = Array.isArray(txs.data) ? txs.data : []
  const accountName = (aid: number) => (Array.isArray(accounts.data) ? accounts.data : []).find((a) => a.id === aid)?.name ?? String(aid)

  return (
    <div>
      <div style={{ marginBottom: 12 }}>
        <Button type="primary" onClick={() => setAdding(true)}>
          录入流水
        </Button>
      </div>
      {rows.length === 0 && <div className="g-muted" style={{ marginBottom: 12 }}>暂无持仓，点击“录入流水”添加。</div>}
      {rows.map((p) => {
        const hasPnl = p.floating_pnl != null && p.floating_pnl !== ''
        return (
          <Card key={p.account.id} size="small" title={p.account.name} style={{ marginBottom: 12 }}>
            <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap' }}>
              <div>数量：{qty(p.quantity)}</div>
              <div>
                摊薄成本：{priceText(p.diluted_unit, unitKind)}
                <Tooltip title={HINT}>
                  <span role="img" aria-label="成本说明" style={{ marginLeft: 4, cursor: 'help', color: 'var(--accent)' }}>
                    (?)
                  </span>
                </Tooltip>
              </div>
              <div>持仓均价：{priceText(p.avg_unit, unitKind)}</div>
              <div>
                <span>{`现价：${priceText(p.price, p.price_kind)}`}</span>
                {p.price != null && p.price_kind && (
                  <span className="g-muted" style={{ marginLeft: 6, fontSize: 12 }}>
                    <span style={{ border: '1px solid currentColor', borderRadius: 4, padding: '0 4px' }}>{KIND_TEXT[p.price_kind]}</span>
                    {p.price_as_of && <span style={{ marginLeft: 4 }}>{mdHm(p.price_as_of)}</span>}
                  </span>
                )}
              </div>
              <div>{`市值：${money(p.market_value)}`}</div>
              <div style={{ color: pnlColor(p.floating_pnl) }}>
                {hasPnl ? (
                  <>
                    <span>浮动盈亏：</span>
                    <span>{`${signed(p.floating_pnl, money(p.floating_pnl))}（${signed(p.floating_pnl_pct, money(p.floating_pnl_pct))}%）`}</span>
                  </>
                ) : (
                  '浮动盈亏：—'
                )}
              </div>
              <div>持有天数：{p.holding_days != null ? <span>{p.holding_days} 天</span> : '—'}</div>
            </div>
          </Card>
        )
      })}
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
          {
            title: instrument.kind === 'fund' ? '净值' : '价格',
            dataIndex: 'price',
            render: (v: string | null) => priceText(v, unitKind),
          },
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
      <TransactionDialog open={adding} instrument={instrument} onClose={() => setAdding(false)} />
    </div>
  )
}
