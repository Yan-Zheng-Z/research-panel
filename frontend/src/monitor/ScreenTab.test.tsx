import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import { ScreenTab } from './ScreenTab'

const st = vi.hoisted(() => ({
  screens: [] as unknown[],
  queue: [] as unknown[],
  search: null as unknown,
  status: { state: 'idle', done: 0, total: 0, failed: 0, universe_state: 'idle', universe_result: { count: 1 } } as unknown,
  schemes: [] as unknown[],
  run: { codes: [], added: [], removed: [], ok: true } as unknown,
  calls: [] as string[],
}))

vi.mock('../charts/Chart', () => ({ Chart: () => <div data-testid="chart" /> }))
vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: vi.fn(async (path: string, init?: RequestInit) => {
    st.calls.push(`${init?.method ?? 'GET'} ${path} ${init?.body ?? ''}`.trim())
    if (path === '/api/funds/screen') return st.screens.length > 1 ? st.screens.shift() : st.screens[0]
    if (path === '/api/funds/refresh/status') return st.queue.length > 1 ? st.queue.shift() : (st.queue[0] ?? st.status)
    if (path === '/api/funds/schemes' && !init?.method) return st.schemes
    if (path === '/api/funds/schemes') {
      const s = { id: 9, name: '高夏普', criteria: { sharpe_min: 1 }, last_run_at: null, last_codes: null }
      st.schemes = [s]
      return s
    }
    if (path.endsWith('/run')) return st.run
    if (path.startsWith('/api/instruments/search'))
      return st.search ?? { items: [{ kind: 'fund', code: '000001', name: '基金一', exchange: null }], source_status: 'ok', message: null }
    if (path === '/api/watchlist') return { ok: true }
    if (path === '/api/funds/compare')
      return {
        funds: [
          { code: '000001', name: '基金一' },
          { code: '000002', name: '基金二' },
        ],
        curves: { '000001': [{ date: '2026-11-09', value: 1 }], '000002': [{ date: '2026-11-09', value: 1 }] },
        metrics: [],
        overlap: { codes: ['000001', '000002'], matrix: [[100, 35.5], [35.5, null]] },
      }
    return {}
  }),
}))

const row = (i: number, over: Record<string, unknown> = {}) => ({
  code: String(i).padStart(6, '0'), name: `基金${i}`, fund_type: '混合型', scale_yi: 10, inception: null, managers: null,
  tenure_years: 3, ret_1w: 0, ret_1m: 0, ret_3m: 0, ret_6m: 0, ret_1y: 12.5, ret_3y: 20, max_dd: 8, sharpe: 1.2,
  ann_ret_3y: 6, detail_at: '2026-11-10T10:00:00', ...over,
})
const res = (rows: unknown[], extra: Record<string, unknown> = {}) => ({
  rows, needs_detail: false, pending: [], status: st.status, ...extra,
})

function setup() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <ScreenTab pollMs={20} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  st.calls = []
  st.queue = []
  st.search = null
  st.schemes = []
  st.screens = [res([row(1), row(2)])]
  st.status = { state: 'idle', done: 0, total: 0, failed: 0, universe_state: 'idle', universe_result: { count: 1 } }
})

it('按条件筛选显示结果', async () => {
  setup()
  fireEvent.change(screen.getByLabelText('夏普 ≥'), { target: { value: '1' } })
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  expect(await screen.findByText('基金1')).toBeInTheDocument()
  expect(screen.getByText('基金2')).toBeInTheDocument()
  expect(st.calls.some((c) => c.startsWith('POST /api/funds/screen') && c.includes('"sharpe_min":1'))).toBe(true)
})

it('详算中显示进度', async () => {
  st.status = { state: 'running', done: 3, total: 10, failed: 0, universe_state: 'idle', universe_result: { count: 1 } }
  st.screens = [res([row(1, { sharpe: null })], { needs_detail: true, pending: ['000001'], status: st.status })]
  setup()
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  expect(await screen.findByText('计算中')).toBeInTheDocument()
  expect(await screen.findByText(/3 \/ 10/)).toBeInTheDocument()
})

const idle = { state: 'idle', done: 10, total: 10, failed: 0, universe_state: 'idle', universe_result: { count: 1 } }
const running = { state: 'running', done: 3, total: 10, failed: 0, universe_state: 'idle', universe_result: { count: 1 } }
const statusCalls = () => st.calls.filter((c) => c.includes('refresh/status')).length
const screenCalls = () => st.calls.filter((c) => c.startsWith('POST /api/funds/screen')).length

