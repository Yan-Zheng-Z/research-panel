import { useState } from 'react'
import { Button, Tag, message } from 'antd'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import { KIND_LABEL, type Instrument, type QuoteListItem, type Settle } from '../api/types'
import { SettleTag } from '../instruments/SettleTag'
import { mdHm, pnlColor } from '../format'
import { useBlock } from './useBlock'
import { useQuote } from './useMarket'
import { yuan } from './stock/util'

type Row = Record<string, unknown>
type Price = { price: number | null; change: number | null; pct: number | null; asOf: string | null; estimate: boolean; totalMv: number | null; navLabel?: string }

const beijingToday = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(new Date())

const num = (v: unknown): number | null => (v == null || v === '' || !Number.isFinite(Number(v)) ? null : Number(v))
const str = (v: unknown): string | null => (v == null || v === '' ? null : String(v))

function latest(rows: Row[] | null | undefined): Row | null {
  if (!rows?.length) return null
  return rows.reduce((a, b) => (String(b.date ?? '') >= String(a.date ?? '') ? b : a))
}

/** 头部：基金仅当估算时间为北京今日才显示估算，否则显示最近一期净值 */
function usePrice(inst: Instrument): Price {
  const isFund = inst.kind === 'fund'
  const quote = useQuote(inst.id, !isFund)
  const list = useQuery({ queryKey: ['quotes'], queryFn: () => api<QuoteListItem[]>('/api/quotes'), enabled: isFund })
  const val = useBlock<Row[]>(inst.id, 'valuation', undefined, inst.kind === 'stock')
  const nav = useBlock<Row[]>(inst.id, 'nav', undefined, isFund)
  if (isFund) {
    const it = (Array.isArray(list.data) ? list.data : []).find((x) => x.instrument_id === inst.id)
    if (it && it.price_kind === 'estimate' && it.price != null && it.time?.slice(0, 10) === beijingToday())
      return { price: it.price, change: null, pct: it.pct, asOf: it.time, estimate: true, totalMv: null }
    const last = latest(nav.block?.data)
    if (last) return { price: num(last.unit), change: null, pct: num(last.daily_pct), asOf: null, estimate: false, totalMv: null, navLabel: `净值 ${String(last.date).slice(5)}` }
    return { price: null, change: null, pct: null, asOf: null, estimate: false, totalMv: null }
  }
  const q = quote.data?.data
  const fallbackMv = inst.kind === 'stock' ? num(latest(val.block?.data)?.total_mv) : null
  return {
    price: q?.price ?? null,
    change: q?.change ?? null,
    pct: q?.pct ?? null,
    asOf: q?.time ?? quote.data?.fetched_at ?? null,
    estimate: false,
    // quote total_mv is 亿元, valuation total_mv is 元
    totalMv: q?.total_mv != null ? q.total_mv * 1e8 : fallbackMv,
  }
}

export function ArchiveHeader({
  instrument,
  onOpenDd,
  onOpenIndustryResearch,
}: {
  instrument: Instrument
  onOpenDd?: (subjectId: number) => void
  onOpenIndustryResearch?: (instrument: Instrument) => void
}) {
  const qc = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [ddBusy, setDdBusy] = useState(false)
  const p = usePrice(instrument)
  const isStock = instrument.kind === 'stock'
  const profile = useBlock<Row[]>(instrument.id, 'profile', undefined, isStock)
  const overview = useBlock<Row[]>(instrument.id, 'overview', undefined, !isStock)
  const industry = isStock ? str(profile.block?.data?.[0]?.industry) : null
  const ov = !isStock ? (overview.block?.data?.[0] ?? null) : null
  const color = pnlColor(p.change ?? p.pct)
  const digits = instrument.kind === 'stock' ? 2 : instrument.kind === 'fund' ? 4 : 3
  // 交易规则标签；基金概况到达后重新取一次（类型可能来自概况缓存）
  const settle = useQuery({
    queryKey: ['archive-settle', instrument.id, overview.block?.fetched_at ?? ''],
    queryFn: () => api<{ settle?: Settle }>(`/api/archive/${instrument.id}`),
  })

  async function refreshAll() {
    setBusy(true)
    try {
      const res = await Promise.allSettled([
        api(`/api/archive/${instrument.id}/refresh`, { method: 'POST' }),
        api('/api/quotes/refresh', { method: 'POST' }),
      ])
      const bad = res.find((r) => r.status === 'rejected')
      if (bad) {
        const e = (bad as PromiseRejectedResult).reason
        void message.error(e instanceof ApiError ? e.message : '刷新失败')
      }
      for (const key of ['block', 'quote', 'quotes', 'intraday', 'holding']) void qc.invalidateQueries({ queryKey: [key] })
    } finally {
      setBusy(false)
    }
  }

  async function openDiligence() {
    setDdBusy(true)
    try {
      const s = await api<{ id: number }>('/api/dd/subjects', { method: 'POST', body: JSON.stringify({ kind: 'public', instrument_id: instrument.id }) })
      void qc.invalidateQueries({ queryKey: ['dd', 'subjects'] })
      onOpenDd?.(s.id)
    } catch (e) {
      void message.error(e instanceof ApiError ? e.message : '打开尽调失败')
    } finally {
      setDdBusy(false)
    }
  }

  return (
    <div style={{ marginBottom: 12 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' }}>
        <h3 style={{ margin: 0 }}>{instrument.name}</h3>
        <span className="g-muted">{instrument.code}</span>
        <Tag>{KIND_LABEL[instrument.kind]}</Tag>
        <SettleTag settle={settle.data?.settle} />
        <span style={{ fontSize: 24, fontWeight: 600, color }}>{p.price != null ? p.price.toFixed(digits) : '—'}</span>
        <span style={{ color }}>{p.change != null ? (p.change > 0 ? '+' : '') + p.change.toFixed(digits) : '—'}</span>
        <span style={{ color }}>{p.pct != null ? (p.pct > 0 ? '+' : '') + p.pct.toFixed(2) + '%' : '—'}</span>
        {p.estimate && <Tag color="orange">估算</Tag>}
        {p.navLabel && <span className="g-muted" style={{ fontSize: 12 }}>{p.navLabel}</span>}
        {p.asOf && <span className="g-muted" style={{ fontSize: 12 }}>更新于 {mdHm(p.asOf)}</span>}
        {(instrument.kind === 'stock' || instrument.kind === 'fund') && (
          <Button size="small" onClick={() => onOpenIndustryResearch?.(instrument)} style={{ marginLeft: 'auto' }}>
            行业研究
          </Button>
        )}
        {instrument.kind === 'fund' && (
          <Button size="small" loading={ddBusy} onClick={() => void openDiligence()}>
            尽调
          </Button>
        )}
        <Button size="small" loading={busy} onClick={() => void refreshAll()} style={instrument.kind === 'etf' ? { marginLeft: 'auto' } : undefined}>
          刷新全部
        </Button>
      </div>
      <div className="g-muted" style={{ display: 'flex', gap: 16, flexWrap: 'wrap', marginTop: 4, fontSize: 13 }}>
        {isStock && (
          <>
            <span>行业：{industry ?? '—'}</span>
            <span>总市值：{yuan(p.totalMv)}</span>
          </>
        )}
        {!isStock && (
          <>
            <span>基金类型：{str(ov?.fund_type) ?? '—'}</span>
            <span>规模：{str(ov?.net_assets) ?? '—'}</span>
            <span>成立日：{str(ov?.inception)?.split('/')[0].trim() ?? '—'}</span>
            <span>基金公司：{str(ov?.company) ?? '—'}</span>
          </>
        )}
      </div>
    </div>
  )
}
