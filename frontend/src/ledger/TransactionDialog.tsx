import { useState, type ReactNode } from 'react'
import { Alert, Button, Checkbox, Form, Input, Modal, Select } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import { TX_LABEL, type Account, type Instrument, type TxType } from '../api/types'
import { invalidateLedger } from '../format'

type FieldKey = 'trade_date' | 'quantity' | 'price' | 'amount' | 'fee' | 'ratio'

const FIELD_LABEL: Record<FieldKey, string> = {
  trade_date: '交易日期',
  quantity: '数量',
  price: '价格',
  amount: '金额',
  fee: '手续费',
  ratio: '拆分比例',
}

// 与后端规则一致：每种类型需要的字段
const FIELDS: Record<TxType, FieldKey[]> = {
  INITIAL: ['quantity', 'price', 'trade_date'],
  BUY: ['trade_date', 'quantity', 'price', 'fee'],
  SELL: ['trade_date', 'quantity', 'price', 'fee'],
  DIVIDEND_CASH: ['trade_date', 'amount'],
  DIVIDEND_REINVEST: ['trade_date', 'quantity', 'price'],
  SPLIT: ['trade_date', 'ratio'],
}

// 场外基金（支付宝等）买卖按"金额 + 份额"录入，每笔由后端换算成交净值
const FUND_FIELDS: Partial<Record<TxType, FieldKey[]>> = {
  BUY: ['trade_date', 'amount', 'quantity', 'fee'],
  SELL: ['trade_date', 'quantity', 'amount', 'fee'],
}

const FUND_LABEL: Partial<Record<TxType, Partial<Record<FieldKey, string>>>> = {
  INITIAL: { quantity: '持有份额', price: '成本价（单位净值）' },
  BUY: { amount: '买入金额（元，含手续费）', quantity: '确认份额', fee: '手续费（元）' },
  SELL: { quantity: '卖出份额', amount: '到账金额（元，已扣手续费）', fee: '手续费（元）' },
  DIVIDEND_REINVEST: { quantity: '再投资份额', price: '再投资净值' },
}

function fieldsFor(type: TxType, kind: Instrument['kind'] | undefined): FieldKey[] {
  return (kind === 'fund' && FUND_FIELDS[type]) || FIELDS[type]
}

function labelFor(f: FieldKey, type: TxType, kind: Instrument['kind'] | undefined): string {
  return (kind === 'fund' && FUND_LABEL[type]?.[f]) || FIELD_LABEL[f]
}

/** 基金按金额录入时，提示折合的成交净值 */
function navHint(type: TxType, v: Record<FieldKey, string>): string | null {
  const amount = Number(v.amount)
  const shares = Number(v.quantity)
  const fee = v.fee.trim() === '' ? 0 : Number(v.fee)
  if (!(amount > 0) || !(shares > 0) || !Number.isFinite(fee)) return null
  const nav = type === 'BUY' ? (amount - fee) / shares : (amount + fee) / shares
  return nav > 0 ? `折合成交净值约 ${nav.toFixed(4)}` : null
}

const EMPTY: Record<FieldKey, string> ={ trade_date: '', quantity: '', price: '', amount: '', fee: '', ratio: '' }

type Props = { open: boolean; instrument: Instrument | null; onClose: () => void }

