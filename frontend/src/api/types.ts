export type Instrument = {
  id: number
  kind: 'stock' | 'etf' | 'fund'
  code: string
  name: string
  exchange: string | null
}

export type Workspace = { id: string; name: string; created_at: string }

export type WorkspaceList = { workspaces: Workspace[]; current: string }

export type Kind = Instrument['kind']

export const KIND_LABEL: Record<Kind, string> = { stock: '股票', etf: 'ETF', fund: '基金' }

export type SearchHit = { kind: Kind; code: string; name: string; exchange: string | null }

export type SearchResult = {
  items: SearchHit[]
  source_status: 'ok' | 'stale' | 'unavailable'
  message: string | null
}

export type Account = { id: number; name: string }

/** 交易规则标签（后端 instruments/settle.py） */
export type Settle = { label: string; t0: boolean; hint: string }

export type PositionRow = {
  instrument: Instrument
  settle?: Settle
  account: Account
  quantity: string
  diluted_total: string | null
  diluted_unit: string | null
  avg_total: string | null
  avg_unit: string | null
  realized_pnl: string
  first_date: string | null
  closed: boolean
}

export type WatchItem = Instrument & { note: string; added_at: string; settle?: Settle }

export type TxType = 'INITIAL' | 'BUY' | 'SELL' | 'DIVIDEND_CASH' | 'DIVIDEND_REINVEST' | 'SPLIT'

export type Transaction = {
  id: number
  instrument_id: number
  account_id: number
  type: TxType
  trade_date: string | null
  quantity: string | null
  price: string | null
  amount: string | null
  fee: string | null
  ratio: string | null
  is_dca: boolean
  note: string
}

export const TX_LABEL: Record<TxType, string> = {
  INITIAL: '初始持仓',
  BUY: '买入',
  SELL: '卖出',
  DIVIDEND_CASH: '现金分红',
  DIVIDEND_REINVEST: '红利再投资',
  SPLIT: '送转/拆分',
}

export type Block<T> = {
  status: 'ok' | 'loading' | 'error'
  data: T | null
  fetched_at: string | null
  source: string | null
  error: string | null
  last_success_at: string | null
  stale: boolean
}

export type Quote = {
  symbol: string
  name: string
  price: number | null
  prev_close: number | null
  open: number | null
  high: number | null
  low: number | null
  change: number | null
  pct: number | null
  volume: number | null
  amount: number | null
  turnover_pct: number | null
  pe_ttm: number | null
  total_mv: number | null
  pb: number | null
  time: string | null
  bids: [number, number][]
  asks: [number, number][]
  trade_date: string | null
}

export type IntradayRow = { time: string; price: number; volume: number | null; amount: number | null }
export type Intraday = { trade_date: string | null; rows: IntradayRow[] }

export type MarketStatus = {
  trading_day: boolean
  session: 'pre' | 'open' | 'lunch' | 'post' | 'closed'
  now: string
  next_open: string | null
  calendar: string | null
}

export type QuoteListItem = {
  instrument_id: number
  kind: Kind
  code: string
  price: number | null
  pct: number | null
  change: number | null
  time: string | null
  fetched_at: string | null
  price_kind: 'realtime' | 'estimate'
}

export type PriceKind = 'realtime' | 'close' | 'nav' | 'estimate'

export type HoldingRow = {
  account: Account
  quantity: string
  diluted_unit: string | null
  avg_unit: string | null
  price: string | null
  price_kind: PriceKind | null
  price_as_of: string | null
  market_value: string | null
  floating_pnl: string | null
  floating_pnl_pct: string | null
  holding_days: number | null
}

// ---------- 晨报 ----------

/** 晨报引用的一条资料（后端 guard.Source） */
export type Source = {
  id: number
  kind: string
  title: string
  time: string | null
  text: string
  url: string | null
  fields: Record<string, string | number | null> | null
  keywords: string[]
}

/** 模型文字里的一个数字及其核实结果（后端 guard.NumberCheck） */
export type NumberCheck = {
  start: number
  end: number
  raw: string
  value: number
  unit: string
  cited: number[]
  status: 'verified' | 'unverified'
  reason: string | null
}

