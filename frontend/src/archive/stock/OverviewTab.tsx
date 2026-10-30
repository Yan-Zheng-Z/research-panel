import { useMemo, useState } from 'react'
import { Card, Radio, Switch } from 'antd'
import type { EChartsOption } from 'echarts'
import { Chart } from '../../charts/Chart'
import { DataBlock } from '../DataBlock'
import { IntradayPanel } from '../IntradayPanel'
import { useBlock } from '../useBlock'
import { useMarket, useQuote } from '../useMarket'
import type { Instrument } from '../../api/types'
import { num, pct, yuan } from './util'

const UP = '#cf1322'
const DOWN = '#389e0d'

type Kline = { date: string; open: number; high: number; low: number; close: number; volume: number | null; amount: number | null; turnover: number | null }
type IndexRow = { date: string; close: number }
type Valuation = { date: string; close: number; pct: number; total_mv: number; float_mv: number; pe_ttm: number | null; pe_static: number | null; pb: number | null }
type FinSummary = {
  annual: { year: number | string; revenue: number | null; net_profit: number | null }[]
  latest: { period: string; roe: number | null; gross_margin: number | null; debt_ratio: number | null } | null
}
type Profile = { company: string; industry: string; market: string; listed_date: string; main_business: string; indices: string }

const byDate = <T extends { date: string }>(rows: T[]) => [...rows].sort((a, b) => a.date.localeCompare(b.date))

function klineOption(rows: Kline[], index: IndexRow[] | null): EChartsOption {
  const dates = rows.map((r) => r.date)
  if (index) {
    const idx = new Map(index.map((r) => [r.date, r.close]))
    const first = rows[0]?.close
    const idxBase = rows.map((r) => idx.get(r.date)).find((v) => v != null)
    return {
      animation: false,
      tooltip: { trigger: 'axis' },
      legend: { data: ['本股', '沪深 300'], top: 0 },
      grid: { left: 48, right: 12, top: 28, bottom: 28 },
      xAxis: { type: 'category', data: dates },
      yAxis: { type: 'value', scale: true, splitLine: { lineStyle: { opacity: 0.2 } } },
      series: [
        { type: 'line', name: '本股', showSymbol: false, data: rows.map((r) => (first ? +((r.close / first) * 100).toFixed(2) : null)) },
        {
          type: 'line',
          name: '沪深 300',
          showSymbol: false,
          connectNulls: true,
          data: rows.map((r) => {
            const v = idx.get(r.date)
            return v != null && idxBase ? +((v / idxBase) * 100).toFixed(2) : null
          }),
        },
      ],
    }
  }
  return {
    animation: false,
    tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
    grid: [
      { left: 56, right: 12, top: 12, height: '58%' },
      { left: 56, right: 12, top: '74%', height: '16%' },
    ],
    xAxis: [
      { type: 'category', data: dates, gridIndex: 0, axisLabel: { show: false } },
      { type: 'category', data: dates, gridIndex: 1 },
    ],
    yAxis: [
      { type: 'value', scale: true, gridIndex: 0, splitLine: { lineStyle: { opacity: 0.2 } } },
      { type: 'value', gridIndex: 1, splitNumber: 2, axisLabel: { show: false }, splitLine: { show: false } },
    ],
    series: [
      {
        type: 'candlestick',
        name: 'K 线',
        data: rows.map((r) => [r.open, r.close, r.low, r.high]),
        itemStyle: { color: UP, color0: DOWN, borderColor: UP, borderColor0: DOWN },
      },
      {
        type: 'bar',
        name: '成交量',
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: rows.map((r) => ({ value: r.volume ?? 0, itemStyle: { color: r.close >= r.open ? UP : DOWN } })),
      },
    ],
  }
}

function finOption(annual: FinSummary['annual']): EChartsOption {
  const rows = [...annual].sort((a, b) => Number(a.year) - Number(b.year)).slice(-5)
  return {
    animation: false,
    tooltip: { trigger: 'axis' },
    legend: { data: ['营收', '归母净利润'], top: 0 },
    grid: { left: 56, right: 12, top: 28, bottom: 28 },
    xAxis: { type: 'category', data: rows.map((r) => String(r.year)) },
    yAxis: { type: 'value', name: '亿元', splitLine: { lineStyle: { opacity: 0.2 } } },
    series: [
      { type: 'bar', name: '营收', data: rows.map((r) => (r.revenue == null ? null : +(r.revenue / 1e8).toFixed(2))) },
      { type: 'bar', name: '归母净利润', data: rows.map((r) => (r.net_profit == null ? null : +(r.net_profit / 1e8).toFixed(2))) },
    ],
  }
}

function Stat({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <Card size="small" style={{ flex: '1 1 120px', minWidth: 120 }}>
      <div className="g-muted" style={{ fontSize: 12 }}>{label}</div>
      <div style={{ fontSize: 18, fontWeight: 600 }}>{value}</div>
      {note && <div className="g-muted" style={{ fontSize: 11 }}>{note}</div>}
    </Card>
  )
}

