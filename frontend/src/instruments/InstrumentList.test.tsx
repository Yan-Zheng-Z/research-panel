import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, test, vi } from 'vitest'
import { InstrumentList } from './InstrumentList'
import { WorkspaceSwitcher } from '../shell/WorkspaceSwitcher'
import { SelectionProvider } from '../state/selection'

const state = vi.hoisted(() => ({ current: 'w1' }))

const pos = (id: number, name: string, account: string, closed = false) => ({
  instrument: { id, kind: 'stock', code: '60000' + id, name, exchange: 'SH' },
  account: { id, name: account },
  quantity: closed ? '0.0000' : '100.0000',
  closed,
})

vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string, init?: { method?: string }) => {
    if (path === '/api/workspaces' && !init?.method) {
      return {
        workspaces: [
          { id: 'w1', name: '个人', created_at: 'x' },
          { id: 'w2', name: '研究', created_at: 'x' },
        ],
        current: state.current,
      }
    }
    if (path === '/api/workspaces/w2/activate') state.current = 'w2'
    if (path === '/api/positions') {
      return state.current === 'w1'
        ? [pos(1, '浦发银行', '东兴证券'), pos(2, '老标的', '支付宝', true)]
        : [pos(3, '研究空间标的', '东兴证券')]
    }
    if (path === '/api/watchlist') {
      return [{ id: 9, kind: 'etf', code: '510300', name: '沪深300ETF', exchange: 'SH', note: '', added_at: 'x' }]
    }
    return {}
  }),
}))

test('groups holdings by account, greys closed, lists watchlist, refetches after workspace switch', async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <SelectionProvider>
        <WorkspaceSwitcher />
        <InstrumentList />
      </SelectionProvider>
    </QueryClientProvider>,
  )
  expect(await screen.findByText('浦发银行')).toBeVisible()
  expect(screen.getByText('东兴证券')).toBeVisible()
  expect(screen.getByText('支付宝')).toBeVisible()
  expect(screen.getByText('已清仓')).toBeVisible()
  expect(screen.getByText('沪深300ETF')).toBeVisible()
  expect(screen.getByText('ETF')).toBeVisible()

  await userEvent.click(screen.getByRole('button', { name: /个人/ }))
  await userEvent.click(await screen.findByText('研究'))
  expect(await screen.findByText('研究空间标的')).toBeVisible()
  expect(screen.queryByText('浦发银行')).not.toBeInTheDocument()
})

test('持仓行可移除：二次确认后删除该账户下的流水', async () => {
  state.current = 'w1'
  const { api } = await import('../api/client')
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <SelectionProvider>
        <InstrumentList />
      </SelectionProvider>
    </QueryClientProvider>,
  )
  expect(await screen.findByText('浦发银行')).toBeVisible()
  const removes = screen.getAllByRole('button', { name: '移除' })
  expect(removes).toHaveLength(2)
  await userEvent.click(removes[0])
  expect(await screen.findByText(/删除「浦发银行」在「东兴证券」下的全部流水/)).toBeInTheDocument()
  expect(api).not.toHaveBeenCalledWith('/api/positions/1?account_id=1', { method: 'DELETE' })
  await userEvent.click(screen.getByRole('button', { name: '确认移除' }))
  expect(api).toHaveBeenCalledWith('/api/positions/1?account_id=1', { method: 'DELETE' })
})

test('持仓与关注行显示交易规则标签，T+0 醒目并有说明', async () => {
  state.current = 'w1'
  const { api } = await import('../api/client')
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path === '/api/positions')
      return [{ ...pos(1, '沪深300ETF', '东兴证券'), settle: { label: 'T+1', t0: false, hint: '股票类 ETF' } }]
    if (path === '/api/watchlist')
      return [{ id: 9, kind: 'etf', code: '518880', name: '黄金ETF', exchange: 'SH', note: '', added_at: 'x', settle: { label: 'T+0', t0: true, hint: '当天买入当天可卖' } }]
    return {}
  })
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <SelectionProvider>
        <InstrumentList />
      </SelectionProvider>
    </QueryClientProvider>,
  )
  expect(await screen.findByLabelText('交易规则 T+0')).toHaveClass('ant-tag-gold')
  expect(screen.getByLabelText('交易规则 T+1')).not.toHaveClass('ant-tag-gold')
})
