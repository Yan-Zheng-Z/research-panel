import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import type { PortfolioReportRecord } from '../api/types'
import { PortfolioReportView } from './PortfolioReportView'

const record = {
  kind: 'weekly',
  day: '2026-11-06',
  status: 'done',
  created_at: '2026-11-06 16:00:00',
  window_start: '2026-11-02T00:00:00',
  window_end: '2026-11-06T16:00:00',
  model: 'deepseek-flash',
  prompt_tokens: 1,
  completion_tokens: 1,
  template: { id: 'weekly', kind: 'weekly', name: 'w', params: { highlight_count: 3, tone: '', focus: '', extra: '', model: null }, builtin: 1, updated_at: '' },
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
    watch: { items: [{ text: '关注下周政策', checks: [] }], error: null },
    movers: [
      { instrument: { kind: 'stock', code: '600519', name: '贵州茅台' }, pct: 0.052, pct_text: '+5.20%', reason: { text: '资料中未提及', checks: [] }, reason_error: null },
      { instrument: { kind: 'fund', code: '110011', name: '某基金' }, pct: -0.031, pct_text: '-3.10%', reason: null, reason_error: '今日 token 已用完' },
    ],
  },
} as PortfolioReportRecord

it('周报：涨跌持仓红涨绿跌并显示原因，下期关注', () => {
  render(<PortfolioReportView record={record} generating={false} canRegenerate generateError={null} onRegenerate={() => {}} />)
  const rows = screen.getAllByTestId('mover-row')
  expect(rows).toHaveLength(2)
  expect(screen.getByText('+5.20%')).toHaveStyle({ color: '#cf1322' })
  expect(screen.getByText('-3.10%')).toHaveStyle({ color: '#389e0d' })
  expect(screen.getByText('资料中未提及')).toBeInTheDocument()
  expect(screen.getByText(/原因暂不可用：今日 token 已用完/)).toBeInTheDocument()
  expect(screen.getByText('下期关注')).toBeInTheDocument()
})
