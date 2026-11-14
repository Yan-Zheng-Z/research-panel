import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider } from 'antd'
import { beforeEach, expect, test, vi } from 'vitest'
import { SettingsPage } from './SettingsPage'

const mocks = vi.hoisted(() => ({
  settings: {} as Record<string, unknown>,
  usage: {
    today: { tokens: 0, calls: 0, cached_calls: 0 },
    month: { tokens: 0, calls: 0, cached_calls: 0 },
    cap: 3000000,
  },
  patchError: null as null | { message: string; field: string },
  calls: [] as string[],
  rebuild: { state: 'idle', done: 0, total: 0, error: null, model: null } as Record<string, unknown>,
}))

vi.mock('../api/client', () => {
  class ApiError extends Error {
    status: number
    field?: string
    constructor(status: number, message: string, field?: string) {
      super(message)
      this.status = status
      this.field = field
    }
  }
  return {
    ApiError,
    api: vi.fn(async (path: string, init?: { method?: string; body?: string }) => {
      mocks.calls.push(`${init?.method ?? 'GET'} ${path} ${init?.body ?? ''}`.trim())
      if (path === '/api/settings' && init?.method === 'PATCH') {
        if (mocks.patchError) throw new ApiError(422, mocks.patchError.message, mocks.patchError.field)
        return { ...mocks.settings, ...JSON.parse(init.body!) }
      }
      if (path === '/api/library/rebuild/status') return mocks.rebuild
      if (path === '/api/library/check')
        return { items: 4, chunks: 40, vectors: 38, fts: 40, missing_vectors: [1, 2], orphan_vectors: 0, orphan_fts: 1, missing_files: [], empty_items: [] }
      if (path === '/api/library/repair')
        return { orphans_removed: 1, vectors_added: 0, vectors_skipped: 2, vectors_error: '向量模型文件缺失，请重新安装', failed_items: [], requeued: [7] }
      if (path === '/api/library/reprocess-pdfs') return { queued: 3 }
      if (path === '/api/settings') return mocks.settings
      if (path === '/api/llm/usage') return mocks.usage
      if (path === '/api/system/info') return { data_root: 'C:\\data', workspace_dir: 'C:\\data\\personal', workspace_id: 'personal' }
      if (path === '/api/system/restore') return { workspace: { id: 'w2', name: '恢复的工作空间', created_at: '' }, notice: '请重新填写 API Key' }
      if (path === '/api/system/selfcheck') return [{ name: 'akshare.stocks', ok: true, rows: 5000, error: null, elapsed_ms: 120 }]
      return {}
    }),
  }
})

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <QueryClientProvider client={qc}>
        <SettingsPage />
      </QueryClientProvider>
    </ConfigProvider>,
  )
}

beforeEach(() => {
  mocks.settings = { has_api_key: false, 'network.llm_enabled': true, 'refresh.intraday_seconds': 30 }
  mocks.usage = {
    today: { tokens: 0, calls: 0, cached_calls: 0 },
    month: { tokens: 0, calls: 0, cached_calls: 0 },
    cap: 3000000,
  }
  mocks.patchError = null
  mocks.calls = []
  mocks.rebuild = { state: 'idle', done: 0, total: 0, error: null, model: null }
})

test('refresh below 15 shows backend validation message', async () => {
  mocks.patchError = { field: 'refresh.intraday_seconds', message: '盘中刷新间隔不能小于 15 秒' }
  renderPage()
  const input = await screen.findByLabelText('盘中刷新间隔')
  await userEvent.clear(input)
  await userEvent.type(input, '10')
  await userEvent.click(screen.getByRole('button', { name: '保存设置' }))
  expect(await screen.findByText('盘中刷新间隔不能小于 15 秒')).toBeVisible()
})

test('patch sends only changed keys', async () => {
  renderPage()
  const input = await screen.findByLabelText('盘中刷新间隔')
  await userEvent.clear(input)
  await userEvent.type(input, '60')
  await userEvent.click(screen.getByRole('button', { name: '保存设置' }))
  await waitFor(() => expect(mocks.calls).toContain('PATCH /api/settings {"refresh.intraday_seconds":60}'))
})

test('api key never rendered back', async () => {
  mocks.settings = { has_api_key: true, 'network.llm_enabled': true }
  renderPage()
  expect(await screen.findByText(/已保存/)).toBeVisible()
  expect(screen.queryByDisplayValue(/sk-/)).toBeNull()
  expect(screen.getByRole('button', { name: /更\s?换/ })).toBeVisible()
})

test('llm toggle off disables test button', async () => {
  mocks.settings = { has_api_key: true, 'network.llm_enabled': false }
  renderPage()
  expect(await screen.findByRole('button', { name: '测试连接' })).toBeDisabled()
})

test('model options only offer deepseek-flash', async () => {
  renderPage()
  const input = await screen.findByLabelText('默认模型')
  expect(input).toHaveValue('deepseek-flash')
  await userEvent.click(input)
  expect((await screen.findAllByTitle('deepseek-flash')).length).toBeGreaterThan(0)
  expect(screen.queryByTitle('deepseek-reasoner')).toBeNull()
})

test('shows daily token cap and today/month usage', async () => {
  mocks.usage = {
    today: { tokens: 1234, calls: 2, cached_calls: 1 },
    month: { tokens: 5678, calls: 9, cached_calls: 3 },
    cap: 3000000,
  }
  renderPage()
  expect(await screen.findByText(/今日用量：1,234 \/ 3,000,000 token/)).toBeVisible()
  expect(screen.getByText(/本月用量：5,678 \/ 3,000,000 token/)).toBeVisible()
  expect(screen.getByLabelText('每日 token 上限')).toHaveValue('3000000')
})

