import { useMemo, useState } from 'react'
import { Radio, Switch, Table, Tooltip } from 'antd'
import type { EChartsOption } from 'echarts'
import { Chart } from '../../charts/Chart'
import { DataBlock } from '../DataBlock'
import { IntradayPanel } from '../IntradayPanel'
import { KlineChart } from '../KlineChart'
import { Stat } from '../Stat'
import { useBlock } from '../useBlock'
import { pnlColor } from '../../format'
import type { Block, Instrument } from '../../api/types'
import { num, pct } from '../stock/util'

type Nav = { date: string; unit: number; acc: number; daily_pct: number | null }
type IndexRow = { date: string; close: number }
type Metrics = {
  returns: Record<'1m' | '3m' | '1y' | '3y' | 'since_inception', number | null>
  max_drawdown: number | null
  volatility: number | null
  sharpe: number | null
  based_on?: string
}
type Ranking = { kind: string; period: string; return_pct: number | null; max_drawdown_pct: number | null; rank: string }
type Premium = { date: string; close: number | null; nav: number | null; premium_pct: number | null }
type Overview = Record<string, string | null>

type Range = '1y' | '3y' | 'all'
const RETURN_LABELS: [keyof Metrics['returns'], string][] = [
  ['1m', '近 1 月'],
  ['3m', '近 3 月'],
  ['1y', '近 1 年'],
  ['3y', '近 3 年'],
  ['since_inception', '成立来'],
]
export const RISK_NOTE = '基于累计净值；无风险利率 1.5%；年化按 250 个交易日'

const fracPct = (v: number | null | undefined, signed = false) =>
  v == null || !Number.isFinite(v) ? '—' : `${signed && v > 0 ? '+' : ''}${(v * 100).toFixed(2)}%`

function rangeStart(last: string, range: Range): string | null {
  if (range === 'all') return null
  const y = Number(last.slice(0, 4)) - (range === '1y' ? 1 : 3)
  return `${y}${last.slice(4)}`
}

function navOption(rows: Nav[], index: IndexRow[] | null): EChartsOption {
  const base = rows[0]?.acc
  const series: EChartsOption['series'] = [
    { type: 'line', name: '累计净值', showSymbol: false, data: rows.map((r) => (base ? +((r.acc / base) * 100).toFixed(2) : null)) },
  ]
  if (index) {
    const idx = new Map(index.map((r) => [r.date, r.close]))
    const idxBase = rows.map((r) => idx.get(r.date)).find((v) => v != null)
    series.push({
      type: 'line',
      name: '沪深 300',
      showSymbol: false,
      connectNulls: true,
      data: rows.map((r) => {
        const v = idx.get(r.date)
        return v != null && idxBase ? +((v / idxBase) * 100).toFixed(2) : null
      }),
    })
  }
  return {
    animation: false,
    tooltip: { trigger: 'axis' },
    legend: { data: index ? ['累计净值', '沪深 300'] : ['累计净值'], top: 0 },
    grid: { left: 48, right: 12, top: 28, bottom: 28 },
    xAxis: { type: 'category', data: rows.map((r) => r.date) },
    yAxis: { type: 'value', scale: true, splitLine: { lineStyle: { opacity: 0.2 } } },
    series,
  }
}

const FEES: [string, string][] = [
  ['mgmt_fee', '管理费'],
  ['custody_fee', '托管费'],
  ['sales_fee', '销售服务费'],
  ['max_subscribe_fee', '最高认购费'],
]
const INFO: [string, string][] = [
  ['net_assets', '规模'],
  ['inception', '成立日'],
  ['company', '基金公司'],
  ['benchmark', '业绩比较基准'],
]

