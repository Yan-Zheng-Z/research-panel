import { useState } from 'react'
import { Alert, Button, Select, Spin, Table } from 'antd'
import { useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import { api } from '../api/client'
import type { Instrument, ResearchDetail } from '../api/types'
import { mdHm } from '../format'
import { ResearchReport } from './ResearchReport'

type StockIndustry = {
  status?: 'error'
  error?: string | null
  industry?: string | null
  origin?: 'report' | 'profile' | 'user' | null
  source_name?: string | null
  candidates?: string[]
  names?: string[]
  names_error?: string | null
}

type FundStock = { code: string; name: string; weight_pct: number }
type FundData = {
  as_of: string | null
  industries: { name: string; weight_pct: number; stocks: FundStock[] }[]
  unmatched: FundStock[]
}
type FundBlock = {
  status: 'ok' | 'loading' | 'error'
  data: FundData | null
  fetched_at: string | null
  error: string | null
}

const ORIGIN: Record<string, string> = { report: '研报', profile: '公司资料', user: '手选' }
const pct = (v: number | null | undefined) => (v == null || !Number.isFinite(v) ? '—' : `${v.toFixed(2)}%`)
const stockText = (s: FundStock) => `${s.name}（${pct(s.weight_pct)}）`

function StockPart({ instrument, q }: { instrument: Instrument; q: UseQueryResult<StockIndustry> }) {
  const qc = useQueryClient()
  const key = ['industry-research', 'stock-industry', instrument.id]
  const [saving, setSaving] = useState(false)
  const [editing, setEditing] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const d = q.data

  async function choose(industry: string) {
    setSaving(true)
    setSaveError(null)
    try {
      await api('/api/industry-research/stock-industry', {
        method: 'PUT',
        body: JSON.stringify({ instrument_id: instrument.id, industry }),
      })
      setEditing(false)
      await qc.invalidateQueries({ queryKey: key })
      await qc.invalidateQueries({ queryKey: ['industry-research', 'detail'] })
    } catch (e) {
      setSaveError(e instanceof Error && e.message ? e.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  if (q.isPending || (q.isFetching && !q.data)) {
    return (
      <div className="g-muted" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <Spin size="small" /> 正在确定所属行业（首次约需半分钟）
      </div>
    )
  }
  if (q.isError || d?.status === 'error') {
    const reason = d?.error ?? (q.error instanceof Error ? q.error.message : '请求失败')
    return (
      <Alert
        type="warning"
        showIcon
        title={`所属行业暂时确定不了：${reason}`}
        action={
          <Button size="small" onClick={() => void q.refetch()}>
            重试
          </Button>
        }
      />
    )
  }
  const names = d?.names ?? []
  const picker = (
    <Select
      showSearch
      style={{ minWidth: 200 }}
      placeholder="选择所属行业"
      aria-label="选择所属行业"
      value={d?.industry ?? undefined}
      loading={saving}
      options={names.map((n) => ({ value: n, label: n }))}
      onChange={(v: string) => void choose(v)}
    />
  )
  return (
    <div>
      {d?.industry ? (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span>
            所属行业：{d.industry}（来源：{(d.origin && ORIGIN[d.origin]) ?? '未知'}）
          </span>
          {editing ? (
            <>
              {picker}
              <Button size="small" onClick={() => setEditing(false)}>
                取消
              </Button>
            </>
          ) : (
            <>
              <Button size="small" disabled={names.length === 0} onClick={() => setEditing(true)}>
                改选
              </Button>
              {names.length === 0 && <span className="g-muted">行业列表暂时取不到，稍后可改选</span>}
            </>
          )}
        </div>
      ) : (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span className="g-muted">没能自动对应到同花顺行业，请手动选择所属行业：</span>
          {picker}
        </div>
      )}
      {saveError && <Alert type="error" showIcon title={saveError} style={{ marginTop: 8 }} />}
    </div>
  )
}

function FundPart({ instrument }: { instrument: Instrument }) {
  const q = useQuery({
    queryKey: ['industry-research', 'fund-industries', instrument.id],
    queryFn: () => api<FundBlock>(`/api/industry-research/fund-industries?instrument_id=${instrument.id}`),
    retry: false,
    staleTime: 5 * 60 * 1000,
    refetchOnWindowFocus: false,
  })
  const b = q.data
  if (q.isPending || (q.isFetching && !q.data) || b?.status === 'loading') {
    return (
      <div className="g-muted" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <Spin size="small" /> 正在分析重仓行业（首次可能需要一两分钟）
      </div>
    )
  }
  if (q.isError || b?.status === 'error' || !b?.data) {
    const reason = b?.error ?? (q.error instanceof Error ? q.error.message : '请求失败')
    return (
      <Alert
        type="warning"
        showIcon
        title={`重仓行业暂时取不到：${reason}`}
        description={b?.fetched_at ? `更新于 ${mdHm(b.fetched_at)}` : undefined}
        action={
          <Button size="small" onClick={() => void q.refetch()}>
            重试
          </Button>
        }
      />
    )
  }
  const data = b.data
  return (
    <div>
      <div className="g-muted" style={{ fontSize: 12, marginBottom: 6 }}>
        重仓行业（按前十大持仓{data.as_of ? `，${data.as_of}` : ''}）　更新于 {mdHm(b.fetched_at)}
      </div>
      <Table
        size="small"
        rowKey="name"
        pagination={false}
        dataSource={data.industries}
        columns={[
          { title: '行业', dataIndex: 'name' },
          { title: '合计权重', dataIndex: 'weight_pct', render: (v: number) => pct(v) },
          { title: '包含的股票', key: 'stocks', render: (_: unknown, r) => r.stocks.map(stockText).join('、') },
        ]}
      />
      {data.unmatched.length > 0 && (
        <div className="g-muted" style={{ fontSize: 12, marginTop: 6 }}>
          未识别行业的股票：{data.unmatched.map(stockText).join('、')}
        </div>
      )}
    </div>
  )
}

/** 股票 / 基金的行业研究页：先确定行业（股票）或重仓行业（基金），再显示研究报告 */
export function InstrumentResearchPage({ instrument }: { instrument: Instrument }) {
  const kind = instrument.kind === 'fund' ? 'fund' : 'stock'
  const stockQ = useQuery({
    queryKey: ['industry-research', 'stock-industry', instrument.id],
    queryFn: () => api<StockIndustry>(`/api/industry-research/stock-industry?instrument_id=${instrument.id}`),
    enabled: kind === 'stock',
    retry: false,
    staleTime: 5 * 60 * 1000,
    refetchOnWindowFocus: false,
  })
  const showReport = kind === 'fund' || !!stockQ.data?.industry
  const detailQ = useQuery({
    queryKey: ['industry-research', 'detail', 'stock', String(instrument.id)],
    queryFn: () => api<ResearchDetail>(`/api/industry-research/detail?kind=stock&target=${encodeURIComponent(String(instrument.id))}`),
    enabled: kind === 'stock' && !!stockQ.data?.industry,
  })
  const lib = kind === 'stock' ? detailQ.data?.library : null
  return (
    <div style={{ padding: 16, height: '100%', overflow: 'auto', boxSizing: 'border-box' }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 12, marginBottom: 12 }}>
        <h3 style={{ margin: 0 }}>{instrument.name}</h3>
        <span className="g-muted">{instrument.code}</span>
        <span className="g-muted">行业研究</span>
      </div>
      <div style={{ marginBottom: 16 }}>
        {kind === 'stock' ? <StockPart instrument={instrument} q={stockQ} /> : <FundPart instrument={instrument} />}
      </div>
      {showReport && lib && (
        <div className="g-muted" style={{ fontSize: 12, marginBottom: 8 }}>
          资料库中该行业资料 {lib.items} 份，其中可用 {lib.ready} 份
          {lib.ready === 0 && '。先到行业页把该行业的研报加入资料库，再生成'}
        </div>
      )}
      {showReport && <ResearchReport kind={kind} target={String(instrument.id)} title={`${instrument.name} 行业研究`} />}
    </div>
  )
}