export function TransactionDialog({ open, instrument, onClose }: Props) {
  const qc = useQueryClient()
  const [type, setType] = useState<TxType>('BUY')
  const [pickedAccount, setAccountId] = useState<number | undefined>()
  const [values, setValues] = useState<Record<FieldKey, string>>(EMPTY)
  const [isDca, setIsDca] = useState(false)
  const [note, setNote] = useState('')
  const [newAccount, setNewAccount] = useState('')
  const [error, setError] = useState<{ message: string; field?: string } | null>(null)

  const accounts = useQuery({
    queryKey: ['accounts'],
    queryFn: () => api<Account[]>('/api/accounts'),
    enabled: open,
  })
  const accountList = Array.isArray(accounts.data) ? accounts.data : []
  const accountId = pickedAccount ?? accountList[0]?.id
  const kind = instrument?.kind
  const fields = fieldsFor(type, kind)
  const hint = kind === 'fund' && FUND_FIELDS[type] ? navHint(type, values) : null

  const reset = () => {
    setValues(EMPTY)
    setIsDca(false)
    setNote('')
    setError(null)
  }

  const addAccount = useMutation({
    mutationFn: (name: string) => api<Account>('/api/accounts', { method: 'POST', body: JSON.stringify({ name }) }),
    onSuccess: (acc) => {
      void qc.invalidateQueries({ queryKey: ['accounts'] })
      setAccountId(acc.id)
      setNewAccount('')
      setError(null)
    },
    onError: (e) =>
      setError(e instanceof ApiError ? { message: e.message, field: 'account' } : { message: '操作失败' }),
  })

  const submit = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = {
        instrument_id: instrument!.id,
        account_id: accountId,
        type,
        is_dca: type === 'BUY' && isDca,
        note,
      }
      for (const f of fields) if (values[f].trim() !== '') body[f] = values[f].trim()
      return api('/api/transactions', { method: 'POST', body: JSON.stringify(body) })
    },
    onSuccess: () => {
      invalidateLedger(qc)
      reset()
      onClose()
    },
    onError: (e) =>
      setError(e instanceof ApiError ? { message: e.message, field: e.field } : { message: '操作失败' }),
  })

  // 422 的 field 与表单上的某一项对应时显示在该项下面，否则显示为表单顶部提示
  const inline = new Set<string>(['type', 'account', ...fields])
  const fieldError = (name: string) => (error?.field === name ? error.message : undefined)
  const formLevel = error && !(error.field && inline.has(error.field))

  const item = (name: string, label: string, child: ReactNode) => (
    <Form.Item key={name} label={label} validateStatus={fieldError(name) ? 'error' : undefined} help={fieldError(name)}>
      {child}
    </Form.Item>
  )

  return (
    <Modal
      title={instrument ? `录入流水：${instrument.name}（${instrument.code}）` : '录入流水'}
      open={open}
      okText="保存"
      cancelText="取消"
      confirmLoading={submit.isPending}
      okButtonProps={{ disabled: accountId === undefined }}
      onOk={() => {
        setError(null)
        submit.mutate()
      }}
      onCancel={() => {
        reset()
        onClose()
      }}
      destroyOnHidden
    >
      <Form layout="vertical">
        {item(
          'type',
          '流水类型',
          <Select
            aria-label="流水类型"
            value={type}
            onChange={(t) => {
              setType(t)
              setError(null)
            }}
            options={(Object.keys(TX_LABEL) as TxType[]).map((t) => ({ value: t, label: TX_LABEL[t] }))}
          />,
        )}
        {type === 'INITIAL' && (
          <Alert type="info" showIcon style={{ marginBottom: 12 }} title="填写东兴或支付宝 App 里显示的持有数量和成本价即可" />
        )}
        {item(
          'account',
          '账户',
          <div style={{ display: 'flex', gap: 8 }}>
            <Select
              aria-label="账户"
              style={{ flex: 1 }}
              value={accountId}
              onChange={setAccountId}
              options={accountList.map((a) => ({ value: a.id, label: a.name }))}
            />
            <Input aria-label="新账户名称" placeholder="新建账户" style={{ width: 120 }} value={newAccount} onChange={(e) => setNewAccount(e.target.value)} />
            <Button disabled={!newAccount.trim()} loading={addAccount.isPending} onClick={() => addAccount.mutate(newAccount.trim())}>
              添加
            </Button>
          </div>,
        )}
        {fields.map((f) =>
          item(
            f,
            labelFor(f, type, kind) + (type === 'INITIAL' && f === 'trade_date' ? '（可选）' : ''),
            <Input
              aria-label={labelFor(f, type, kind)}
              type={f === 'trade_date' ? 'date' : 'text'}
              inputMode={f === 'trade_date' ? undefined : 'decimal'}
              value={values[f]}
              onChange={(e) => setValues((v) => ({ ...v, [f]: e.target.value }))}
            />,
          ),
        )}
        {hint && <div className="g-muted" style={{ marginTop: -12, marginBottom: 12 }}>{hint}</div>}
        {type === 'BUY' && (
          <Form.Item>
            <Checkbox checked={isDca} onChange={(e) => setIsDca(e.target.checked)}>
              定投
            </Checkbox>
          </Form.Item>
        )}
        <Form.Item label="备注">
          <Input aria-label="备注" value={note} onChange={(e) => setNote(e.target.value)} />
        </Form.Item>
        {error && formLevel && <Alert role="alert" type="error" showIcon title={error.message} />}
      </Form>
    </Modal>
  )
}
