import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { act } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import { BriefingPage } from './BriefingPage'
import type { BriefingRecord, NumberCheck, ReportRecord } from '../api/types'

const DAY = '2026-10-30'
const DAY2 = '2026-10-29'

const state = vi.hoisted(() => ({
  record: null as BriefingRecord | null,
  generated: true,
  statusCalls: 0,
  workspace: 'w1',
  statusMode: 'normal' as 'normal' | 'stale' | 'running',
  tradingDay: true,
  extraDay: false,
  failStrip: false,
  recordFetchError: null as string | null,
  recordCalls: 0,
  background: false,
  archived: [] as { id: number; kind: string; ref: string; title: string; archived_at: string }[],
  calls: [] as string[],
  now: '2026-10-30T09:00:00+08:00',
  settings: {} as Record<string, unknown>,
  reports: { midday: null, close: null } as { midday: ReportRecord | null; close: ReportRecord | null },
  morningListed: true,
  hold: null as Promise<void> | null,
}))

vi.mock('../api/client', () => ({
  ApiError: class extends Error {
    status: number
    constructor(status: number, message: string) {
      super(message)
      this.status = status
    }
  },
  api: vi.fn(async (path: string, init?: { method?: string }) => {
    if (path === '/api/workspaces') {
      return {
        workspaces: [
          { id: 'w1', name: '个人', created_at: '2026-01-01' },
          { id: 'w2', name: '研究', created_at: '2026-01-01' },
        ],
        current: state.workspace,
      }
    }
    // ---- 删除与归档 ----
    if (path === `/api/briefings/${DAY}` && init?.method === 'DELETE') {
      state.calls.push(`DELETE ${path}`)
      state.generated = false
      return { ok: true }
    }
    if (path === `/api/briefings/${DAY}/archive` && init?.method === 'POST') {
      state.calls.push(`POST ${path}`)
      state.generated = false
      state.archived = [{ id: 1, kind: 'briefing', ref: DAY, title: `晨报 ${DAY}`, archived_at: '2026-10-30T09:00:00' }]
      return state.archived[0]
    }
    if (path === '/api/settings') return state.settings
    if (path === '/api/library/archive') return state.archived
    if (path === '/api/library/archive/2/restore' && init?.method === 'POST') {
      state.calls.push(`POST ${path}`)
      state.archived = []
      return state.reports.midday
    }
    if (path === '/api/library/archive/1/restore' && init?.method === 'POST') {
      state.calls.push(`POST ${path}`)
      state.archived = []
      state.generated = true
      return state.record
    }
    if (path === '/api/library/archive/1' && init?.method === 'DELETE') {
      state.calls.push(`DELETE ${path}`)
      state.archived = []
      return { ok: true }
    }
    if (path === '/api/library/archive/2') {
      const rec = state.reports.midday ?? (null as unknown as ReportRecord)
      return { ...state.archived[1], payload: rec }
    }
    if (path === '/api/library/archive/1') {
      return { ...state.archived[0], payload: { ...state.record!, content: { ...state.record!.content, highlights: { items: [{ text: '归档后的要点', checks: [], consistent: null, consistency_reason: null }], error: null, consistency_done: true } } } }
    }
    if (path === '/api/market/status') {
      return {
        trading_day: state.tradingDay,
        session: 'closed',
        now: state.now,
        next_open: null,
        calendar: 'cn',
      }
    }
    // ---- 午报 / 复盘 ----
    const reportList = /^\/api\/reports\?kind=(midday|close)$/.exec(path)
    if (reportList) {
      const kind = reportList[1] as 'midday' | 'close'
      state.calls.push(`GET ${path}`)
      const rec = state.reports[kind]
      return {
        days: rec
          ? [{ day: DAY, status: 'done', created_at: rec.created_at, verification: { total: 1, verified: 1, unverified: 0 } }]
          : [],
      }
    }
    const reportRoute = /^\/api\/reports\/(midday|close)\/([\d-]+)(\/\w+)?$/.exec(path)
    if (reportRoute) {
      const kind = reportRoute[1] as 'midday' | 'close'
      state.calls.push(`${init?.method ?? 'GET'} ${path}`)
      const suffix = reportRoute[3]
      if (suffix === '/generate') return { started: true }
      if (suffix === '/status') return { state: 'done', started_at: null, message: null }
      if (suffix === '/archive') return { id: 2, kind, ref: DAY, title: `x ${DAY}`, archived_at: '2026-10-30T09:00:00' }
      if (init?.method === 'DELETE') return { ok: true }
      const rec = state.reports[kind]
      if (!rec) throw Object.assign(new Error('当天没有报告'), { status: 404 })
      return rec
    }
    if (path === '/api/briefings') {
      if (!state.morningListed) return { days: [] }
      if (state.workspace !== 'w1' || !state.generated) return { days: [] }
      return {
        days: [
          {
            day: DAY,
            status: 'done',
            created_at: '2026-10-30 08:35:00',
            verification: { total: 3, verified: 2, unverified: 1 },
          },
          ...(state.extraDay
            ? [
                {
                  day: DAY2,
                  status: 'done',
                  created_at: '2026-10-29 08:35:00',
                  verification: { total: 3, verified: 2, unverified: 1 },
                },
              ]
            : []),
        ],
      }
    }
    if (path.endsWith('/generate') && init?.method === 'POST') {
      if (state.hold) await state.hold
      state.generated = true
      return { started: true }
    }
    if (path.endsWith('/status')) {
      state.statusCalls += 1
      if (state.statusMode === 'stale') {
        return { state: 'error', started_at: '2026-10-30 08:35:00', message: '上次生成被中断' }
      }
      if (state.statusMode === 'running') {
        return { state: 'running', started_at: '2026-10-30 08:35:00', message: null }
      }
      if (state.statusCalls === 1) {
        return { state: 'running', started_at: '2026-10-30 08:35:00', message: null }
      }
      state.generated = true
      return { state: 'done', started_at: '2026-10-30 08:35:00', message: null }
    }
    if (path.endsWith('/strip-unverified')) {
      if (state.failStrip) {
        throw Object.assign(new Error('工作空间已切换，晨报未保存'), { status: 409 })
      }
      state.record = stripRecord(state.record!)
      return state.record
    }
    if (path.endsWith('/restore')) {
      state.record = restoreRecord(state.record!)
      return state.record
    }
    if (path === '/api/templates/briefing') {
      return {
        id: 'briefing',
        kind: 'briefing',
        name: '晨报',
        params: { highlight_count: 4, tone: '', focus: '', extra: '', model: null },
        builtin: 1,
        updated_at: '2026-10-01 00:00:00',
      }
    }
    if (state.recordFetchError) {
      throw Object.assign(new Error(state.recordFetchError), { status: 500 })
    }
    if (path === `/api/briefings/${DAY}`) {
      state.recordCalls += 1
      if (state.background && state.recordCalls >= 2) state.generated = true
      if (state.workspace !== 'w1' || !state.generated || state.record === null) {
        throw Object.assign(new Error('当天没有晨报'), { status: 404 })
      }
      return state.record
    }
    if (path === `/api/briefings/${DAY2}` && state.extraDay) {
      return { ...state.record!, day: DAY2, created_at: '2026-10-29 08:35:00' }
    }
    throw new Error(`unexpected api path: ${path}`)
  }),
}))