it('详算结束后自动重筛一次并停止轮询', async () => {
  st.queue = [running, idle]
  st.screens = [
    res([row(1, { sharpe: null })], { needs_detail: true, pending: ['000001'] }),
    res([row(1)], { needs_detail: true, pending: [] }),
  ]
  setup()
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  await waitFor(() => expect(screen.getByText('1.20')).toBeInTheDocument())
  const n = statusCalls()
  await new Promise((r) => setTimeout(r, 100)) // 反向断言：之后不应再有请求
  expect(statusCalls()).toBe(n)
  expect(screenCalls()).toBe(2)
})

it('连续两个详算周期各自轮询到自己的终态并各重筛一次', async () => {
  st.queue = [running, idle]
  st.screens = [
    res([row(1, { sharpe: null })], { needs_detail: true, pending: ['000001'] }),
    res([row(1)], { needs_detail: true, pending: [] }),
    res([row(1, { sharpe: null })], { needs_detail: true, pending: ['000001'] }),
    res([row(1, { sharpe: 2.5 })], { needs_detail: true, pending: [] }),
  ]
  setup()
  const btn = () => screen.getByRole('button', { name: /^筛\s?选$/ })
  await userEvent.click(btn())
  await waitFor(() => expect(screen.getByText('1.20')).toBeInTheDocument())
  const before = statusCalls()
  st.queue = [running, running, idle]
  await userEvent.click(btn())
  await waitFor(() => expect(screen.getByText('2.50')).toBeInTheDocument())
  expect(statusCalls() - before).toBeGreaterThanOrEqual(3) // 第二周期真的轮询了新状态
  expect(screenCalls()).toBe(4)
})

it('卸载后停止轮询', async () => {
  st.queue = [running]
  st.screens = [res([row(1, { sharpe: null })], { needs_detail: true, pending: ['000001'] })]
  const { unmount } = setup()
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  await waitFor(() => expect(statusCalls()).toBeGreaterThanOrEqual(2))
  unmount()
  const n = statusCalls()
  await new Promise((r) => setTimeout(r, 100))
  expect(statusCalls()).toBe(n)
})

it('空值排序永远在最后', async () => {
  st.screens = [res([row(1, { sharpe: null }), row(2, { sharpe: 1.5 }), row(3, { sharpe: 0.5 })])]
  setup()
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  await screen.findByText('基金1')
  const order = () => screen.getAllByRole('row').slice(1).map((r) => within(r).getAllByRole('cell')[2].textContent)
  const head = screen.getByRole('columnheader', { name: /夏普/ })
  await userEvent.click(head) // 升序
  expect(order()).toEqual(['基金3', '基金2', '基金1'])
  await userEvent.click(head) // 降序
  expect(order()).toEqual(['基金2', '基金3', '基金1'])
})

it('搜索源不可用时提示原因而不是未找到', async () => {
  st.search = { items: [], source_status: 'unavailable', message: '搜索源暂不可用' }
  st.screens = [res([row(1)])]
  setup()
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  await userEvent.click(await screen.findByRole('button', { name: '加入关注' }))
  expect(await screen.findByText('搜索源暂不可用')).toBeInTheDocument()
})

it('首次为空时提示拉取全市场数据', async () => {
  st.status = { state: 'idle', done: 0, total: 0, failed: 0, universe_state: 'idle', universe_result: null }
  st.screens = [res([])]
  setup()
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  expect(await screen.findByText('首次需要几分钟拉取全市场数据')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '开始拉取' }))
  await waitFor(() => expect(st.calls).toContain('POST /api/funds/refresh'))
})

it('保存方案后出现在列表', async () => {
  setup()
  await userEvent.type(screen.getByLabelText('方案名称'), '高夏普')
  await userEvent.click(screen.getByRole('button', { name: '保存为方案' }))
  const item = await screen.findByTestId('scheme-item')
  expect(within(item).getByText('高夏普')).toBeInTheDocument()
})

it('方案重跑显示新增和掉出', async () => {
  st.schemes = [{ id: 9, name: '高夏普', criteria: {}, last_run_at: '2026-11-09T10:00:00', last_codes: ['000009'] }]
  st.run = { codes: ['000001'], added: ['000001'], removed: ['000009'], ok: true }
  setup()
  await userEvent.click(await screen.findByRole('button', { name: /^运\s?行$/ }))
  expect(await screen.findByText(/新增 1 只：000001/)).toBeInTheDocument()
  expect(screen.getByText(/掉出 1 只：000009/)).toBeInTheDocument()
})

