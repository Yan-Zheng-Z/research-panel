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

export type PositionRow = {
  instrument: Instrument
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

export type WatchItem = Instrument & { note: string; added_at: string }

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
  account: string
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