function check(text: string, raw: string, status: 'verified' | 'unverified', reason: string | null): NumberCheck {
  const start = text.indexOf(raw)
  return {
    start,
    end: start + raw.length,
    raw,
    value: Number.parseFloat(raw),
    unit: '%',
    cited: [1],
    status,
    reason,
  }
}

function makeRecord(): BriefingRecord {
  const highlight1 = '美联储维持利率不变，纳指上涨 1.2% [1]，失业率 3.5%。'
  const highlight2 = '分析：科技股估值偏高，需要关注回调风险 [1]。'
  return {
    day: DAY,
    status: 'done',
    created_at: '2026-10-30 08:35:00',
    window_start: '2026-10-29T15:00:00',
    window_end: '2026-10-30T08:30:00',
    model: 'deepseek-flash',
    prompt_tokens: 1000,
    completion_tokens: 500,
    template: {
      id: 'briefing',
      kind: 'briefing',
      name: '晨报',
      params: { highlight_count: 4, tone: '', focus: '', extra: '', model: null },
      builtin: 1,
      updated_at: '2026-10-01 00:00:00',
    },
    sources: [
      {
        id: 1,
        kind: 'news',
        title: '美联储维持利率不变（来源）',
        time: '2026-10-30 07:10:00',
        text: '美联储维持利率不变，纳指上涨 1.2%。',
        url: 'https://example.com/news/1',
        fields: null,
        keywords: [],
      },
      {
        id: 2,
        kind: 'macro',
        title: '美国 10 月 CPI',
        time: '2026-10-30 20:30:00',
        text: '地区: 美国\n事件: 美国 10 月 CPI',
        url: null,
        fields: {
          时间: '2026-10-30 20:30:00',
          地区: '美国',
          事件: '美国 10 月 CPI',
          公布: null,
          预期: '3.2%',
          前值: '3.1%',
          重要性: 3,
        },
        keywords: [],
      },
      {
        id: 3,
        kind: 'market',
        title: '纳斯达克综合指数',
        time: '2026-10-30',
        text: '',
        url: null,
        fields: { 日期: '2026-10-30', 收盘: '21000.00', 涨跌: '150.00', 涨跌幅: '0.72%' },
        keywords: [],
      },
      {
        id: 4,
        kind: 'market',
        title: '10年期美债收益率',
        time: '2026-10-30',
        text: '',
        url: null,
        fields: { 日期: '2026-10-30', 收益率: '4.25%', 变化: '5bp' },
        keywords: [],
      },
      {
        id: 5,
        kind: 'flash',
        title: '央行开展逆回购',
        time: '2026-10-30 08:00:00',
        text: '央行开展 5000 亿元逆回购操作。',
        url: 'https://example.com/flash/5',
        fields: null,
        keywords: [],
      },
    ],
    content: {
      highlights: {
        items: [
          {
            text: highlight1,
            checks: [
              check(highlight1, '1.2%', 'verified', null),
              check(highlight1, '3.5%', 'unverified', '来源中未找到该数字'),
            ],
            consistent: true,
            consistency_reason: null,
          },
          {
            text: highlight2,
            checks: [],
            consistent: false,
            consistency_reason: '资料未提及估值水平',
          },
        ],
        error: null,
        consistency_done: true,
      },
      holdings: [
        {
          instrument: { id: 1, kind: 'stock', code: '600519', name: '贵州茅台', exchange: 'SH' },
          group: '持仓',
          news: [
            {
              source: 1,
              title: '美联储维持利率不变',
              time: '2026-10-30 07:10:00',
              url: 'https://example.com/news/1',
              importance: '重要',
              impact: '利好成长股 [1]',
              checks: [],
            },
          ],
          error: null,
        },
        {
          instrument: { id: 2, kind: 'stock', code: '300750', name: '宁德时代', exchange: 'SZ' },
          group: '关注',
          news: [],
          error: null,
        },
      ],
      macro: {
        items: [
          {
            source: 2,
            title: '美国 10 月 CPI',
            time: '2026-10-30 20:30:00',
            url: null,
            fields: {
              时间: '2026-10-30 20:30:00',
              地区: '美国',
              事件: '美国 10 月 CPI',
              公布: null,
              预期: '3.2%',
              前值: '3.1%',
              重要性: 3,
            },
          },
        ],
        error: null,
      },
      overnight: {
        items: [
          {
            source: 3,
            title: '纳斯达克综合指数',
            time: '2026-10-30',
            url: null,
            fields: { 日期: '2026-10-30', 收盘: '21000.00', 涨跌: '150.00', 涨跌幅: '0.72%' },
          },
          {
            source: 4,
            title: '10年期美债收益率',
            time: '2026-10-30',
            url: null,
            fields: { 日期: '2026-10-30', 收益率: '4.25%', 变化: '5bp' },
          },
        ],
        error: null,
      },
      market_news: {
        items: [
          {
            source: 5,
            title: '央行开展逆回购',
            time: '2026-10-30 08:00:00',
            url: 'https://example.com/flash/5',
            fields: null,
          },
        ],
        error: null,
      },
      verification: { total: 3, verified: 2, unverified: 1 },
      omitted: { classify: 1, highlights: 2, review: 0 },
      usage: { prompt_tokens: 1000, completion_tokens: 500, calls: 2, cached_calls: 1 },
    },
    error: null,
  }
}

