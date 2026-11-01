import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { HoldingTab } from './HoldingTab'
import type { Instrument } from '../api/types'

const holding = vi.hoisted(() => ({ rows: [] as unknown[] }))

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string) => {
    if (path.endsWith('/holding')) return holding.rows
    return []
  }),
}))

const row = {
  account: { id: 7, name: '主账户' }, // 与后端 /api/archive/{id}/holding 一致

  quantity: '100',
  diluted_unit: '10.5',
  avg_unit: '11',
  price: '12.3456',
  price_kind: 'close',
  price_as_of: '2026-10-30',
  market_value: '1234.56',
  floating_pnl: '184.56',
  floating_pnl_pct: '17.58',
  holding_days: 30,
}

function renderTab(inst: Instrument) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <HoldingTab instrument={inst} />
    </QueryClientProvider>,
  )
}
const stock: Instrument = { id: 1, kind: 'stock', code: '600519', name: '茅台', exchange: 'SH' }
const fund: Instrument = { id: 2, kind: 'fund', code: '110011', name: '基金', exchange: null }

it('持仓页显示收盘价来源和盈亏', async () => {
  holding.rows = [row]
  renderTab(stock)
  expect(await screen.findByText('主账户')).toBeInTheDocument()
  expect(screen.getByText('收盘')).toBeInTheDocument()
  expect(screen.getByText('+184.56（+17.58%）')).toBeInTheDocument()
  expect(screen.getByText('30 天')).toBeInTheDocument()
})

it('持仓页对场外基金显示估算标签', async () => {
  holding.rows = [{ ...row, price_kind: 'estimate', price_as_of: '20261030143000' }]
  renderTab(fund)
  expect(await screen.findByText('估算')).toBeInTheDocument()
  expect(screen.getByText(/10-30 14:30/)).toBeInTheDocument()
})

it('持仓页价格缺失显示 —', async () => {
  holding.rows = [{ ...row, price: null, price_kind: null, price_as_of: null, market_value: null, floating_pnl: null, floating_pnl_pct: null }]
  renderTab(stock)
  expect(await screen.findByText('现价：—')).toBeInTheDocument()
  expect(screen.getByText('浮动盈亏：—')).toBeInTheDocument()
})

it('基金净值/估算价格显示 4 位小数，股票 2 位', async () => {
  holding.rows = [{ ...row, price: '1.23456', price_kind: 'nav' }]
  const { unmount } = renderTab(fund)
  expect(await screen.findByText('现价：1.2346')).toBeInTheDocument()
  unmount()
  holding.rows = [{ ...row, price: '12.3456', price_kind: 'close' }]
  renderTab(stock)
  expect(await screen.findByText('现价：12.35')).toBeInTheDocument()
})

it('场外基金的摊薄成本和持仓均价显示 4 位小数', async () => {
  holding.rows = [{ ...row, diluted_unit: '2.27590837', avg_unit: '2.27590837', price_kind: 'nav' }]
  renderTab(fund)
  expect(await screen.findByText(/摊薄成本：2\.2759/)).toBeInTheDocument()
  expect(screen.getByText('持仓均价：2.2759')).toBeInTheDocument()
})
