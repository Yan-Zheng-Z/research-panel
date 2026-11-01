import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider } from 'antd'
import { beforeEach, expect, test, vi } from 'vitest'
import { TransactionDialog } from './TransactionDialog'

const mocks = vi.hoisted(() => {
  class ApiError extends Error {
    status: number
    field?: string
    constructor(status: number, message: string, field?: string) {
      super(message)
      this.status = status
      this.field = field
    }
  }
  return { ApiError, postError: null as Error | null }
})

vi.mock('../api/client', () => ({
  ApiError: mocks.ApiError,
  api: vi.fn(async (path: string, init?: { method?: string }) => {
    if (path === '/api/accounts') return [{ id: 1, name: '东兴证券' }]
    if (path === '/api/transactions' && init?.method === 'POST') {
      if (mocks.postError) throw mocks.postError
      return {}
    }
    return {}
  }),
}))

const inst = { id: 1, kind: 'stock' as const, code: '600519', name: '贵州茅台', exchange: 'SH' }
const fund = { id: 2, kind: 'fund' as const, code: '020553', name: '南方半导体产业股票发起A', exchange: null }

async function renderDialog(instrument: typeof inst | typeof fund = inst) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <QueryClientProvider client={qc}>
        <TransactionDialog open instrument={instrument} onClose={() => {}} />
      </QueryClientProvider>
    </ConfigProvider>,
  )
  await screen.findByText('东兴证券')
}

async function pickType(label: string) {
  await userEvent.click(screen.getByRole('combobox', { name: '流水类型' }))
  await userEvent.click(await screen.findByTitle(label))
}

async function fillSell() {
  await pickType('卖出')
  await userEvent.type(screen.getByLabelText('交易日期'), '2026-10-01')
  await userEvent.type(screen.getByLabelText('数量'), '999')
  await userEvent.type(screen.getByLabelText('价格'), '10')
  await userEvent.click(screen.getByRole('button', { name: /保\s*存/ }))
}

beforeEach(() => {
  mocks.postError = null
})

test('422 message shown on oversell', async () => {
  mocks.postError = new mocks.ApiError(422, '卖出数量超过持有数量')
  await renderDialog()
  await fillSell()
  expect(await screen.findByText('卖出数量超过持有数量')).toBeVisible()
})

test('422 with matching field is shown under that field', async () => {
  mocks.postError = new mocks.ApiError(422, '数量必须大于 0', 'quantity')
  await renderDialog()
  await fillSell()
  expect(await screen.findByText('数量必须大于 0')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('fields follow the type; initial holding shows hint, buy shows DCA', async () => {
  await renderDialog()
  expect(screen.getByLabelText('定投')).toBeInTheDocument()
  expect(screen.getByLabelText('手续费')).toBeInTheDocument()
  await pickType('初始持仓')
  expect(screen.getByText('填写东兴或支付宝 App 里显示的持有数量和成本价即可')).toBeVisible()
  expect(screen.queryByLabelText('定投')).not.toBeInTheDocument()
  expect(screen.queryByLabelText('手续费')).not.toBeInTheDocument()
  await pickType('送转/拆分')
  expect(screen.getByLabelText('拆分比例')).toBeInTheDocument()
  expect(screen.queryByLabelText('数量')).not.toBeInTheDocument()
})

test('场外基金买入按金额 + 份额录入，不填价格', async () => {
  const { api } = await import('../api/client')
  await renderDialog(fund)
  expect(screen.queryByLabelText('价格')).toBeNull()
  await userEvent.type(screen.getByLabelText('交易日期'), '2026-02-03')
  await userEvent.type(screen.getByLabelText('买入金额（元，含手续费）'), '2000')
  await userEvent.type(screen.getByLabelText('确认份额'), '878.77')
  expect(screen.getByText(/折合成交净值约 2\.2759/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: /保\s*存/ }))
  const call = vi.mocked(api).mock.calls.find(([path, init]) => path === '/api/transactions' && init?.method === 'POST')
  const body = JSON.parse(String(call![1]!.body))
  expect(body).toMatchObject({ type: 'BUY', amount: '2000', quantity: '878.77', trade_date: '2026-02-03' })
  expect(body.price).toBeUndefined()
})

test('场外基金卖出填卖出份额和到账金额', async () => {
  await renderDialog(fund)
  await pickType('卖出')
  expect(screen.getByLabelText('卖出份额')).toBeInTheDocument()
  expect(screen.getByLabelText('到账金额（元，已扣手续费）')).toBeInTheDocument()
  expect(screen.queryByLabelText('价格')).toBeNull()
})
