import { useMemo, useState } from 'react'
import { Button, Radio, Switch } from 'antd'
import type { EChartsOption } from 'echarts'
import { Chart } from '../charts/Chart'
import { DataBlock } from './DataBlock'
import { useBlock } from './useBlock'
import { mdHm } from '../format'

const UP = '#cf1322'
const DOWN = '#389e0d'

export type KlineRow = {
  date: string
  open: number
  high: number
  low: number
  close: number
  volume: number | null
  amount: number | null
  turnover: number | null
  dif?: number | null
  dea?: number | null
  macd?: number | null
}
type IndexRow = { date: string; close: number }

const PERIODS = [
  { label: '5 分', value: '5m' },
  { label: '15 分', value: '15m' },
  { label: '30 分', value: '30m' },
  { label: '60 分', value: '60m' },
  { label: '日', value: 'day' },
  { label: '周', value: 'week' },
  { label: '月', value: 'month' },
] as const
type Period = (typeof PERIODS)[number]['value']
const PERIOD_KEY = 'rp.klinePeriod'

const isMinute = (p: Period) => p === '5m' || p === '15m' || p === '30m' || p === '60m'

/** 读取上次选择的周期；localStorage 不可用或值无效时回退到"日" */
function loadPeriod(): Period {
  try {
    const saved = localStorage.getItem(PERIOD_KEY)
    if (saved && PERIODS.some((p) => p.value === saved)) return saved as Period
  } catch {
    /* 隐私模式等情况下忽略 */
  }
  return 'day'
}

const byDate = (rows: KlineRow[]) => [...rows].sort((a, b) => a.date.localeCompare(b.date))

function klineOption(rows: KlineRow[], index: IndexRow[] | null, period: Period): EChartsOption {
  const dates = rows.map((r) => r.date)
  const minute = isMinute(period)

  // 沪深 300 归一化到 100，放在价格图右侧独立纵轴，避免压低价格刻度
  let overlay: (number | null)[] | null = null
  if (index) {
    const map = new Map(index.map((r) => [r.date, r.close]))
    let base: number | null = null
    overlay = rows.map((r) => {
      const v = map.get(r.date)
      if (v == null) return null
      if (base == null) base = v
      return +((v / base) * 100).toFixed(2)
    })
  }

  const series: NonNullable<EChartsOption['series']> = [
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
    {
      type: 'line',
      name: 'DIF',
      xAxisIndex: 2,
      yAxisIndex: 2,
      showSymbol: false,
      data: rows.map((r) => r.dif ?? null),
      lineStyle: { width: 1, color: '#d4b106' },
      itemStyle: { color: '#d4b106' },
    },
    {
      type: 'line',
      name: 'DEA',
      xAxisIndex: 2,
      yAxisIndex: 2,
      showSymbol: false,
      data: rows.map((r) => r.dea ?? null),
      lineStyle: { width: 1, color: '#1677ff' },
      itemStyle: { color: '#1677ff' },
    },
    {
      type: 'bar',
      name: 'MACD(12,26,9)',
      xAxisIndex: 2,
      yAxisIndex: 2,
      barMaxWidth: 4,
      data: rows.map((r) => ({
        value: r.macd ?? null,
        itemStyle: { color: r.macd == null ? undefined : r.macd >= 0 ? UP : DOWN },
      })),
    },
  ]
  if (overlay) {
    series.push({
      type: 'line',
      name: '沪深 300',
      xAxisIndex: 0,
      yAxisIndex: 3,
      showSymbol: false,
      connectNulls: true,
      data: overlay,
      lineStyle: { width: 1, opacity: 0.8, color: '#8c8c8c' },
      itemStyle: { color: '#8c8c8c' },
    })
  }

  const yAxis: NonNullable<EChartsOption['yAxis']> = [
    { type: 'value', scale: true, gridIndex: 0, splitLine: { lineStyle: { opacity: 0.2 } } },
    { type: 'value', gridIndex: 1, splitNumber: 2, axisLabel: { show: false }, splitLine: { show: false } },
    { type: 'value', gridIndex: 2, splitNumber: 2, axisLabel: { fontSize: 10 }, splitLine: { lineStyle: { opacity: 0.15 } } },
  ]
  if (overlay) {
    yAxis.push({ type: 'value', scale: true, gridIndex: 0, position: 'right', splitLine: { show: false }, axisLabel: { fontSize: 10 } })
  }

  return {
    animation: false,
    tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
    legend: { data: ['DIF', 'DEA', 'MACD(12,26,9)'], top: 0, right: 12 },
    grid: [
      { left: 56, right: overlay ? 56 : 12, top: 28, height: '42%' },
      { left: 56, right: overlay ? 56 : 12, top: '58%', height: '12%' },
      { left: 56, right: overlay ? 56 : 12, top: '74%', height: '16%' },
    ],
    xAxis: [
      { type: 'category', data: dates, gridIndex: 0, axisLabel: { show: false }, axisTick: { show: false } },
      { type: 'category', data: dates, gridIndex: 1, axisLabel: { show: false }, axisTick: { show: false } },
      {
        type: 'category',
        data: dates,
        gridIndex: 2,
        axisLabel: minute ? { formatter: (v: string) => mdHm(v) } : {},
      },
    ],
    yAxis,
    // 三栏共用同一组日期，dataZoom 同时作用于三个横轴，缩放 / 平移联动
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1, 2], start: dates.length > 120 ? 100 - (120 / dates.length) * 100 : 0, end: 100 },
      { type: 'slider', xAxisIndex: [0, 1, 2], start: dates.length > 120 ? 100 - (120 / dates.length) * 100 : 0, end: 100, bottom: 2, height: 16 },
    ],
    series,
  }
}