function stripRecord(record: BriefingRecord): BriefingRecord {
  const content = record.content
  return {
    ...record,
    content: {
      ...content,
      stripped: true,
      highlights: {
        ...content.highlights,
        items: content.highlights.items.map((item) => ({
          ...item,
          stripped_text: item.text.replace('3.5%', '〔未核实数字已删除〕'),
        })),
      },
    },
  }
}

function restoreRecord(record: BriefingRecord): BriefingRecord {
  const content = record.content
  return {
    ...record,
    content: {
      ...content,
      stripped: false,
      highlights: {
        ...content.highlights,
        items: content.highlights.items.map(({ stripped_text: _stripped, ...item }) => item),
      },
    },
  }
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={qc}>
      <BriefingPage pollIntervalMs={10} recordPollIntervalMs={10} />
    </QueryClientProvider>,
  )
  return { ...view, qc }
}

async function confirmRegenerate() {
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: '重新生成' }))
  const pop = await screen.findByRole('tooltip')
  await user.click(within(pop).getByRole('button', { name: '重新生成' }))
  return user
}

beforeEach(() => {
  state.record = makeRecord()
  state.generated = true
  state.statusCalls = 0
  state.workspace = 'w1'
  state.statusMode = 'normal'
  state.tradingDay = true
  state.extraDay = false
  state.failStrip = false
  state.recordFetchError = null
  state.recordCalls = 0
  state.background = false
  state.archived = []
  state.calls = []
  state.now = '2026-10-30T09:00:00+08:00'
  state.settings = {}
  state.reports = { midday: null, close: null }
  state.morningListed = true
  state.hold = null
})

it('显示五个板块且顺序正确（改版：关键数字气泡在最上方）', async () => {
  renderPage()
  await screen.findByText('今日要点')
  const sections = Array.from(document.querySelectorAll('[data-section]')).map((el) => el.getAttribute('data-section'))
  expect(sections).toEqual(['kpi', 'highlights', 'holdings', 'macro', 'market_news'])
  expect(screen.getByRole('heading', { name: '我的持仓' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: '今日 / 今晚宏观数据' })).toBeInTheDocument()
  expect(screen.getByText('已核实 2')).toBeInTheDocument()
})

it('引用编号跳到页面里对应的条目并高亮', async () => {
  const user = userEvent.setup()
  renderPage()
  await screen.findAllByText(/美联储维持利率不变/)
  await user.click(screen.getAllByRole('button', { name: '引用 1' })[0])
  expect(document.getElementById('brief-src-1')).toHaveAttribute('data-flash', 'on')
})

it('引用编号在页面上没有对应条目时弹出来源卡', async () => {
  const user = userEvent.setup()
  const record = makeRecord()
  record.content.holdings[0].news[0].impact = '见资料 [9]'
  record.sources.push({ id: 9, kind: 'news', title: '页面外资料', time: null, text: '正文九', url: 'https://example.com/9', fields: null, keywords: [] })
  state.record = record
  renderPage()
  await user.click(await screen.findByRole('button', { name: '引用 9' }))
  expect(await screen.findByText('页面外资料')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '打开原文' })).toBeInTheDocument()
})

it('未核实数字标红并显示原因', async () => {
  renderPage()
  const mark = await screen.findByText('3.5%')
  expect(mark).toHaveAttribute('title', '来源中未找到该数字')
  expect(mark).toHaveStyle({ color: '#cf1322' })
})

it('复核未通过的要点收进默认折叠的区域', async () => {
  const user = userEvent.setup()
  renderPage()
  const fold = await screen.findByText(/复核未通过的要点（1）/)
  expect(screen.queryByText(/资料未提及估值水平/)).toBeNull()
  await user.click(fold)
  expect(await screen.findByText(/资料未提及估值水平/)).toBeInTheDocument()
  expect(screen.getByTestId('highlight-inconsistent')).toBeInTheDocument()
})

it('大模型关闭时 AI 板块显示原因，数据板块照常', async () => {
  const record = makeRecord()
  record.content.highlights = { items: [], error: '外部大模型已在设置中关闭', consistency_done: false }
  record.content.holdings = record.content.holdings.map((block) => ({
    ...block,
    news: [],
    error: '外部大模型已在设置中关闭',
  }))
  state.record = record
  renderPage()
  expect((await screen.findAllByText('外部大模型已在设置中关闭')).length).toBeGreaterThanOrEqual(2)
  expect(screen.getAllByText(/美国 10 月 CPI/).length).toBeGreaterThanOrEqual(1)
  expect(screen.getByText('央行开展逆回购')).toBeInTheDocument()
  expect(screen.getByText(/纳斯达克综合指数/)).toBeInTheDocument()
})

