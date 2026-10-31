import { useMemo } from 'react'
import { Stat } from '../Stat'
import type { EChartsOption } from 'echarts'
import { Chart } from '../../charts/Chart'
import { DataBlock } from '../DataBlock'
import { IntradayPanel } from '../IntradayPanel'
import { KlineChart } from '../KlineChart'
import { useBlock } from '../useBlock'
import { useMarket, useQuote } from '../useMarket'
import type { Instrument } from '../../api/types'
import { num, pct, yuan } from './util'

type Kline = { date: string; open: number; high: number; low: number; close: number; volume: number | null; amount: number | null; turnover: number | null }
type Valuation = { date: string; close: number; pct: number; total_mv: number; float_mv: number; pe_ttm: number | null; pe_static: number | null; pb: number | null }
type FinSummary = {
  annual: { year: number | string; revenue: number | null; net_profit: number | null }[]
  latest: { period: string; roe: number | null; gross_margin: number | null; debt_ratio: number | null } | null
}
type Profile = { company: string; industry: string; market: string; listed_date: string; main_business: string; indices: string }

const byDate = <T extends { date: string }>(rows: T[]) => [...rows].sort((a, b) => a.date.localeCompare(b.date))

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

export function OverviewTab({ instrument }: { instrument: Instrument }) {
  const id = instrument.id
  const dayKline = useBlock<Kline[]>(id, 'kline', { period: 'day' })
  const valuation = useBlock<Valuation[]>(id, 'valuation')
  const fin = useBlock<FinSummary>(id, 'fin_summary')
  const profile = useBlock<Profile[]>(id, 'profile')
  const market = useMarket()
  const quote = useQuote(id)

  const live = market.data?.session === 'open' || market.data?.session === 'lunch'
  const q = live ? (quote.data?.data ?? null) : null
  const val = valuation.block?.data?.length ? byDate(valuation.block.data).at(-1)! : null
  const lastK = dayKline.block?.data?.length ? byDate(dayKline.block.data).at(-1)! : null

  const finRows = fin.block?.data?.annual
  const finOpt = useMemo(() => (finRows?.length ? finOption(finRows) : null), [finRows])

  const src = q ? '实时' : val ? `收盘 ${val.date.slice(5)}` : undefined
  const kSrc = q ? '实时' : lastK ? `收盘 ${lastK.date.slice(5)}` : undefined
  const prof = profile.block?.data?.[0]
  const latest = fin.block?.data?.latest

  return (
    <div>
      <IntradayPanel instrumentId={id} />

      <KlineChart instrumentId={id} />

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