test('daily token cap edit is saved', async () => {
  renderPage()
  const cap = await screen.findByLabelText('每日 token 上限')
  await userEvent.clear(cap)
  await userEvent.type(cap, '500000')
  await userEvent.click(screen.getByRole('button', { name: '保存设置' }))
  await waitFor(() => expect(mocks.calls).toContain('PATCH /api/settings {"llm.daily_token_cap":500000}'))
})

test('shows data dir, restore notice and selfcheck table', async () => {
  renderPage()
  expect(await screen.findByText('C:\\data')).toBeVisible()
  await userEvent.type(screen.getByPlaceholderText('备份文件路径'), 'C:\\b.zip')
  await userEvent.click(screen.getByRole('button', { name: '恢复为新工作空间' }))
  expect(await screen.findByText(/请重新填写 API Key/)).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: '接口自检' }))
  expect(await screen.findByText('akshare.stocks')).toBeVisible()
})

test('晨报与 AI 工作区的思考强度分别可调，默认关闭', async () => {
  renderPage()
  const briefing = await screen.findByRole('combobox', { name: '晨报思考强度' })
  expect(screen.getByRole('combobox', { name: 'AI 工作区思考强度' })).toBeInTheDocument()
  expect(screen.getAllByTitle('关闭（推荐）')).toHaveLength(2)
  await userEvent.click(briefing)
  await userEvent.click(await screen.findByTitle('高'))
  await userEvent.click(screen.getByRole('button', { name: '保存设置' }))
  await waitFor(() => expect(mocks.calls).toContain('PATCH /api/settings {"llm.reasoning_effort.briefing":"high"}'))
})

test('设置页保存午报时间', async () => {
  renderPage()
  expect(await screen.findByText('刷新与日报')).toBeVisible()
  const input = await screen.findByLabelText('午报时间')
  expect(input).toHaveValue('12:10')
  expect(screen.getByLabelText('复盘时间')).toHaveValue('15:30')
  await userEvent.clear(input)
  await userEvent.type(input, '12:30')
  await userEvent.click(screen.getByRole('button', { name: '保存设置' }))
  await waitFor(() => expect(mocks.calls).toContain('PATCH /api/settings {"report.midday.time":"12:30"}'))
})

test('午报和复盘开关默认开启，关闭后保存', async () => {
  renderPage()
  const midday = await screen.findByRole('switch', { name: '午报' })
  expect(midday).toBeChecked()
  expect(screen.getByRole('switch', { name: '复盘' })).toBeChecked()
  await userEvent.click(midday)
  await userEvent.click(screen.getByRole('button', { name: '保存设置' }))
  await waitFor(() => expect(mocks.calls).toContain('PATCH /api/settings {"report.midday.enabled":false}'))
})

test('设置页保存提醒阈值', async () => {
  renderPage()
  const input = await screen.findByLabelText('单日涨跌阈值')
  expect(input).toHaveValue('5')
  expect(screen.getByLabelText('回撤阈值')).toHaveValue('15')
  expect(screen.getByRole('switch', { name: '重大公告提醒' })).toBeChecked()
  expect(screen.getByLabelText('周报时间')).toHaveValue('16:00')
  await userEvent.clear(input)
  await userEvent.type(input, '7')
  await userEvent.click(screen.getByRole('switch', { name: '基金经理变更提醒' }))
  await userEvent.click(screen.getByRole('button', { name: '保存设置' }))
  await waitFor(() =>
    expect(mocks.calls).toContain('PATCH /api/settings {"alerts.daily_move_pct":7,"alert.manager_change.enabled":false}'),
  )
})

test('设置页检查资料库并修复', async () => {
  renderPage()
  await userEvent.click(await screen.findByRole('button', { name: '检查资料库' }))
  expect(await screen.findByText(/条目 4/)).toBeInTheDocument()
  expect(screen.getByText(/缺少向量 2/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '一键修复' }))
  expect(await screen.findByText(/向量模型文件缺失，请重新安装/)).toBeInTheDocument()
  expect(screen.getByText(/重新排队 1/)).toBeInTheDocument()
  expect(mocks.calls).toContain('POST /api/library/repair')
})

test('入库时抽取关键数字开关随保存提交', async () => {
  renderPage()
  await userEvent.click(await screen.findByRole('switch', { name: '入库时抽取关键数字' }))
  await userEvent.click(screen.getByRole('button', { name: '保存设置' }))
  await waitFor(() => expect(mocks.calls).toContain('PATCH /api/settings {"library.extract.enabled":false}'))
})

test('重新处理全部 PDF：确认后调用接口并显示已加入份数', async () => {
  renderPage()
  expect(await screen.findByText(/按新的分页规则重新切分已入库的 PDF/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '重新处理全部 PDF' }))
  expect(mocks.calls).not.toContain('POST /api/library/reprocess-pdfs')
  await userEvent.click(await screen.findByRole('button', { name: '开始处理' }))
  await waitFor(() => expect(mocks.calls).toContain('POST /api/library/reprocess-pdfs'))
  expect(await screen.findByText('已加入 3 份')).toBeInTheDocument()
})

test('已有重建在进行时禁用按钮并显示进度', async () => {
  mocks.rebuild = { state: 'running', done: 3, total: 10, error: null, model: 'm' }
  renderPage()
  expect(await screen.findByText('重建中：3 / 10')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /重建向量索引/ })).toBeDisabled()
})