export type HighlightItem = {
  text: string
  stripped_text?: string
  checks: NumberCheck[]
  consistent: boolean | null
  consistency_reason: string | null
}

export type HoldingNewsItem = {
  source: number
  /** news / notice / announcement（改版后才有） */
  kind?: string
  title: string
  time: string | null
  url: string | null
  importance: '重要' | '一般' | null
  impact: string | null
  stripped_text?: string
  checks: NumberCheck[]
}

export type HoldingSection = {
  instrument: Instrument
  group: string
  news: HoldingNewsItem[]
  error: string | null
  /** 改版字段：旧晨报里没有 */
  quote?: { pct: number; kind: 'quote' | 'estimate' | 'nav'; as_of: string | null } | null
  settle?: Settle | null
  summary?: {
    text: string
    stance: '利好' | '利空' | '中性' | null
    checks: NumberCheck[]
    stripped_text?: string
  } | null
}

export type SectionItem = {
  source: number
  title: string
  time: string | null
  url: string | null
  fields: Record<string, string | number | null> | null
}

export type MacroItem = SectionItem
export type OvernightItem = SectionItem
export type MarketNewsItem = SectionItem & {
  /** 改版字段：旧晨报里没有 */
  group?: string
  outlets?: string[]
  fresh?: boolean
}

/** 模型生成的一段文字及其数字核实结果 */
export type AiPiece = { text: string; checks: NumberCheck[] }

export type Signal = { label: string | null; basis: string }

export type FocusItem = {
  source: number
  kind?: string
  title: string
  time: string | null
  url: string | null
  direction: '利好' | '利空' | '中性' | null
  sectors: string[]
  analysis: AiPiece | null
}

export type WatchPoint = AiPiece

export type ReviewItem = {
  text: string
  verdict: '应验' | '未应验' | '无法判断'
  reason: AiPiece | null
  from?: string
}

export type Angle = {
  key: string
  title: string
  line: string
  sources: number[]
  analysis: AiPiece | null
  error: string | null
}

export type BriefingContent = {
  /** 日报新版式新增字段（全部可选：旧晨报里没有） */
  signal?: Signal
  headline?: AiPiece | null
  focus?: { items: FocusItem[]; error: string | null }
  watch?: { items: WatchPoint[]; error: string | null }
  review?: { items: ReviewItem[]; error: string | null }
  /** 午报 / 收盘复盘专有 */
  bubbles?: SectionItem[]
  angles?: Angle[]
  tomorrow?: { macro: MacroItem[]; error: string | null }
  more?: { industries?: unknown; concepts?: unknown; flows?: unknown }
  nav_updated?: unknown
  highlights: {
    items: HighlightItem[]
    error: string | null
    consistency_done: boolean
  }
  holdings: HoldingSection[]
  macro: { items: MacroItem[]; error: string | null }
  overnight: { items: OvernightItem[]; error: string | null }
  market_news: { items: MarketNewsItem[]; error: string | null }
  /** removed：生成 / 读取时删掉的未核实数字个数（用户 2026-11-04：晨报只保留已核实数字） */
  verification: { total: number; verified: number; unverified: number; removed?: number }
  omitted: Record<string, number>
  usage: {
    prompt_tokens: number
    completion_tokens: number
    calls: number
    cached_calls: number
  }
  stripped?: boolean
}

export type BriefingTemplate = {
  id: string
  kind: string
  name: string
  params: {
    highlight_count: number
    tone: string
    focus: string
    extra: string
    model: string | null
  }
  builtin: number
  updated_at: string
}

export type BriefingRecord = {
  day: string
  status: 'running' | 'done' | 'error'
  created_at: string
  window_start: string
  window_end: string
  model: string | null
  prompt_tokens: number | null
  completion_tokens: number | null
  template: BriefingTemplate
  sources: Source[]
  content: BriefingContent
  error: string | null
}

export type ReportRecord = BriefingRecord & { kind: 'morning' | 'midday' | 'close' }

