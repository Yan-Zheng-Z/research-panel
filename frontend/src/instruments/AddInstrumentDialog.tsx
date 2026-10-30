import { useEffect, useState } from 'react'
import { Alert, Button, Input, Modal, Select, Space, Spin, Tag } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import { KIND_LABEL, type Instrument, type Kind, type SearchHit, type SearchResult } from '../api/types'
import { invalidateLedger } from '../format'
import { TransactionDialog } from '../ledger/TransactionDialog'

type Props = { open: boolean; onClose?: () => void }

export function AddInstrumentDialog({ open, onClose }: Props) {
  const qc = useQueryClient()
  const [q, setQ] = useState('')
  const [dq, setDq] = useState('')
  const [chosen, setChosen] = useState<SearchHit | null>(null)
  const [mKind, setMKind] = useState<Kind>('stock')
  const [mCode, setMCode] = useState('')
  const [mName, setMName] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [txFor, setTxFor] = useState<Instrument | null>(null)

  useEffect(() => {
    const t = setTimeout(() => setDq(q.trim()), 300)
    return () => clearTimeout(t)
  }, [q])

  const search = useQuery({
    queryKey: ['instrument-search', dq],
    queryFn: () => api<SearchResult>('/api/instruments/search?q=' + encodeURIComponent(dq)),
    enabled: open && dq !== '',
  })
  const result = dq !== '' ? search.data : undefined
  const loading = dq !== '' && search.isFetching
  const searchError = dq !== '' && search.isError ? (search.error instanceof Error ? search.error.message : '搜索失败') : null
  const manual = result?.source_status === 'unavailable' || !!searchError

  const close = () => {
    setQ('')
    setDq('')
    setChosen(null)
    setMCode('')
    setMName('')
    setError(null)
    onClose?.()
  }

  const fail = (e: unknown) => setError(e instanceof ApiError ? e.message : '操作失败')

  const watch = useMutation({
    mutationFn: (h: SearchHit) =>
      api('/api/watchlist', { method: 'POST', body: JSON.stringify({ kind: h.kind, code: h.code, name: h.name }) }),
    onSuccess: () => {
      invalidateLedger(qc)
      close()
    },
    onError: fail,
  })

  const hold = useMutation({
    mutationFn: (h: SearchHit) =>
      api<Instrument>('/api/instruments', { method: 'POST', body: JSON.stringify({ kind: h.kind, code: h.code, name: h.name }) }),
    onSuccess: (inst) => {
      setError(null)
      setTxFor(inst)
    },
    onError: fail,
  })

  return (
    <>
      <Modal title="添加标的" open={open && !txFor} footer={null} onCancel={close} destroyOnHidden>
        <Space orientation="vertical" style={{ width: '100%' }}>
          <Input
            placeholder="输入代码或名称"
            value={q}
            onChange={(e) => {
              setQ(e.target.value)
              setChosen(null)
              setError(null)
            }}
          />
          {loading && (
            <Space>
              <Spin size="small" />
              <span>正在加载证券代码表，首次可能需要几十秒…</span>
            </Space>
          )}
          {searchError && <Alert type="error" showIcon title={searchError} />}
          {result && result.source_status !== 'ok' && result.message && (
            <Alert type="warning" showIcon title={result.message} />
          )}
          {result?.items.map((h) => (
            <div
              key={h.kind + h.code}
              role="button"
              tabIndex={0}
              onClick={() => setChosen(h)}
              onKeyDown={(e) => e.key === 'Enter' && setChosen(h)}
              style={{
                cursor: 'pointer',
                padding: '4px 8px',
                borderRadius: 4,
                border: chosen?.kind === h.kind && chosen.code === h.code ? '1px solid var(--accent)' : '1px solid transparent',
              }}
            >
              <Tag>{KIND_LABEL[h.kind]}</Tag>
              {h.code} {h.name}
            </div>
          ))}
          {manual && (
            <div>
              <strong>手动录入</strong>
              <Space style={{ marginTop: 8 }} wrap>
                <Select
                  aria-label="类型"
                  value={mKind}
                  onChange={setMKind}
                  style={{ width: 90 }}
                  options={(Object.keys(KIND_LABEL) as Kind[]).map((k) => ({ value: k, label: KIND_LABEL[k] }))}
                />
                <Input aria-label="代码" placeholder="6 位代码" maxLength={6} style={{ width: 110 }} value={mCode} onChange={(e) => setMCode(e.target.value)} />
                <Input aria-label="名称" placeholder="名称" style={{ width: 140 }} value={mName} onChange={(e) => setMName(e.target.value)} />
                <Button onClick={() => setChosen({ kind: mKind, code: mCode.trim(), name: mName.trim(), exchange: null })}>使用此标的</Button>
              </Space>
            </div>
          )}
          {chosen && (
            <div>
              <div style={{ marginBottom: 8 }}>
                已选：<Tag>{KIND_LABEL[chosen.kind]}</Tag>
                {chosen.code} {chosen.name}
              </div>
              <Space>
                <Button loading={watch.isPending} onClick={() => watch.mutate(chosen)}>加入关注</Button>
                <Button type="primary" loading={hold.isPending} onClick={() => hold.mutate(chosen)}>录入持仓</Button>
              </Space>
            </div>
          )}
          {error && <Alert role="alert" type="error" showIcon title={error} />}
        </Space>
      </Modal>
      <TransactionDialog
        open={open && !!txFor}
        instrument={txFor}
        onClose={() => {
          setTxFor(null)
          close()
        }}
      />
    </>
  )
}