it('晨报只保留已核实数字：没有删除 / 恢复未核实数字的按钮，状态栏显示删掉了几个', async () => {
  const record = makeRecord()
  record.content.verification = { total: 2, verified: 2, unverified: 0, removed: 1 }
  state.record = record
  renderPage()
  expect(await screen.findByText('共 2 个数字，全部已核实，已删除 1 个未核实数字')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '删除所有未核实数字' })).toBeNull()
  expect(screen.queryByRole('button', { name: '恢复原文' })).toBeNull()
})

it('生成中轮询状态，完成后刷新', async () => {
  state.generated = false
  state.statusCalls = 0
  const user = userEvent.setup()
  renderPage()
  await user.click(await screen.findByRole('button', { name: '立即生成' }))
  expect(await screen.findByText('正在生成…')).toBeInTheDocument()
  expect(await screen.findByText('今日要点')).toBeInTheDocument()
  await waitFor(() => expect(state.statusCalls).toBeGreaterThanOrEqual(2))
  const calls = state.statusCalls
  await new Promise((resolve) => setTimeout(resolve, 40))
  expect(state.statusCalls).toBe(calls)
})

it('无消息的标的合并成一行，不单独占卡片', async () => {
  renderPage()
  expect(await screen.findByTestId('quiet-instruments')).toHaveTextContent('以下标的无隔夜消息：宁德时代')
  expect(screen.getAllByTestId('holding-card')).toHaveLength(1)
})

it('关键数字气泡显示隔夜涨跌、宏观项数和重要消息数', async () => {
  renderPage()
  await screen.findByText('今日要点')
  const bubbles = screen.getAllByTestId('kpi-bubble').map((el) => el.textContent)
  expect(bubbles).toEqual(['纳斯达克综合指数 +0.72%', '10年期美债收益率 4.25%', '重要宏观数据 1 项', '持仓重要消息 1 条'])
})

it('持仓卡片显示交易规则、涨跌、一句话结论和倾向，新闻可在页面内展开原文', async () => {
  const user = userEvent.setup()
  const record = makeRecord()
  Object.assign(record.content.holdings[0], {
    quote: { pct: 1.5, kind: 'quote', as_of: '2026-10-29 15:00:00' },
    settle: { label: 'T+1', t0: false, hint: 'A 股' },
    summary: { text: '整体偏积极 [1]', stance: '利好', checks: [] },
  })
  record.content.holdings[0].news[0].kind = 'announcement'
  state.record = record
  renderPage()
  const card = await screen.findByTestId('holding-card')
  expect(card).toHaveTextContent('T+1')
  expect(card).toHaveTextContent('+1.50%')
  expect(card).toHaveTextContent('偏利好')
  expect(card).toHaveTextContent('一句话：整体偏积极')
  expect(card).toHaveTextContent('公告')
  await user.click(screen.getAllByRole('button', { name: '原文' })[0])
  expect(await screen.findByTestId('original-text')).toHaveTextContent('在浏览器打开原文')
})

it('市场要闻按主题分组，合并的事件显示来源数并标新', async () => {
  const record = makeRecord()
  record.content.market_news.items = [
    { source: 5, title: '央行开展逆回购', time: '2026-10-30 08:00:00', url: null, fields: null, group: '宏观政策', outlets: ['财联社'], fresh: false },
    { source: 1, title: '茅台获增持', time: '2026-10-30 08:10:00', url: null, fields: null, group: '与持仓相关', outlets: ['财联社', '东方财富'], fresh: true },
  ]
  state.record = record
  renderPage()
  await screen.findByText('茅台获增持')
  const section = document.querySelector('[data-section="market_news"]')!.parentElement!
  const text = section.textContent ?? ''
  expect(text.indexOf('与持仓相关')).toBeLessThan(text.indexOf('宏观政策'))
  expect(text).toContain('2 个来源')
  expect(text).toContain('新茅台获增持')
})

it('生成状态已终止时停止轮询并提示上次生成被中断', async () => {
  state.statusMode = 'stale'
  state.record = { ...makeRecord(), status: 'running', content: makeRecord().content }
  renderPage()
  expect(await screen.findByText('上次生成被中断')).toBeInTheDocument()
  expect(screen.queryByText('正在生成…')).toBeNull()
  expect(await screen.findByRole('button', { name: '立即生成' })).toBeEnabled()
  const calls = state.statusCalls
  await new Promise((resolve) => setTimeout(resolve, 40))
  expect(state.statusCalls).toBe(calls)
})

it('切换历史日期后不沿用今天的生成状态', async () => {
  state.extraDay = true
  state.statusMode = 'running'
  renderPage()
  await screen.findByText('今日要点')
  const user = await confirmRegenerate()
  expect(await screen.findByText('正在生成…')).toBeInTheDocument()

  await user.click(screen.getByText(DAY2))
  await waitFor(() => expect(screen.queryByText('正在生成…')).toBeNull())
  const calls = state.statusCalls
  await new Promise((resolve) => setTimeout(resolve, 40))
  expect(state.statusCalls).toBe(calls)
})

it('历史日期不能重新生成', async () => {
  state.extraDay = true
  const user = userEvent.setup()
  renderPage()
  await screen.findByText('今日要点')
  await user.click(screen.getByText(DAY2))
  await waitFor(() => expect(screen.getByRole('button', { name: '重新生成' })).toBeDisabled())
})

