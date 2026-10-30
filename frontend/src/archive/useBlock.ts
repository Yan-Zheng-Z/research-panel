import { useCallback } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type { Block } from '../api/types'

function qs(params?: Record<string, string>): string {
  return params && Object.keys(params).length ? '?' + new URLSearchParams(params).toString() : ''
}

export function useBlock<T>(instrumentId: number, name: string, params?: Record<string, string>, enabled = true) {
  const qc = useQueryClient()
  const key = ['block', instrumentId, name, params]
  const path = `/api/archive/${instrumentId}/blocks/${name}`
  const query = useQuery({
    queryKey: key,
    enabled,
    queryFn: () => api<Block<T>>(path + qs(params)),
    refetchInterval: (q) => (q.state.data?.status === 'loading' ? 2000 : false),
  })
  const paramsKey = JSON.stringify(params ?? null)
  const refresh = useCallback(async () => {
    const b = await api<Block<T>>(`${path}/refresh${qs(params)}`, { method: 'POST' })
    qc.setQueryData(['block', instrumentId, name, params], b)
    return b
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qc, path, instrumentId, name, paramsKey])
  return { block: query.data, isPending: query.isPending, refresh }
}
