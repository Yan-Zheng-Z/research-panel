import { useCallback } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import type { Block } from '../api/types'

function qs(params?: Record<string, string>): string {
  return params && Object.keys(params).length ? '?' + new URLSearchParams(params).toString() : ''
}

/** 查询本身失败（网络断开 / 5xx）时合成的错误块，DataBlock 据此显示错误和重试 */
function failedBlock<T>(error: unknown): Block<T> {
  const msg = error instanceof ApiError ? error.message : '无法连接后台服务，请稍后重试'
  return { status: 'error', data: null, fetched_at: null, source: null, error: msg, last_success_at: null, stale: false }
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
  const block = query.data ?? (query.isError ? failedBlock<T>(query.error) : undefined)
  return { block, isPending: query.isPending, isError: query.isError, error: query.error, refresh }
}