it('记录级错误和状态条数字都显示', async () => {
  const record = makeRecord()
  record.error = '取数全部失败：网络错误'
  state.record = record
  renderPage()
  expect(await screen.findByText('取数全部失败：网络错误')).toBeInTheDocument()
  expect(screen.getByText(/本份晨报 1500 tokens（缓存命中 1 次）/)).toBeInTheDocument()
  expect(screen.getByText('另有 3 条资料因篇幅未送给模型')).toBeInTheDocument()
  expect(screen.getByText('共 3 个数字，全部已核实')).toBeInTheDocument()
  expect(screen.getByText('已做自一致性检查')).toBeInTheDocument()
  expect(screen.getByText(/新闻范围：10-29 15:00 – 10-30 08:30/)).toBeInTheDocument()
})

it('非交易日注明不是交易日，仍可立即生成', async () => {
  state.tradingDay = false
  state.generated = false
  renderPage()
  expect(await screen.findByText(/今天不是交易日，晨报尚未生成/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '立即生成' })).toBeInTheDocument()
})

it('切换工作空间后丢弃生成状态并停止轮询', async () => {
  state.statusMode = 'running'
  const { qc } = renderPage()
  await screen.findByText('今日要点')
  await confirmRegenerate()
  expect(await screen.findByText('正在生成…')).toBeInTheDocument()

  state.workspace = 'w2'
  await act(async () => {
    await qc.resetQueries({ predicate: (query) => query.queryKey[0] !== 'workspaces' })
    await qc.invalidateQueries({ queryKey: ['workspaces'] })
  })
  expect(await screen.findByText('今天的晨报尚未生成')).toBeInTheDocument()
  expect(screen.queryByText('正在生成…')).toBeNull()
  const calls = state.statusCalls
  await new Promise((resolve) => setTimeout(resolve, 40))
  expect(state.statusCalls).toBe(calls)
})

it('记录读取失败时显示错误而不是尚未生成', async () => {
  state.recordFetchError = '晨报读取失败'
  renderPage()
  expect(await screen.findByText('晨报读取失败')).toBeInTheDocument()
  expect(screen.queryByText('今天的晨报尚未生成')).toBeNull()
})

it('空状态也能打开模板设置', async () => {
  state.generated = false
  const user = userEvent.setup()
  renderPage()
  expect(await screen.findByText('今天的晨报尚未生成')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '模板设置' }))
  expect(await screen.findByText('晨报模板设置')).toBeInTheDocument()
  expect(await screen.findByText('要点条数')).toBeInTheDocument()
})

it('后台任务完成后自动发现晨报', async () => {
  state.generated = false
  state.background = true
  renderPage()
  expect(await screen.findByText('今日要点', {}, { timeout: 3000 })).toBeInTheDocument()
  expect(state.recordCalls).toBeGreaterThanOrEqual(2)
})

it('持仓新闻重要性为空时显示未分类', async () => {
  const record = makeRecord()
  record.content.holdings[0].news[0].importance = null
  state.record = record
  renderPage()
  expect(await screen.findByText('未分类')).toBeInTheDocument()
  expect(screen.queryByText('一般')).toBeNull()
})

it('宏观数据默认只显示两星及以上，其余可展开；地区不重复', async () => {
  const user = userEvent.setup()
  const record = makeRecord()
  record.content.macro.items.push({
    source: 8,
    title: '美国国债竞拍',
    time: '2026-10-30 00:30:00',
    url: null,
    fields: { 时间: '2026-10-30 00:30:00', 地区: '美国', 事件: '美国3月期国债竞拍', 公布: '4.05', 预期: null, 前值: '4.0', 重要性: 1 },
  })
  state.record = record
  renderPage()
  await screen.findByText('今日要点')
  expect(screen.getAllByTestId('macro-row')).toHaveLength(1)
  expect(screen.getByTestId('macro-row')).toHaveTextContent('美国 10 月 CPI')
  expect(screen.getByTestId('macro-row')).not.toHaveTextContent('美国 · 美国')
  await user.click(screen.getByRole('button', { name: '另有 1 项低重要性数据（展开）' }))
  expect(screen.getAllByTestId('macro-row')).toHaveLength(2)
})


it('归档：确认后移出晨报列表，归档区可查看、恢复', async () => {
  const user = userEvent.setup()
  renderPage()
  await screen.findByText('今日要点')
  // antd 会在两个汉字的按钮文字中间加空格（“归 档”）
  await user.click(screen.getByRole('button', { name: /^归\s*档$/ }))
  expect(await screen.findByText(/归档区不会被 AI 自动检索/)).toBeInTheDocument()
  await user.click(screen.getAllByRole('button', { name: /^归\s*档$/ }).at(-1)!)
  await waitFor(() => expect(state.calls).toContain(`POST /api/briefings/${DAY}/archive`))
  expect(await screen.findByText('这天的晨报已归档，可在“归档区”查看或恢复')).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: '归档区' }))
  const row = await screen.findByTestId('archive-row')
  expect(row).toHaveTextContent(`晨报 ${DAY}`)
  await user.click(within(row).getByRole('button', { name: /^查\s*看$/ }))
  expect(await screen.findByText('归档后的要点')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '重新生成' })).toBeNull()  // 只读
  await user.click(screen.getByRole('button', { name: '返回归档区' }))
  await user.click(within(await screen.findByTestId('archive-row')).getByRole('button', { name: /^恢\s*复$/ }))
  await waitFor(() => expect(state.calls).toContain('POST /api/library/archive/1/restore'))
  expect(await screen.findByText('今日要点')).toBeInTheDocument()  // 回到晨报
})