export function OverviewTab({ instrument }: { instrument: Instrument }) {
  const id = instrument.id
  const isEtf = instrument.kind === 'etf'
  const [range, setRange] = useState<Range>('1y')
  const [overlay, setOverlay] = useState(false)
  const nav = useBlock<Nav[]>(id, 'nav')
  const index = useBlock<IndexRow[]>(id, 'index', undefined, overlay)
  const metrics = useBlock<Metrics>(id, 'metrics')
  const ranking = useBlock<Ranking[]>(id, 'ranking')
  const overview = useBlock<Overview[]>(id, 'overview')
  const premium = useBlock<Premium | null>(id, 'premium', undefined, isEtf)

  const navRows = nav.block?.data
  const indexRows = index.block?.data
  const option = useMemo(() => {
    if (!navRows?.length) return null
    const sorted = [...navRows].sort((a, b) => a.date.localeCompare(b.date))
    const lo = rangeStart(sorted[sorted.length - 1].date, range)
    const clipped = lo ? sorted.filter((r) => r.date >= lo) : sorted
    if (!clipped.length) return null
    if (!overlay) return navOption(clipped, null)
    if (!indexRows) return null
    const a = clipped[0].date
    const b = clipped[clipped.length - 1].date
    return navOption(clipped, indexRows.filter((r) => r.date >= a && r.date <= b))
  }, [navRows, indexRows, range, overlay])

  // 折溢价允许 ok 但无数据（null）：显示"暂无"而不是"数据暂不可用"
  const prem: Block<Premium> | undefined = premium.block
    ? ({ ...premium.block, data: premium.block.status === 'ok' && premium.block.data == null ? ({} as Premium) : premium.block.data } as Block<Premium>)
    : undefined
  const ov = overview.block?.data?.[0]

  return (
    <div>
      {isEtf && <IntradayPanel instrumentId={id} />}

      <div style={{ display: 'flex', gap: 16, alignItems: 'center', marginBottom: 8, flexWrap: 'wrap' }}>
        <strong>净值走势（累计净值，起点 = 100）</strong>
        <Radio.Group
          optionType="button"
          size="small"
          value={range}
          onChange={(e) => setRange(e.target.value)}
          options={[
            { label: '近 1 年', value: '1y' },
            { label: '近 3 年', value: '3y' },
            { label: '成立来', value: 'all' },
          ]}
        />
        <span>
          <Switch size="small" checked={overlay} onChange={setOverlay} aria-label="叠加沪深 300" /> 叠加沪深 300
        </span>
      </div>
      <DataBlock block={nav.block} onRetry={() => void nav.refresh()}>
        {(rows) =>
          !rows.length ? (
            <div className="g-muted">暂无</div>
          ) : overlay && !indexRows ? (
            <div className="g-muted">正在获取沪深 300…</div>
          ) : (
            option && <Chart option={option} height={300} />
          )
        }
      </DataBlock>

      {isEtf && <KlineChart instrumentId={id} />}

      <DataBlock title="收益" block={metrics.block} onRetry={() => void metrics.refresh()}>
        {(m) => (
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {RETURN_LABELS.map(([k, label]) => (
              <Stat key={k} label={label} value={fracPct(m.returns?.[k], true)} color={pnlColor(m.returns?.[k])} />
            ))}
          </div>
        )}
      </DataBlock>

      <DataBlock title="风险" block={metrics.block} onRetry={() => void metrics.refresh()}>
        {(m) => (
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <Stat label={<Tooltip title={RISK_NOTE}><span>最大回撤</span></Tooltip>} value={fracPct(m.max_drawdown)} />
            <Stat label={<Tooltip title={RISK_NOTE}><span>年化波动率</span></Tooltip>} value={fracPct(m.volatility)} />
            <Stat label={<Tooltip title={RISK_NOTE}><span>夏普比率</span></Tooltip>} value={num(m.sharpe)} />
          </div>
        )}
      </DataBlock>

      {isEtf && (
        <DataBlock title="折溢价" block={prem} onRetry={() => void premium.refresh()}>
          {(p) =>
            p.date ? (
              <div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <Stat label="日期" value={p.date} />
                  <Stat label="收盘价" value={num(p.close, 3)} />
                  <Stat label="单位净值" value={num(p.nav, 4)} />
                  <Stat
                    label="折溢价率"
                    value={p.premium_pct == null ? '—' : `${p.premium_pct > 0 ? '+' : ''}${p.premium_pct.toFixed(2)}%`}
                    color={pnlColor(p.premium_pct)}
                  />
                </div>
                <div className="g-muted" style={{ fontSize: 12, marginTop: 4 }}>按收盘价与当日净值计算</div>
              </div>
            ) : (
              <div className="g-muted">暂无</div>
            )
          }
        </DataBlock>
      )}

      <DataBlock title="同类排名" block={ranking.block} onRetry={() => void ranking.refresh()}>
        {(rows) =>
          rows.length === 0 ? (
            <div className="g-muted">暂无</div>
          ) : (
            <Table<Ranking>
              size="small"
              pagination={false}
              rowKey={(r) => r.kind + r.period}
              dataSource={rows}
              columns={[
                { title: '类别', dataIndex: 'kind' },
                { title: '周期', dataIndex: 'period' },
                { title: '收益', dataIndex: 'return_pct', render: (v: number | null) => <span style={{ color: pnlColor(v) }}>{pct(v)}</span> },
                { title: '最大回撤', dataIndex: 'max_drawdown_pct', render: (v: number | null) => pct(v == null ? v : -Math.abs(v)) }, // 与指标卡一致显示为负
                { title: '排名', dataIndex: 'rank' },
              ]}
            />
          )
        }
      </DataBlock>

      <DataBlock title="基本信息与费率" block={overview.block} onRetry={() => void overview.refresh()}>
        {(rows) =>
          !ov ? (
            rows.length === 0 && <div className="g-muted">暂无</div>
          ) : (
            <div style={{ lineHeight: 1.8 }}>
              {[...FEES, ...INFO].map(([k, label]) => (
                <div key={k} style={{ display: 'flex', gap: 8 }}>
                  <span className="g-muted" style={{ minWidth: 90 }}>{label}</span>
                  <span>{ov[k] || '—'}</span>
                </div>
              ))}
            </div>
          )
        }
      </DataBlock>
    </div>
  )
}