/** 股票与 ETF 共用的 K 线 + 成交量 + MACD 三栏图；自己管理周期与叠加状态 */
export function KlineChart({ instrumentId }: { instrumentId: number }) {
  const [period, setPeriod] = useState<Period>(loadPeriod)
  const [overlay, setOverlay] = useState(false)

  const minute = isMinute(period)
  const kline = useBlock<KlineRow[]>(instrumentId, 'kline', { period })
  const index = useBlock<IndexRow[]>(instrumentId, 'index', undefined, overlay && !minute)

  const changePeriod = (p: Period) => {
    setPeriod(p)
    try {
      localStorage.setItem(PERIOD_KEY, p)
    } catch {
      /* 忽略写入失败，本次会话仍按选择的周期显示 */
    }
  }

  const klineRows = kline.block?.data
  const sorted = useMemo(() => (klineRows ? byDate(klineRows) : []), [klineRows])
  const indexRows = index.block?.data
  const showOverlay = overlay && !minute
  const option = useMemo(() => {
    if (!sorted.length) return null
    if (showOverlay && !indexRows) return null
    return klineOption(sorted, showOverlay && indexRows ? indexRows : null, period)
  }, [sorted, indexRows, showOverlay, period])

  return (
    <div>
      <div style={{ display: 'flex', gap: 16, alignItems: 'center', marginBottom: 8, flexWrap: 'wrap' }}>
        <strong>K 线</strong>
        <Radio.Group
          optionType="button"
          size="small"
          value={period}
          onChange={(e) => changePeriod(e.target.value as Period)}
          options={PERIODS.map((p) => ({ label: p.label, value: p.value }))}
        />
        <span>
          <Switch
            size="small"
            checked={overlay}
            disabled={minute}
            onChange={setOverlay}
            aria-label="K 线叠加沪深 300"
          />{' '}
          叠加沪深 300
        </span>
        {minute && <span className="g-muted">仅日 / 周 / 月可叠加</span>}
      </div>
      <DataBlock title="K 线" block={kline.block} onRetry={() => void kline.refresh()}>
        {() =>
          !sorted.length ? (
            <div className="g-muted">暂无</div>
          ) : showOverlay && index.block?.status === 'error' ? (
            <div>
              <div className="g-muted">沪深 300 获取失败：{index.block.error ?? '数据暂不可用'}</div>
              <Button size="small" style={{ marginTop: 8 }} onClick={() => void index.refresh().catch(() => undefined)}>
                重试
              </Button>
            </div>
          ) : showOverlay && !indexRows ? (
            <div className="g-muted">正在获取沪深 300…</div>
          ) : (
            option && <Chart option={option} height={360} />
          )
        }
      </DataBlock>
    </div>
  )
}