it('删除：二次确认后彻底删除', async () => {
  const user = userEvent.setup()
  renderPage()
  await screen.findByText('今日要点')
  await user.click(screen.getByRole('button', { name: /^删\s*除$/ }))
  expect(await screen.findByText('连同历史版本一起删除，不能恢复。')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '彻底删除' }))
  await waitFor(() => expect(state.calls).toContain(`DELETE /api/briefings/${DAY}`))
})

it('归档区里可以彻底删除', async () => {
  const user = userEvent.setup()
  state.archived = [{ id: 1, kind: 'briefing', ref: DAY, title: `晨报 ${DAY}`, archived_at: '2026-10-30T09:00:00' }]
  renderPage()
  await screen.findByText('今日要点') // 等工作空间就绪（页面按工作空间重新挂载）
  await user.click(screen.getByRole('button', { name: '归档区' }))
  await user.click(within(await screen.findByTestId('archive-row')).getByRole('button', { name: '彻底删除' }))
  await user.click((await screen.findAllByRole('button', { name: '彻底删除' })).at(-1)!)
  await waitFor(() => expect(state.calls).toContain('DELETE /api/library/archive/1'))
  expect(await screen.findByText('归档区还没有报告')).toBeInTheDocument()
})

it('新版晨报的块顺序', async () => {
  const record = makeRecord()
  record.content.signal = { label: '隔夜偏强', basis: '纳指涨 0.72%' }
  record.content.headline = { text: '外盘走强，关注科技 [1]', checks: [] }
  record.content.review = {
    items: [{ text: '昨日预判指数收涨', verdict: '应验', reason: { text: '收盘上涨 [1]', checks: [] }, from: 'close' }],
    error: null,
  }
  record.content.focus = {
    items: [
      {
        source: 1,
        kind: 'news',
        title: '美联储维持利率不变',
        time: '2026-10-30 07:10:00',
        url: null,
        direction: '利好',
        sectors: ['半导体'],
        analysis: { text: '利好成长股 [1]', checks: [] },
      },
    ],
    error: null,
  }
  record.content.watch = { items: [{ text: '关注 CPI 公布后的美债收益率 [2]', checks: [] }], error: null }
  state.record = record
  renderPage()
  await screen.findByText('今日要点')
  const sections = Array.from(document.querySelectorAll('[data-section]')).map((el) => el.getAttribute('data-section'))
  expect(sections).toEqual(['signal', 'kpi', 'review', 'highlights', 'focus', 'holdings', 'watch', 'more'])
  // 宏观与要闻折叠在"更多"里，默认不显示
  expect(screen.queryByRole('heading', { name: '今日 / 今晚宏观数据' })).toBeNull()
  expect(screen.getByText('回看昨日复盘')).toBeInTheDocument()
  expect(screen.getByText('值得关注')).toBeInTheDocument()
  expect(screen.getByText('盘中待验证')).toBeInTheDocument()
})

it('渲染没有新字段的旧晨报', async () => {
  renderPage()
  await screen.findByText('今日要点')
  const sections = Array.from(document.querySelectorAll('[data-section]')).map((el) => el.getAttribute('data-section'))
  expect(sections).not.toContain('signal')
  expect(sections).not.toContain('focus')
  expect(sections).not.toContain('watch')
  expect(sections).not.toContain('more')
  expect(screen.queryByText('更多')).toBeNull()
  expect(screen.getByRole('heading', { name: '今日 / 今晚宏观数据' })).toBeInTheDocument()
})


// ------------------------------------------------------------------ 午报 / 复盘

function makeReport(kind: 'midday' | 'close'): ReportRecord {
  const base = makeRecord()
  return {
    ...base,
    kind,
    template: { ...base.template, id: kind, kind, name: kind === 'close' ? '复盘' : '午报' },
    content: {
      signal: { label: '偏暖', basis: '上证 +0.5%' },
      headline: { text: '指数温和上行 [1]', checks: [] },
      bubbles: [
        {
          source: 3,
          title: '上证指数',
          time: '2026-10-30',
          url: null,
          fields: { 涨跌幅: '0.52%', 收盘: '3300' },
        },
      ],
      highlights: {
        items: [{ text: '成交额温和放大 [1]', checks: [], consistent: true, consistency_reason: null }],
        error: null,
        consistency_done: true,
      },
      angles: [
        { key: 'index', title: '指数与量能', line: '上证指数 3300 点', sources: [3], analysis: { text: '量能温和 [1]', checks: [] }, error: null },
        { key: 'breadth', title: '涨跌家数', line: '上涨 3000 家', sources: [3], analysis: null, error: null },
        { key: 'sectors', title: '板块', line: '半导体领涨', sources: [3], analysis: null, error: null },
        { key: 'funds', title: '资金', line: '主力净流入', sources: [3], analysis: null, error: null },
        { key: 'style', title: '风格', line: '大盘占优', sources: [3], analysis: null, error: null },
        { key: 'news', title: '消息面', line: '值得关注消息 1 条', sources: [1], analysis: null, error: null },
      ],
      focus: { items: [], error: null },
      holdings: [
        {
          instrument: { id: 1, kind: 'stock', code: '600519', name: '贵州茅台', exchange: 'SH' },
          group: '持仓',
          quote: { pct: 1.2, kind: 'quote', as_of: '2026-10-30 11:30:00' },
          news: [],
          error: null,
        },
        {
          instrument: { id: 3, kind: 'fund', code: '000001', name: '某混合基金', exchange: null },
          group: '持仓',
          quote: { pct: 0.5, kind: 'estimate', as_of: '2026-10-30 15:00:00' },
          news: [],
          error: null,
        },
      ],
      review: { items: [{ text: '早盘预判量能放大', verdict: '应验', reason: null, from: 'morning' }], error: null },
      watch: { items: [{ text: '关注下午量能 [1]', checks: [] }], error: null },
      more: {
        industries: [{ side: '涨幅前', name: '半导体', pct: 2.5 }],
        concepts: [{ name: '机器人', pct: 3.1 }],
        flows: [{ side: '净流入', name: '电子', net_yi: 12.3 }],
      },
      ...(kind === 'close'
        ? {
            tomorrow: {
              macro: [
                {
                  source: 2,
                  title: '中国 10 月 PMI',
                  time: '2026-10-31 09:30:00',
                  url: null,
                  fields: { 时间: '2026-10-31 09:30:00', 地区: '中国', 事件: '中国 10 月 PMI', 前值: '49.8', 预期: '50.0', 重要性: 3 },
                },
              ],
              error: null,
            },
            nav_updated: false,
          }
        : {}),
      macro: { items: [], error: null },
      overnight: { items: [], error: null },
      market_news: { items: [], error: null },
      verification: { total: 1, verified: 1, unverified: 0 },
      omitted: { classify: 0, highlights: 0, review: 0 },
      usage: { prompt_tokens: 100, completion_tokens: 50, calls: 2, cached_calls: 0 },
    },
  }
}

