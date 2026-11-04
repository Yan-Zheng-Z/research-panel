import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import type { ReportRecord } from '../api/types'
import { ReportView } from './ReportView'

function record(kind: 'midday' | 'close', content: Partial<ReportRecord['content']> = {}): ReportRecord {
  return {
    kind,
    day: '2026-11-04',
    status: 'done',
    created_at: '2026-11-04 12:10:00',
    window_start: '2026-11-04T09:30:00',
    window_end: '2026-11-04T11:30:00',
    model: 'deepseek-flash',
    prompt_tokens: 10,
    completion_tokens: 5,
    template: { id: kind, kind, name: kind, params: { highlight_count: 3, tone: '', focus: '', extra: '', model: null }, builtin: 1, updated_at: '' },
    sources: [],
    error: null,
    content: {
      highlights: { items: [], error: null, consistency_done: false },
      holdings: [],
      macro: { items: [], error: null },
      overnight: { items: [], error: null },
      market_news: { items: [], error: null },
      verification: { total: 0, verified: 0, unverified: 0 },
      omitted: {},
      usage: { prompt_tokens: 0, completion_tokens: 0, calls: 0, cached_calls: 0 },
      ...content,
    },
  }
}

const props = {
  generating: false,
  busy: false,
  canRegenerate: true,
  generateError: null,
  actionError: null,
  onRegenerate: () => {},
}

it('午报：标题与风险提示，没有模板设置按钮', () => {
  render(
    <ReportView
      record={record('midday', { watch: { items: [{ text: '关注午后量能', checks: [] }], error: null } })}
      {...props}
    />,
  )
  expect(screen.getByText('午后待验证')).toBeInTheDocument()
  expect(screen.getByText('以上为基于公开数据的分析，不构成投资建议')).toBeInTheDocument()
  expect(screen.getByText(/本份午报/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '模板设置' })).toBeNull()
  expect(screen.queryByText('明日关注')).toBeNull()
})

it('复盘：明日关注，tomorrow 只有错误时显示错误', () => {
  render(
    <ReportView
      record={record('close', {
        watch: { items: [{ text: '明日关注北向', checks: [] }], error: null },
        tomorrow: { macro: [], error: '宏观日历获取失败' },
      })}
      {...props}
    />,
  )
  expect(screen.getByText('明日关注')).toBeInTheDocument()
  expect(screen.getByText('宏观日历获取失败')).toBeInTheDocument()
})

it('缺少新字段的空记录也能渲染', () => {
  render(<ReportView record={record('close', { holdings: [] })} {...props} />)
  expect(screen.getByTestId('report-view')).toBeInTheDocument()
  expect(screen.getByText('暂无持仓数据')).toBeInTheDocument()
})

it('只读时不显示任何操作按钮', () => {
  render(<ReportView record={record('midday')} {...props} readOnly />)
  expect(screen.queryByRole('button', { name: '重新生成' })).toBeNull()
})

it('前一日净值不加上午 / 全天前缀', () => {
  const base = record('close', {
    holdings: [
      {
        instrument: { id: 3, kind: 'fund', code: '000001', name: '某基金', exchange: null },
        group: '持仓',
        quote: { pct: 0.5, kind: 'nav', as_of: '2026-11-03' },
        news: [],
        error: null,
      },
    ],
  })
  render(<ReportView record={base} {...props} />)
  expect(screen.getByText('净值 11-03 +0.50%')).toBeInTheDocument()
})

it('气泡：指数不重复加号，成交额显示金额与同时段变化', () => {
  render(
    <ReportView
      record={record('midday', {
        bubbles: [
          { source: 1, time: '', url: null, title: '上证指数', fields: { 最新价: '4000.12', 涨跌幅: '+0.52%' } },
          { source: 2, time: '', url: null, title: '深证成指', fields: { 涨跌幅: '-0.31%' } },
          { source: 3, time: '', url: null, title: '两市成交额', fields: { '成交额(亿元)': '16200.00', 比上一交易日同时段: '+12.0%' } },
          { source: 4, time: '', url: null, title: '两市成交额', fields: { '成交额(亿元)': '9000.00' } },
        ],
      })}
      {...props}
    />,
  )
  const texts = screen.getAllByTestId('kpi-bubble').map((el) => el.textContent)
  expect(texts[0]).toBe('上证指数 +0.52%')
  expect(texts[1]).toBe('深证成指 -0.31%')
  expect(texts[2]).toBe('两市成交额 16200.00 亿（比上一交易日同时段 +12.0%）')
  expect(texts[3]).toBe('两市成交额 9000.00 亿')
})