it('方案数据未就绪不显示为全部掉出', async () => {
  st.schemes = [{ id: 9, name: 'x', criteria: {}, last_run_at: null, last_codes: null }]
  st.run = { codes: [], added: [], removed: [], ok: false }
  setup()
  await userEvent.click(await screen.findByRole('button', { name: /^运\s?行$/ }))
  expect(await screen.findByText('数据未就绪，稍后再试')).toBeInTheDocument()
  expect(screen.queryByText(/掉出/)).toBeNull()
})

it('勾选超过6只时禁止对比', async () => {
  st.screens = [res([1, 2, 3, 4, 5, 6, 7].map((i) => row(i)))]
  setup()
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  await screen.findByText('基金7')
  const boxes = () => screen.getAllByRole('checkbox').slice(1)
  for (let i = 0; i < 6; i++) await userEvent.click(boxes()[i])
  expect(boxes()[6]).toBeDisabled()
  expect(screen.getByText('最多对比 6 只')).toBeInTheDocument()
})

it('对比视图显示重合度', async () => {
  st.screens = [res([row(1), row(2)])]
  setup()
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  await screen.findByText('基金1')
  const boxes = screen.getAllByRole('checkbox')
  await userEvent.click(boxes[1])
  await userEvent.click(boxes[2])
  await userEvent.click(screen.getByRole('button', { name: /对比所选/ }))
  const m = await screen.findByTestId('overlap-matrix')
  expect(within(m).getAllByText('35.5%')).toHaveLength(2)
  expect(within(m).getByText('持仓暂缺')).toBeInTheDocument()
})

it('一键加入关注', async () => {
  st.screens = [res([row(1, { code: '000001' })])]
  setup()
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  await userEvent.click(await screen.findByRole('button', { name: '加入关注' }))
  await waitFor(() =>
    expect(st.calls).toContain('POST /api/watchlist {"kind":"fund","code":"000001","name":"基金一"}'),
  )
})

it('显示全市场数据更新时间，超过一天提示刷新', async () => {
  st.screens = [res([row(1)], { data_updated_at: '2026-11-09T15:40:00', data_stale: true })]
  setup()
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  expect(await screen.findByText(/数据更新于 11-09 15:40/)).toBeInTheDocument()
  expect(screen.getByText(/数据已超过一天/)).toBeInTheDocument()
})

it('数据较新时不提示刷新', async () => {
  st.screens = [res([row(1)], { data_updated_at: '2026-11-10T15:40:00', data_stale: false })]
  setup()
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  expect(await screen.findByText(/数据更新于 11-10 15:40/)).toBeInTheDocument()
  expect(screen.queryByText(/数据已超过一天/)).toBeNull()
})

it('详算完成但有失败时显示失败只数', async () => {
  const doneWithFailures = { state: 'done', done: 10, total: 10, failed: 3, universe_state: 'idle', universe_result: { count: 1 } }
  st.queue = [running, doneWithFailures]
  st.screens = [
    res([row(1, { sharpe: null })], { needs_detail: true, pending: ['000001'] }),
    res([row(1)], { needs_detail: true, pending: [] }),
  ]
  setup()
  await userEvent.click(screen.getByRole('button', { name: /^筛\s?选$/ }))
  await waitFor(() => expect(screen.getByText('1.20')).toBeInTheDocument())
  expect(screen.getByTestId('detail-failed')).toHaveTextContent('3 只失败')
})

it('轮询中手动重筛：继续轮询到新的终态', async () => {
  st.queue = [running]
  st.screens = [
    res([row(1, { sharpe: null })], { needs_detail: true, pending: ['000001'] }),
    res([row(1, { sharpe: null })], { needs_detail: true, pending: ['000001'] }),
    res([row(1, { sharpe: 2.5 })], { needs_detail: true, pending: [] }),
  ]
  setup()
  const btn = () => screen.getByRole('button', { name: /^筛\s?选$/ })
  await userEvent.click(btn())
  await waitFor(() => expect(statusCalls()).toBeGreaterThanOrEqual(2)) // 第一轮还在轮询
  await userEvent.click(btn()) // 手动重筛，仍有待算
  const before = statusCalls()
  st.queue = [running, idle]
  await waitFor(() => expect(screen.getByText('2.50')).toBeInTheDocument())
  expect(statusCalls() - before).toBeGreaterThanOrEqual(2)
  expect(screenCalls()).toBe(3)
  const n = statusCalls()
  await new Promise((r) => setTimeout(r, 100))
  expect(statusCalls()).toBe(n)
})