it('切换到午报读取午报接口', async () => {
  const user = userEvent.setup()
  state.reports.midday = makeReport('midday')
  renderPage()
  await screen.findByText('今日要点')
  await user.click(screen.getByText('午报'))
  expect(await screen.findByTestId('report-view')).toBeInTheDocument()
  expect(state.calls).toContain(`GET /api/reports/midday/${DAY}`)
  expect(screen.getByText('历史午报')).toBeInTheDocument()
  expect(screen.getByText('午后待验证')).toBeInTheDocument()
  expect(screen.getByText('以上为基于公开数据的分析，不构成投资建议')).toBeInTheDocument()
  // 午报没有模板设置，也不再出现晨报的内容
  expect(screen.queryByRole('button', { name: '模板设置' })).toBeNull()
  expect(screen.queryByRole('heading', { name: '今日 / 今晚宏观数据' })).toBeNull()
  // 持仓涨跌标“上午”
  expect(screen.getAllByText(/上午 \+1\.20%/).length).toBeGreaterThan(0)
})

it('复盘页按六个角度显示', async () => {
  const user = userEvent.setup()
  state.reports.close = makeReport('close')
  renderPage()
  await screen.findByText('今日要点')
  await user.click(screen.getByText('复盘'))
  await screen.findByTestId('report-view')
  expect(screen.getAllByTestId('angle-card')).toHaveLength(6)
  expect(state.calls).toContain(`GET /api/reports/close/${DAY}`)
  const sections = Array.from(document.querySelectorAll('[data-section]')).map((el) => el.getAttribute('data-section'))
  expect(sections).toEqual(['signal', 'kpi', 'review', 'highlights', 'angles', 'holdings', 'watch', 'tomorrow', 'more'])
  expect(screen.getByText('回看')).toBeInTheDocument()
  expect(screen.getByText('明日关注')).toBeInTheDocument()
  expect(screen.getByText(/中国 10 月 PMI/)).toBeInTheDocument()
  expect(screen.getAllByText(/全天 \+1\.20%/).length).toBeGreaterThan(0)
  // 净值未更新：场外基金旁注基于估算
  expect(screen.getByTestId('estimate-note')).toHaveTextContent('分析基于估算')
  expect(screen.queryByText('净值已更新')).toBeNull()
  // 更多里是行业、概念、资金流
  await user.click(screen.getByText('更多'))
  expect(await screen.findByText('半导体')).toBeInTheDocument()
  expect(screen.getByText('机器人')).toBeInTheDocument()
  expect(screen.getByText('电子')).toBeInTheDocument()
})

it('复盘净值已更新标记', async () => {
  const user = userEvent.setup()
  const report = makeReport('close')
  report.content.nav_updated = true
  state.reports.close = report
  renderPage()
  await screen.findByText('今日要点')
  await user.click(screen.getByText('复盘'))
  await screen.findByTestId('report-view')
  expect(screen.getByText('净值已更新')).toBeInTheDocument()
  expect(screen.queryByTestId('estimate-note')).toBeNull()
})

it('非交易日午报显示今天休市', async () => {
  const user = userEvent.setup()
  state.tradingDay = false
  renderPage()
  await screen.findByText('今日要点')
  await user.click(screen.getByText('午报'))
  expect(await screen.findByText('今天休市')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /立即生成/ })).toBeNull()
})

it('午报没有记录时可以立即生成，走午报接口', async () => {
  const user = userEvent.setup()
  renderPage()
  await screen.findByText('今日要点')
  await user.click(screen.getByText('午报'))
  expect(await screen.findByText('今天的午报尚未生成')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: /立即生成/ }))
  await waitFor(() => expect(state.calls).toContain(`POST /api/reports/midday/${DAY}/generate`))
  await waitFor(() => expect(state.calls).toContain(`GET /api/reports/midday/${DAY}/status`))
})

it('午报归档、删除走午报接口', async () => {
  const user = userEvent.setup()
  state.reports.midday = makeReport('midday')
  renderPage()
  await screen.findByText('今日要点')
  await user.click(screen.getByText('午报'))
  await screen.findByTestId('report-view')
  await user.click(screen.getByRole('button', { name: /^删\s*除$/ }))
  await user.click(await screen.findByRole('button', { name: '彻底删除' }))
  await waitFor(() => expect(state.calls).toContain(`DELETE /api/reports/midday/${DAY}`))
})

it('12:30 默认打开午报', async () => {
  state.now = '2026-10-30T12:30:00+08:00'
  state.reports.midday = makeReport('midday')
  renderPage()
  expect(await screen.findByTestId('report-view')).toHaveAttribute('data-kind', 'midday')
  expect(screen.getByText('历史午报')).toBeInTheDocument()
})

