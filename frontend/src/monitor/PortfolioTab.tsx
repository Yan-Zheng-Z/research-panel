import { useEffect, useState } from 'react'
import { Empty, Segmented, Select, Skeleton } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { EChartsOption } from 'echarts'
import { api } from '../api/client'
import type {
  AllocationRow,
  Block,
  BriefingDay,
  ExposureData,
  PortfolioData,
  PortfolioReportRecord,
} from '../api/types'
import { Chart } from '../charts/Chart'
import { pnlColor } from '../format'
import { AlertsPanel, BlockMeta } from './AlertsPanel'
import { PortfolioReportView } from './PortfolioReportView'

const wan = (v: number) => (Math.abs(v) >= 10000 ? `${(v / 10000).toFixed(2)} 万` : v.toFixed(2))
const signed = (v: number) => `${v > 0 ? '+' : ''}${wan(v)}`
const pct = (v: number | null | undefined) => (v == null ? '—' : `${v > 0 ? '+' : ''}${(v * 100).toFixed(2)}%`)

function Card({ label, value, sub, color }: { label: string; value: string; sub?: string; color?: string }) {
  return (
    <div
      data-testid="metric-card"
      style={{ flex: '1 1 150px', padding: '10px 14px', borderRadius: 10, background: 'rgba(127, 127, 127, 0.08)' }}
    >
      <div className="g-muted" style={{ fontSize: 12 }}>
        {label}
      </div>
      <div style={{ fontSize: 20, fontWeight: 600, color }}>{value}</div>
      {sub && <div style={{ fontSize: 12, color }}>{sub}</div>}
    </div>
  )
}

export function curveOption(series: PortfolioData['series']): EChartsOption {
  const rate = (v: number) => Number(((v - 1) * 100).toFixed(2))
  const dates = series.points.map((p) => p.date)
  const bench = new Map(series.benchmark.map((p) => [p.date, p.value]))
  return {
    tooltip: { trigger: 'axis', valueFormatter: (v) => `${v}%` },
    legend: { data: ['组合', '沪深300'], top: 0 },
    grid: { left: 48, right: 16, top: 32, bottom: 28 },
    xAxis: { type: 'category', data: dates },
    yAxis: { type: 'value', axisLabel: { formatter: '{value}%' } },
    series: [
      { name: '组合', type: 'line', showSymbol: false, data: series.points.map((p) => rate(p.index)) },
      { name: '沪深300', type: 'line', showSymbol: false, data: dates.map((d) => (bench.has(d) ? rate(bench.get(d) as number) : null)) },
    ],
  }
}

function pieOption(title: string, rows: AllocationRow[]): EChartsOption {
  return {
    title: { text: title, left: 'center', textStyle: { fontSize: 13 } },
    tooltip: { trigger: 'item', formatter: '{b}：{d}%' },
    series: [{ type: 'pie', radius: ['35%', '65%'], top: 20, data: rows.map((r) => ({ name: r.name, value: r.value })) }],
  }
}

function exposureOption(rows: ExposureData['rows']): EChartsOption {
  const sorted = [...rows].sort((a, b) => a.pct - b.pct)
  return {
    tooltip: { trigger: 'axis', valueFormatter: (v) => `${v}%` },
    grid: { left: 90, right: 24, top: 8, bottom: 8 },
    xAxis: { type: 'value', axisLabel: { formatter: '{value}%' } },
    yAxis: { type: 'category', data: sorted.map((r) => r.industry) },
    series: [{ type: 'bar', data: sorted.map((r) => Number((r.pct * 100).toFixed(2))) }],
  }
}

type Kind = 'weekly' | 'monthly'
type GenStatus = { state: 'idle' | 'running' | 'done' | 'error'; message: string | null }