/** 我的组合（后端 /api/monitor/*）；pct 类字段和 max_drawdown 是小数（0.05 = 5%） */
export type PortfolioSummary = {
  total_value: number
  today_pnl: number
  today_pct: number | null
  total_pnl: number
  total_pct: number | null
  max_drawdown: number | null
  as_of: string
}

export type PortfolioSeries = {
  points: { date: string; value: number; cost: number; pnl: number; index: number }[]
  benchmark: { date: string; value: number }[]
  missing: string[]
  start: string | null
}

export type AllocationRow = { name: string; value: number; pct: number }

export type PortfolioData = {
  summary: PortfolioSummary
  series: PortfolioSeries
  allocation: { by_kind: AllocationRow[]; by_account: AllocationRow[] }
}

export type ExposureData = {
  rows: { industry: string; value: number; pct: number }[]
  unknown_value: number
  no_data: string[]
  as_of: string | null
}

export type AlertRow = {
  id: number
  created_at: string
  rule: string
  instrument_id: number | null
  day: string
  title: string
  body: string
  notified_at: string | null
  read_at: string | null
}

export type AlertsData = { items: AlertRow[]; unread: number }

export type PortfolioMover = {
  instrument: { kind: string; code: string; name: string }
  pct: number
  pct_text?: string
  reason: { text: string; checks: NumberCheck[] } | null
  reason_error: string | null
}

/** 周报 / 月报（复用报告表，kind = weekly / monthly） */
export type PortfolioReportRecord = BriefingRecord & {
  kind: 'weekly' | 'monthly'
  content: BriefingContent & { movers?: PortfolioMover[] }
}

export type BriefingDay = {
  day: string
  status: string
  created_at: string
  verification: { total: number; verified: number; unverified: number } | null
}

/** 晨报资料类型在界面上的中文名 */
export const SOURCE_KIND_LABEL: Record<string, string> = {
  news: '新闻',
  notice: '公告',
  announcement: '公告',
  flash: '快讯',
  macro: '宏观',
  market: '行情',
}

/** 基金筛选（后端 funds/screen.py；收益率为 %，max_dd 为正的 %，规模单位亿） */
export type FundCriteria = {
  types?: string[]
  scale_min?: number
  scale_max?: number
  inception_years_min?: number
  ret_1y_min?: number
  ann_ret_3y_min?: number
  max_dd_max?: number
  sharpe_min?: number
  tenure_years_min?: number
}

export type FundStatRow = {
  code: string
  name: string | null
  fund_type: string | null
  scale_yi: number | null
  inception: string | null
  managers: string | null
  tenure_years: number | null
  ret_1w: number | null
  ret_1m: number | null
  ret_3m: number | null
  ret_6m: number | null
  ret_1y: number | null
  ret_3y: number | null
  max_dd: number | null
  sharpe: number | null
  ann_ret_3y: number | null
  detail_at: string | null
}

export type FundRefreshStatus = {
  state: 'idle' | 'running' | 'done' | 'error'
  done: number
  total: number
  failed: number
  universe_state: 'idle' | 'running' | 'done' | 'error'
  universe_result: { count?: number | null } | null
}

export type FundScreenResult = {
  rows: FundStatRow[]
  needs_detail: boolean
  pending: string[]
  status: FundRefreshStatus
  /** 全市场数据（fund_stats）最新一次更新的时间；没有数据为 null */
  data_updated_at?: string | null
  /** 全市场数据超过一天没有更新 */
  data_stale?: boolean
}

export type FundScheme = {
  id: number
  name: string
  criteria: FundCriteria
  last_run_at: string | null
  last_codes: string[] | null
}

export type FundSchemeRun = { codes: string[]; added: string[]; removed: string[]; ok: boolean }

export type FundCompareResult = {
  funds: { code: string; name: string | null }[]
  curves: Record<string, { date: string; value: number }[]>
  metrics: {
    code: string
    error: string | null
    max_dd: number | null
    recover_days: number | null
    ann_1y: number | null
    ann_3y: number | null
    sharpe: number | null
  }[]
  overlap: { codes: string[]; matrix: (number | null)[][] }
}