it('默认时间读设置里的午报和复盘时间', async () => {
  state.now = '2026-10-30T12:30:00+08:00'
  state.settings = { 'report.midday.time': '13:00', 'report.close.time': '15:30' }
  renderPage()
  // 12:30 < 13:00：仍是晨报时段
  expect(await screen.findByText('今日要点')).toBeInTheDocument()
  expect(screen.getByText('历史晨报')).toBeInTheDocument()
})

it('当前时段没有报告时打开当天最新一份', async () => {
  // 15:40 本该是复盘，但复盘还没有，今天只有午报
  state.now = '2026-10-30T15:40:00+08:00'
  state.reports.midday = makeReport('midday')
  renderPage()
  expect(await screen.findByTestId('report-view')).toHaveAttribute('data-kind', 'midday')
  expect(screen.getByText('历史午报')).toBeInTheDocument()
})

it('用户手动切换后不再被默认值覆盖', async () => {
  const user = userEvent.setup()
  state.now = '2026-10-30T12:30:00+08:00'
  state.reports.midday = makeReport('midday')
  renderPage()
  await screen.findByTestId('report-view')
  await user.click(screen.getByText('晨报'))
  expect(await screen.findByText('今日要点')).toBeInTheDocument()
  expect(screen.getByText('历史晨报')).toBeInTheDocument()
})

it('归档区列出三类并能查看午报', async () => {
  const user = userEvent.setup()
  const midday = makeReport('midday')
  midday.content.highlights.items[0].text = '归档的午报要点'
  state.archived = [
    { id: 1, kind: 'briefing', ref: DAY, title: `晨报 ${DAY}`, archived_at: '2026-10-30T09:00:00' },
    { id: 2, kind: 'midday', ref: DAY, title: `午报 ${DAY}`, archived_at: '2026-10-30T12:20:00' },
    { id: 3, kind: 'close', ref: DAY, title: `复盘 ${DAY}`, archived_at: '2026-10-30T15:40:00' },
  ]
  state.reports.midday = midday
  renderPage()
  await screen.findByText('今日要点')
  await user.click(screen.getByRole('button', { name: '归档区' }))
  const rows = await screen.findAllByTestId('archive-row')
  expect(rows).toHaveLength(3)
  expect(rows[0]).toHaveTextContent(`晨报 ${DAY}`)
  expect(rows[1]).toHaveTextContent(`午报 ${DAY}`)
  expect(rows[2]).toHaveTextContent(`复盘 ${DAY}`)
  await user.click(within(rows[1]).getByRole('button', { name: /^查\s*看$/ }))
  expect(await screen.findByTestId('report-view')).toHaveAttribute('data-kind', 'midday')
  expect(screen.queryByRole('button', { name: '重新生成' })).toBeNull()
})

it('非交易日默认打开晨报，即使已过午报时间', async () => {
  state.tradingDay = false
  state.now = '2026-10-30T12:30:00+08:00'
  renderPage()
  expect(await screen.findByText('今日要点')).toBeInTheDocument()
  expect(screen.getByText('历史晨报')).toBeInTheDocument()
})

it('切换标签页后，先前发出的生成请求不会让别的类型显示生成中', async () => {
  const user = userEvent.setup()
  state.generated = false
  let release: () => void = () => {}
  state.hold = new Promise<void>((resolve) => {
    release = resolve
  })
  renderPage()
  await user.click(await screen.findByRole('button', { name: /立即生成/ }))
  await user.click(screen.getByText('午报'))
  expect(await screen.findByText('今天的午报尚未生成')).toBeInTheDocument()
  release()
  await waitFor(() => expect(state.calls.length).toBeGreaterThanOrEqual(0))
  await new Promise((resolve) => setTimeout(resolve, 80))
  expect(screen.queryByText('正在生成…')).toBeNull()
  expect(state.calls.filter((c) => c.includes('/api/reports/midday') && c.endsWith('/status'))).toHaveLength(0)
})

it('从归档区恢复午报后停在午报标签和那一天', async () => {
  const user = userEvent.setup()
  state.reports.midday = makeReport('midday')
  state.archived = [{ id: 2, kind: 'midday', ref: DAY, title: `午报 ${DAY}`, archived_at: '2026-10-30T12:20:00' }]
  renderPage()
  await screen.findByText('今日要点')
  await user.click(screen.getByRole('button', { name: '归档区' }))
  await user.click(within(await screen.findByTestId('archive-row')).getByRole('button', { name: /^恢\s*复$/ }))
  expect(await screen.findByTestId('report-view')).toHaveAttribute('data-kind', 'midday')
  expect(screen.getByText('历史午报')).toBeInTheDocument()
  expect(document.querySelector('.ant-segmented-item-selected')).toHaveTextContent('午报')
})

it('从归档区恢复晨报仍回到晨报标签', async () => {
  const user = userEvent.setup()
  state.now = '2026-10-30T12:30:00+08:00'
  state.reports.midday = makeReport('midday')
  state.archived = [{ id: 1, kind: 'briefing', ref: DAY, title: `晨报 ${DAY}`, archived_at: '2026-10-30T09:00:00' }]
  renderPage()
  await screen.findByTestId('report-view')
  await user.click(screen.getByRole('button', { name: '归档区' }))
  await user.click(within(await screen.findByTestId('archive-row')).getByRole('button', { name: /^恢\s*复$/ }))
  expect(await screen.findByText('今日要点')).toBeInTheDocument()
  expect(document.querySelector('.ant-segmented-item-selected')).toHaveTextContent('晨报')
})