export function PortfolioReports({ pollMs = 3000 }: { pollMs?: number }) {
  const qc = useQueryClient()
  const [kind, setKind] = useState<Kind>('weekly')
  const [picked, setPicked] = useState<string | null>(null)
  // 一次生成尝试只属于某个 kind + 日期
  const [attempt, setAttempt] = useState<{ kind: Kind; day: string } | null>(null)
  const list = useQuery({
    queryKey: ['reports', kind],
    queryFn: () => api<{ days: BriefingDay[] }>(`/api/reports?kind=${kind}`),
    retry: false,
  })
  const days = [...(list.data?.days ?? [])].map((d) => d.day).sort((a, b) => b.localeCompare(a))
  const day = picked && days.includes(picked) ? picked : days[0]
  const record = useQuery({
    queryKey: ['report', kind, day],
    queryFn: () => api<PortfolioReportRecord>(`/api/reports/${kind}/${day}`),
    enabled: Boolean(day),
    retry: false,
    refetchInterval: (q) => (q.state.data?.status === 'running' ? pollMs : false),
  })
  const generate = useMutation({
    mutationFn: ({ k, d }: { k: Kind; d: string }) =>
      api<{ started: boolean }>(`/api/reports/${k}/${d}/generate`, { method: 'POST' }),
    onSuccess: (_r, { k, d }) => {
      qc.removeQueries({ queryKey: ['report-status', k, d] })
      setAttempt({ kind: k, day: d })
    },
  })
  const attemptMatches = attempt !== null && attempt.kind === kind && attempt.day === day
  const status = useQuery({
    queryKey: ['report-status', kind, day],
    queryFn: () => api<GenStatus>(`/api/reports/${kind}/${day}/status`),
    enabled: Boolean(day) && (attemptMatches || record.data?.status === 'running'),
    refetchInterval: (q) => (q.state.data && q.state.data.state !== 'running' ? false : pollMs),
    retry: false,
  })
  const finished = status.data !== undefined && status.data.state !== 'running'
  useEffect(() => {
    if (!finished) return
    setAttempt(null)
    void qc.invalidateQueries({ queryKey: ["report", kind, day] })
    void qc.invalidateQueries({ queryKey: ["reports", kind] })
  }, [finished, status.dataUpdatedAt, qc, kind, day])
  const running = record.data?.status === 'running' || attemptMatches || status.data?.state === 'running'
  const data = record.data
  return (
    <section data-section="reports" style={{ marginBottom: 20 }}>
      <h3 style={{ margin: '0 0 8px', display: 'flex', alignItems: 'center', gap: 8 }}>
        周报 / 月报
        <Segmented<Kind>
          size="small"
          aria-label="报告周期"
          value={kind}
          options={[
            { value: 'weekly', label: '周报' },
            { value: 'monthly', label: '月报' },
          ]}
          onChange={(v) => {
            setKind(v)
            setPicked(null)
            generate.reset()
          }}
        />
        {days.length > 0 && (
          <Select
            size="small"
            aria-label="报告日期"
            value={day}
            options={days.map((d) => ({ value: d, label: d }))}
            onChange={setPicked}
            style={{ width: 130 }}
          />
        )}
      </h3>
      {list.isPending ? (
        <Skeleton active paragraph={{ rows: 3 }} />
      ) : !day ? (
        <Empty description={`暂无${kind === 'weekly' ? '周报' : '月报'}（每个交易周 / 月末自动生成）`} />
      ) : data && data.status !== 'running' ? (
        <PortfolioReportView
          record={data}
          generating={running}
          canRegenerate
          generateError={generate.error ? generate.error.message : null}
          onRegenerate={() => day && generate.mutate({ k: kind, d: day })}
        />
      ) : record.isError ? (
        <div style={{ color: '#cf1322' }}>报告读取失败：{(record.error as Error).message}</div>
      ) : (
        <Skeleton active paragraph={{ rows: 3 }} />
      )}
    </section>
  )
}