export type IndustryRow = {
  name: string
  pct: number | null
  amount_yi: number | null
  net_inflow_yi: number | null
  up: number | null
  down: number | null
  leader: string | null
  leader_pct: number | null
}

export type IndustryIndexRow = {
  date: string
  open: number | null
  high: number | null
  low: number | null
  close: number | null
  volume: number | null
  amount: number | null
}

export type IndustryFlow = {
  name: string
  pct: number | null
  inflow_yi: number | null
  outflow_yi: number | null
  net_yi: number | null
}

export type IndustryReport = {
  date: string
  title: string
  industry: string
  org: string
  rating: string
  info_code: string
  pdf_url: string
}

export type IndustryDetailData = {
  index: Block<IndustryIndexRow[]>
  flow: Block<IndustryFlow>
  reports: Block<IndustryReport[]>
}

// ---- 资料库（第 5a 阶段） ----

export type LibraryItem = {
  id: number
  kind: string
  title: string
  instrument_id: number | null
  industry: string | null
  doc_date: string | null
  source_url: string | null
  origin: string
  origin_ref: string
  ext: string | null
  size: number | null
  status: 'pending' | 'indexed' | 'failed'
  error: string | null
  ai_generated: number
  added_at: string
  indexed_at: string | null
}

export type LibraryStatus = { state: 'idle' | 'running'; queue: number; current: number | null; done: number; failed: number }

export type LibraryChunk = {
  chunk_id: number
  item_id: number
  title: string
  header: string
  body: string
  page: number | null
  kind: string
  doc_date: string | null
  ocr: boolean
  score: number
}

export type LibrarySearchResult = { facts: unknown[]; chunks: LibraryChunk[] }

export type LibraryCheck = {
  items: number
  chunks: number
  vectors: number
  fts: number
  missing_vectors: number[]
  orphan_vectors: number
  orphan_fts: number
  missing_files: unknown[]
  empty_items: number[]
}

export type LibraryRepair = {
  orphans_removed: number
  vectors_added: number
  vectors_skipped: number
  vectors_error: string | null
  failed_items: number[]
  requeued: number[]
}

export type LibraryRebuild = { state: 'idle' | 'running' | 'done' | 'error'; done: number; total: number; error: string | null; model: string | null }

// ---- AI 工作区（第 5a 阶段） ----

export type ChatContext = {
  instrument_data: boolean
  library: boolean
  briefing: boolean
  instruments: number[]
  items: number[]
  archive: number[]
}

export type ChatConversation = {
  id: number
  instrument_id: number | null
  title: string
  context: ChatContext
  created_at?: string
  updated_at?: string
}

export type ChatSource = {
  id: number
  kind?: string
  title: string
  time?: string | null
  url?: string | null
  page?: number | null
  item_id?: number | null
  ocr?: boolean
  cited?: boolean
}

export type ChatMessage = {
  id: number
  conversation_id: number
  role: 'user' | 'assistant'
  content: string
  sources: { sources?: ChatSource[]; omitted?: number } | null
  deleted_count: number
  prompt_tokens: number | null
  completion_tokens: number | null
  edited: boolean
  excluded: boolean
  created_at?: string
}

export type ArchiveEntry = { id: number; kind: string; ref: string; title: string; archived_at: string }

export type DdKind = 'public' | 'manager' | 'product'
export type DdNavColumns = { item_id: number; header_row: number; date: number; value: number }

export type DdSubject = {
  id: number
  kind: DdKind
  name: string
  instrument_id: number | null
  parent_id: number | null
  benchmark: string | null
  note: string | null
  nav_columns: DdNavColumns | null
  last_report_at: string | null
}

export type DdStatus = {
  state: 'idle' | 'running' | 'done' | 'error'
  report_id: number | null
  progress: unknown
  message: string | null
}

export type DdReportRow = { id: number; status: string; created_at: string; error: string | null }

export type DdMaterial = LibraryItem & { dd_subject_id?: number | null; dd_role?: 'nav' | 'custody' | null }

