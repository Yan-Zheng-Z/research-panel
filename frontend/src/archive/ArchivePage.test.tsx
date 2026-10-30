import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { ArchivePage } from './ArchivePage'
import { SelectionProvider, useSelection } from '../state/selection'
import type { Instrument } from '../api/types'
import { useEffect } from 'react'

const loading = { status: 'loading', data: null, fetched_at: null, source: null, error: null, last_success_at: null, stale: false }
const ok = (data: unknown) => ({ ...loading, status: 'ok', data, fetched_at: '2026-10-30T15:31:00' })

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string) => {
    if (path === '/api/market/status') return { trading_day: true, session: 'closed', now: '', next_open: null, calendar: null }
    if (path === '/api/settings') return { 'refresh.intraday_seconds': 30 }
    if (path === '/api/quotes') return []
    if (path.endsWith('/blocks/profile')) return ok([{ industry: '白酒' }])
    if (path.includes('/blocks/')) return loading
    if (/^\/api\/quotes\/\d+$/.test(path))
      return ok({ price: 1500, change: 12, pct: 0.8, total_mv: 1.88e12, bids: [], asks: [], time: '20261030150000' })
    if (path.endsWith('/intraday')) return ok({ trade_date: '2026-10-30', rows: [] })
    return []
  }),
}))

function Pick({ inst }: { inst: Instrument }) {
  const { select } = useSelection()
  useEffect(() => select(inst), [inst, select])
  return <ArchivePage />
}

function renderPage(inst: Instrument) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <SelectionProvider>
        <Pick inst={inst} />
      </SelectionProvider>
    </QueryClientProvider>,
  )
}

it('股票档案显示股票的标签页', async () => {
  renderPage({ id: 1, kind: 'stock', code: '600519', name: '贵州茅台', exchange: 'SH' })
  expect(await screen.findByRole('tab', { name: '研报' })).toBeInTheDocument()
  expect(screen.queryByRole('tab', { name: '基金经理' })).toBeNull()
  expect(await screen.findAllByText('行业：白酒')).not.toHaveLength(0)
  expect(await screen.findByText('1500.00')).toBeInTheDocument()
})

it('基金档案显示基金的标签页', async () => {
  renderPage({ id: 2, kind: 'fund', code: '110011', name: '易方达中小盘', exchange: null })
  expect(await screen.findByRole('tab', { name: '持仓穿透' })).toBeInTheDocument()
  expect(screen.queryByRole('tab', { name: '研报' })).toBeNull()
  expect(screen.getByRole('tab', { name: '基金经理' })).toBeInTheDocument()
})