export function PortfolioTab() {
  const portfolio = useQuery({
    queryKey: ['monitor-portfolio'],
    queryFn: () => api<Block<PortfolioData>>('/api/monitor/portfolio'),
    retry: false,
  })
  const exposure = useQuery({
    queryKey: ['monitor-exposure'],
    queryFn: () => api<Block<ExposureData>>('/api/monitor/exposure'),
    retry: false,
  })
  const p = portfolio.data?.data
  const e = exposure.data?.data
  const s = p?.summary
  const missing = p?.series.missing ?? []
  return (
    <div data-testid="portfolio-tab" style={{ height: '100%', overflow: 'auto', padding: 16, boxSizing: 'border-box' }}>
      <section style={{ marginBottom: 20 }}>
        <h3 style={{ margin: '0 0 8px', display: 'flex', alignItems: 'baseline', gap: 8 }}>
          我的组合
          <BlockMeta block={portfolio.data} staleHint="数据已过期，请先刷新持仓行情" />
        </h3>
        {portfolio.isPending && <Skeleton active paragraph={{ rows: 2 }} />}
        {portfolio.isError && <div style={{ color: '#cf1322' }}>组合数据读取失败：{(portfolio.error as Error).message}</div>}
        {s && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10 }}>
            <Card label="总市值" value={wan(s.total_value)} />
            <Card label="今日盈亏" value={signed(s.today_pnl)} sub={pct(s.today_pct)} color={pnlColor(s.today_pnl)} />
            <Card label="累计盈亏" value={signed(s.total_pnl)} sub={pct(s.total_pct)} color={pnlColor(s.total_pnl)} />
            <Card label="最大回撤" value={s.max_drawdown == null ? '—' : `${(s.max_drawdown * 100).toFixed(2)}%`} />
          </div>
        )}
        {missing.length > 0 && (
          <div data-testid="missing-hint" className="g-muted" style={{ fontSize: 12, marginTop: 6 }}>
            {missing.length} 个标的缺少价格，按成本计：{missing.join('、')}
          </div>
        )}
      </section>

      {p && (
        <>
          <section style={{ marginBottom: 20 }}>
            <h3 style={{ margin: '0 0 8px' }}>收益曲线（对比沪深 300）</h3>
            {p.series.points.length === 0 ? <Empty description="暂无持仓数据" /> : <Chart option={curveOption(p.series)} height={260} />}
          </section>
          <section style={{ marginBottom: 20 }}>
            <h3 style={{ margin: '0 0 8px' }}>资产分布</h3>
            <div style={{ display: 'flex', gap: 12 }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <Chart option={pieOption('按类别', p.allocation.by_kind)} height={220} />
              </div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <Chart option={pieOption('按账户', p.allocation.by_account)} height={220} />
              </div>
            </div>
          </section>
        </>
      )}

      <section style={{ marginBottom: 20 }}>
        <h3 style={{ margin: '0 0 8px', display: 'flex', alignItems: 'baseline', gap: 8 }}>
          行业暴露
          <BlockMeta block={exposure.data} />
          {e?.as_of && (
            <span className="g-muted" style={{ fontSize: 12, fontWeight: 400 }}>
              披露日 {e.as_of}
            </span>
          )}
        </h3>
        {exposure.isError && <div style={{ color: '#cf1322' }}>行业暴露读取失败：{(exposure.error as Error).message}</div>}
        {e && e.rows.length > 0 && <Chart option={exposureOption(e.rows)} height={Math.max(160, e.rows.length * 28)} />}
        {e && e.rows.length === 0 && <div className="g-muted">暂无行业数据</div>}
        {e && e.unknown_value > 0 && (
          <div className="g-muted" style={{ fontSize: 12 }}>
            另有 {wan(e.unknown_value)} 未能归入行业
          </div>
        )}
        {e && e.no_data.length > 0 && (
          <div data-testid="no-data-hint" className="g-muted" style={{ fontSize: 12 }}>
            持仓暂缺：{e.no_data.join('、')}
          </div>
        )}
      </section>

      <AlertsPanel />
      <PortfolioReports />
    </div>
  )
}