export function OverviewTab({ instrument }: { instrument: Instrument }) {
  const id = instrument.id
  const [period, setPeriod] = useState<'day' | 'week' | 'month'>('day')
  const [overlay, setOverlay] = useState(false)
  const kline = useBlock<Kline[]>(id, 'kline', { period })
  const dayKline = useBlock<Kline[]>(id, 'kline', { period: 'day' })
  const index = useBlock<IndexRow[]>(id, 'index', undefined, overlay)
  const valuation = useBlock<Valuation[]>(id, 'valuation')
  const fin = useBlock<FinSummary>(id, 'fin_summary')
  const profile = useBlock<Profile[]>(id, 'profile')
  const market = useMarket()
  const quote = useQuote(id)

  const live = market.data?.session === 'open' || market.data?.session === 'lunch'
  const q = live ? (quote.data?.data ?? null) : null
  const val = valuation.block?.data?.length ? byDate(valuation.block.data).at(-1)! : null
  const lastK = dayKline.block?.data?.length ? byDate(dayKline.block.data).at(-1)! : null

  const klineRows = kline.block?.data
  const sorted = useMemo(() => (klineRows ? byDate(klineRows) : []), [klineRows])
  const indexRows = index.block?.data
  const klineOpt = useMemo(() => {
    if (!sorted.length) return null
    if (!overlay) return klineOption(sorted, null)
    if (!indexRows) return null
    const lo = sorted[0].date
    const hi = sorted[sorted.length - 1].date
    return klineOption(sorted, indexRows.filter((r) => r.date >= lo && r.date <= hi))
  }, [sorted, indexRows, overlay])

  const finRows = fin.block?.data?.annual
  const finOpt = useMemo(() => (finRows?.length ? finOption(finRows) : null), [finRows])

  const src = q ? '实时' : val ? `收盘 ${val.date.slice(5)}` : undefined
  const kSrc = q ? '实时' : lastK ? `收盘 ${lastK.date.slice(5)}` : undefined
  const prof = profile.block?.data?.[0]
  const latest = fin.block?.data?.latest

  return (
    <div>
      <IntradayPanel instrumentId={id} />

      <div style={{ display: 'flex', gap: 16, alignItems: 'center', marginBottom: 8, flexWrap: 'wrap' }}>
        <strong>K 线</strong>
        <Radio.Group
          optionType="button"
          size="small"
          value={period}
          onChange={(e) => setPeriod(e.target.value)}
          options={[
            { label: '日', value: 'day' },
            { label: '周', value: 'week' },
            { label: '月', value: 'month' },
          ]}
        />
        <span>
          <Switch size="small" checked={overlay} onChange={setOverlay} aria-label="叠加沪深 300" /> 叠加沪深 300
        </span>
      </div>
      <DataBlock block={kline.block} onRetry={() => void kline.refresh()}>
        {() =>
          !sorted.length ? (
            <div className="g-muted">暂无</div>
          ) : overlay && !indexRows ? (
            <div className="g-muted">正在获取沪深 300…</div>
          ) : (
            klineOpt && <Chart option={klineOpt} height={320} />
          )
        }
      </DataBlock>

      <DataBlock title="指标" block={valuation.block} onRetry={() => void valuation.refresh()}>
        {() => (
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <Stat label="PE(TTM)" value={num(q ? q.pe_ttm : val?.pe_ttm)} note={src} />
            <Stat label="PB" value={num(q ? q.pb : val?.pb)} note={src} />
            <Stat label="总市值" value={q ? yuan(q.total_mv != null ? q.total_mv * 1e8 : null) : yuan(val?.total_mv)} note={src} />
            <Stat label="换手率" value={pct(q ? q.turnover_pct : lastK?.turnover != null ? lastK.turnover * 100 : null)} note={kSrc} />
            <Stat label="成交额" value={yuan(q ? (q.amount != null ? q.amount * 1e4 : null) : lastK?.amount)} note={kSrc} />
          </div>
        )}
      </DataBlock>

      <DataBlock title="近 5 年营收与归母净利润" block={fin.block} onRetry={() => void fin.refresh()}>
        {(d) => (
          <div>
            {finOpt ? <Chart option={finOpt} height={240} /> : <div className="g-muted">暂无</div>}
            {latest && (
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 8 }}>
                <Stat label="ROE" value={pct(latest.roe)} note={`报告期 ${latest.period}`} />
                <Stat label="毛利率" value={pct(latest.gross_margin)} note={`报告期 ${latest.period}`} />
                <Stat label="资产负债率" value={pct(latest.debt_ratio)} note={`报告期 ${latest.period}`} />
              </div>
            )}
            {!d.annual.length && !latest && null}
          </div>
        )}
      </DataBlock>

      <DataBlock title="公司资料" block={profile.block} onRetry={() => void profile.refresh()}>
        {(rows) =>
          prof ? (
            <div style={{ lineHeight: 1.8 }}>
              <div>行业：{prof.industry || '—'}</div>
              <div>上市日期：{prof.listed_date || '—'}</div>
              <div>主营业务：{prof.main_business || '—'}</div>
            </div>
          ) : (
            rows.length === 0 && <div className="g-muted">暂无</div>
          )
        }
      </DataBlock>
    </div>
  )
}
