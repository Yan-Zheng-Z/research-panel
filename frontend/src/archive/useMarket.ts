import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import type { Block, MarketStatus, Quote } from '../api/types'

export function useMarket() {
  return useQuery({
    queryKey: ['market-status'],
    queryFn: () => api<MarketStatus>('/api/market/status'),
    refetchInterval: 60_000,
  })
}

/** 交易时段（open）内的轮询间隔（毫秒，取设置 refresh.intraday_seconds）；其余时段不轮询 */
export function useLiveInterval(): number | false {
  const market = useMarket()
  const settings = useQuery({ queryKey: ['settings'], queryFn: () => api<Record<string, unknown>>('/api/settings') })
  if (market.data?.session !== 'open') return false
  const s = Number(settings.data?.['refresh.intraday_seconds'])
  return (Number.isFinite(s) && s >= 1 ? s : 30) * 1000
}

export function useQuote(instrumentId: number, enabled = true) {
  const interval = useLiveInterval()
  return useQuery({
    queryKey: ['quote', instrumentId],
    queryFn: () => api<Block<Quote>>(`/api/quotes/${instrumentId}`),
    enabled,
    refetchInterval: (q) => (q.state.data?.status === 'loading' ? 2000 : interval),
  })
}