export type DdSubjectDetail = {
  subject: DdSubject
  children: DdSubject[]
  materials: DdMaterial[]
  reports: DdReportRow[]
  status: DdStatus
}

export type DdSource = {
  id: number
  kind: string
  title: string
  time: string | null
  text: string
  url: string | null
  fields: Record<string, string | number | null> | null
}

export type DdCheckpoint = {
  id: string
  title: string
  status: 'grounded' | 'missing' | 'interview'
  text: string | null
  checks: NumberCheck[]
  sources: number[]
  missing: string | null
  reason: string | null
  questions: string[]
  groups: { name: string; sources: number[] }[]
  consistency: { consistent: boolean; reason: string | null } | null
}

export type DdPart = { key: string; title: string; error: string | null; checkpoints: DdCheckpoint[] }

export type DdContent = {
  summary: { text: string; checks: NumberCheck[] } | null
  summary_error: string | null
  parts: DdPart[]
  checklists: {
    materials: { checkpoint: string; text: string; note: string | null }[]
    questions: { checkpoint: string; text: string }[]
  }
  consistency_done?: boolean
  library_error?: string | null
  library_refs?: Record<string, unknown>
  verification?: unknown
  usage?: { prompt_tokens?: number; completion_tokens?: number }
}

export type DdReport = {
  id: number
  subject_id: number
  status: string
  created_at: string
  model: string | null
  prompt_tokens: number | null
  completion_tokens: number | null
  template?: unknown
  sources: DdSource[]
  content: DdContent | null
  error: string | null
}

export type DdEstimate = { used: number; estimate: number; cap: number; confirm: boolean }

export type DdNavPreview = {
  item_id: number
  rows: string[][]
  detected: { header_row: number; date: number; value: number } | null
  saved: DdNavColumns | null
}

// ---- 行业研究（第 5b 阶段） ----

export type IndustryReportRow = IndustryReport
export type ResearchKind = 'industry' | 'stock' | 'fund'

export type ResearchPoint = {
  id: string
  title: string
  status: 'grounded' | 'missing'
  text: string | null
  checks: NumberCheck[]
  sources: number[]
  missing: string | null
  reason: string | null
  consistency: { consistent: boolean; reason: string | null } | null
}

export type ResearchPart = { key: string; title: string; error: string | null; points: ResearchPoint[] }

export type ResearchContent = {
  summary: { title?: string | null; text: string; checks: NumberCheck[] } | null
  summary_error: string | null
  parts: ResearchPart[]
  checklists: { materials: { point: string; text: string; note: string | null }[] }
  consistency_done?: boolean
  library_error?: string | null
  library_refs?: Record<string, unknown>
  verification?: { total?: number; verified?: number; unverified?: number; removed?: number } | null
  usage?: { prompt_tokens?: number; completion_tokens?: number }
}

export type ResearchReportRecord = {
  id: number
  target_kind: ResearchKind
  target: string
  status: string
  created_at: string
  model: string | null
  prompt_tokens: number | null
  completion_tokens: number | null
  sources: DdSource[]
  content: ResearchContent | null
  error: string | null
}

export type ResearchStatus = {
  state: 'idle' | 'running' | 'done' | 'error'
  report_id: number | null
  progress: string | null
  error: string | null
}

export type ResearchEstimate = { used: number; cap: number; estimate: number; needs_confirm: boolean }

export type ResearchDetail = {
  subject: { name: string } & Record<string, unknown>
  reports: DdReportRow[]
  status: ResearchStatus
  library: { items: number; ready: number } | null
}

export type ResearchStock = { instrument_id: number; code: string; name: string }

export type TemplateField = {
  key: string
  label: string
  type: 'text' | 'textarea' | 'int' | 'bool'
  min?: number
  max?: number
  max_len?: number
  help?: string
  message?: string
}

export type TemplateItem = {
  id: string
  kind: string
  name: string
  used_by: string
  fields: TemplateField[]
  params: Record<string, string | number | boolean | null>
  defaults: Record<string, string | number | boolean | null>
  modified: boolean
  updated_at: string | null
  model: string
}
