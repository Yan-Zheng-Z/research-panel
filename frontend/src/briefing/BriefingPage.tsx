import { useEffect, useState } from 'react'
import { Button, Empty, Skeleton, Tag } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type { BriefingDay, BriefingRecord, MarketStatus } from '../api/types'
import { BriefingView } from './BriefingView'

type BriefingList = { days: BriefingDay[] }
type GenerateStatus = { state: 'idle' | 'running' | 'done' | 'error'; message: string | null }

function statusOf(error: unknown): number | undefined {
  return (error as { status?: number } | null)?.status
}

function localToday(): string {
  return new Date().toISOString().slice(0, 10)
}

export function BriefingPage({
  pollIntervalMs = 2000,
  onOpenTemplate,
}: {
  /** 测试注入更短的轮询间隔；正式界面用 2 秒 */
  pollIntervalMs?: number
  onOpenTemplate?: () => void
}) {
  const qc = useQueryClient()
  const [picked, setPicked] = useState<string | null>(null)
  const [requested, setRequested] = useState(false)

  const market = useQuery({
    queryKey: ['market-status'],
    queryFn: () => api<MarketStatus>('/api/market/status'),
    retry: false,
  })
  const history = useQuery({
    queryKey: ['briefings'],
    queryFn: () => api<BriefingList>('/api/briefings'),
    retry: false,
  })

  const today = market.data?.now?.slice(0, 10) ?? history.data?.days?.[0]?.day ?? localToday()
  const day = picked ?? today
  const tradingDay = market.data?.trading_day ?? true

  const recordQuery = useQuery({
    queryKey: ['briefing', day],
    queryFn: () => api<BriefingRecord>(`/api/briefings/${day}`),
    retry: false,
  })

  const record = statusOf(recordQuery.error) === 404 ? undefined : recordQuery.data
  const recordRunning = record?.status === 'running'
  // 刷新页面时若记录仍是 running（占位行），也自动接着轮询
  const generating = requested || recordRunning

  const generate = useMutation({
    mutationFn: () => api<{ started: boolean }>(`/api/briefings/${day}/generate`, { method: 'POST' }),
    onSuccess: () => {
      qc.removeQueries({ queryKey: ['briefing-status', day] })
      setRequested(true)
    },
  })

  const statusQuery = useQuery({
    queryKey: ['briefing-status', day],
    queryFn: () => api<GenerateStatus>(`/api/briefings/${day}/status`),
    enabled: generating,
    refetchInterval: generating ? pollIntervalMs : false,
    retry: false,
  })

  useEffect(() => {
    if (!generating) return
    const state = statusQuery.data?.state
    if (state !== 'done' && state !== 'error') return
    setRequested(false)
    void qc.invalidateQueries({ queryKey: ['briefing', day] })
    void qc.invalidateQueries({ queryKey: ['briefings'] })
  }, [generating, statusQuery.data, qc, day])

  const mutateRecord = useMutation({
    mutationFn: (action: 'strip-unverified' | 'restore') =>
      api<BriefingRecord>(`/api/briefings/${day}/${action}`, { method: 'POST' }),
    onSuccess: (updated) => {
      qc.setQueryData(['briefing', day], updated)
      void qc.invalidateQueries({ queryKey: ['briefings'] })
    },
  })

  const busy = mutateRecord.isPending
  const days = [...(history.data?.days ?? [])].sort((a, b) => b.day.localeCompare(a.day))
  const loading = recordQuery.isPending && statusOf(recordQuery.error) !== 404

  const emptyText = generating
    ? '正在生成…'
    : day === today && !tradingDay
      ? '今天不是交易日'
      : day === today
        ? '今天的晨报尚未生成'
        : '当天没有晨报'

  return (
    <div style={{ display: 'flex', height: '100%', minHeight: 0 }}>
      <aside
        style={{
          width: 220,
          flex: 'none',
          borderRight: '1px solid rgba(127, 127, 127, 0.18)',
          overflow: 'auto',
          padding: '12px 8px',
          boxSizing: 'border-box',
        }}
      >
        <div className="g-muted" style={{ fontSize: 12, padding: '0 6px 8px' }}>
          历史晨报
        </div>
        {days.length === 0 && (
          <div className="g-muted" style={{ fontSize: 13, padding: '0 6px' }}>
            暂无
          </div>
        )}
        {days.map((item) => {
          const active = item.day === day
          return (
            <div key={item.day} style={{ marginBottom: 4 }}>
              <button
                type="button"
                onClick={() => setPicked(item.day)}
                style={{
                  width: '100%',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  border: 'none',
                  borderRadius: 8,
                  padding: '6px 8px',
                  cursor: 'pointer',
                  textAlign: 'left',
                  background: active ? 'rgba(79, 140, 255, 0.18)' : 'transparent',
                  color: 'inherit',
                  fontSize: 13,
                }}
              >
                <span style={{ flex: 1 }}>{item.day}</span>
                <Tag style={{ marginInlineEnd: 0, fontSize: 11 }}>
                  已核实 {item.verification?.verified ?? 0}/{item.verification?.total ?? 0}
                </Tag>
              </button>
            </div>
          )
        })}
      </aside>
      <div style={{ flex: 1, minWidth: 0, height: '100%', overflow: 'auto', padding: 16, boxSizing: 'border-box' }}>
        {record && !recordRunning ? (
          <BriefingView
            record={record}
            generating={generating}
            busy={busy}
            onRegenerate={() => generate.mutate()}
            onStrip={() => mutateRecord.mutate('strip-unverified')}
            onRestore={() => mutateRecord.mutate('restore')}
            onOpenTemplate={onOpenTemplate}
          />
        ) : loading ? (
          <Skeleton active paragraph={{ rows: 6 }} />
        ) : (
          <div style={{ height: '100%', display: 'grid', placeItems: 'center' }}>
            <Empty description={emptyText}>
              {day === today && tradingDay && !generating && (
                <Button type="primary" loading={generate.isPending} onClick={() => generate.mutate()}>
                  立即生成
                </Button>
              )}
              {generate.error && !generating && (
                <div style={{ color: '#cf1322', marginTop: 8 }}>{generate.error.message}</div>
              )}
            </Empty>
          </div>
        )}
      </div>
    </div>
  )
}
