import { useEffect, useState } from 'react'
import { Button, Empty, Skeleton, Tag } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type { BriefingDay, BriefingRecord, MarketStatus, WorkspaceList } from '../api/types'
import { ArchiveArea, type ArchiveItem } from './ArchiveArea'
import { BriefingView } from './BriefingView'
import { TemplateDrawer } from './TemplateDrawer'

type BriefingList = { days: BriefingDay[] }
type GenerateStatus = { state: 'idle' | 'running' | 'done' | 'error'; message: string | null }
type Attempt = { day: string; workspace: string }

function statusOf(error: unknown): number | undefined {
  return (error as { status?: number } | null)?.status
}

function errorMessage(error: unknown): string | null {
  if (error == null) return null
  return error instanceof Error ? error.message : String(error)
}

/** 北京日期（UTC+8，无夏令时） */
function beijingToday(): string {
  return new Date(Date.now() + 8 * 60 * 60 * 1000).toISOString().slice(0, 10)
}

type BodyProps = {
  workspace: string
  pollIntervalMs: number
  recordPollIntervalMs: number
  onOpenTemplate?: () => void
}

function BriefingBody({ workspace, pollIntervalMs, recordPollIntervalMs, onOpenTemplate }: BodyProps) {
  const qc = useQueryClient()
  const [picked, setPicked] = useState<string | null>(null)
  // 一次生成尝试只属于“某天 + 某个工作空间”；切换后不再沿用
  const [attempt, setAttempt] = useState<Attempt | null>(null)
  const [staleMessage, setStaleMessage] = useState<string | null>(null)
  const [templateOpen, setTemplateOpen] = useState(false)
  // 左侧“归档区”入口：在晨报和归档区之间切换主区域
  const [mode, setMode] = useState<'briefings' | 'archive'>('briefings')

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

  // 与归档区共用缓存：用来提示“这天的晨报已归档”
  const archived = useQuery({
    queryKey: ['library-archive', 'briefing'],
    queryFn: () => api<ArchiveItem[]>('/api/library/archive?kind=briefing'),
    retry: false,
  })

  const today = market.data?.now?.slice(0, 10) ?? history.data?.days?.[0]?.day ?? beijingToday()
  const day = picked ?? today
  // 非交易日也生成晨报（用户决定 2026-11-01），只在页面上注明
  const tradingDay = market.data?.trading_day ?? true

  const recordQuery = useQuery({
    queryKey: ['briefing', day],
    queryFn: () => api<BriefingRecord>(`/api/briefings/${day}`),
    retry: false,
    refetchInterval: (query) => {
      if (day !== today) return false
      const data = query.state.data
      if (data !== undefined && data.status !== 'running') return false
      const error = query.state.error
      if (error && statusOf(error) !== 404) return false
      return recordPollIntervalMs
    },
  })

  const record = statusOf(recordQuery.error) === 404 ? undefined : recordQuery.data
  const recordRunning = record?.status === 'running'
  const attemptMatches = attempt !== null && attempt.day === day && attempt.workspace === workspace
  // 刷新页面时记录可能仍是 running 占位行；若后端已给出终止状态，staleMessage 会停止轮询
  const generating = attemptMatches || (recordRunning && staleMessage === null)

  const statusKey = ['briefing-status', workspace, day]

  const generate = useMutation({
    mutationFn: (target: string) =>
      api<{ started: boolean }>(`/api/briefings/${target}/generate`, { method: 'POST' }),
    onSuccess: (_data, target) => {
      qc.removeQueries({ queryKey: ['briefing-status', workspace, target] })
      setStaleMessage(null)
      setAttempt({ day: target, workspace })
    },
  })

  const statusQuery = useQuery({
    queryKey: statusKey,
    queryFn: () => api<GenerateStatus>(`/api/briefings/${day}/status`),
    enabled: generating,
    refetchInterval: generating ? pollIntervalMs : false,
    retry: false,
  })

  useEffect(() => {
    if (!generating) return
    const status = statusQuery.data
    if (!status || status.state === 'running') return
    // 任何非 running 状态都是终止状态（done / error / idle）
    setAttempt(null)
    if (recordRunning) setStaleMessage(status.message ?? '上次生成被中断')
    void qc.invalidateQueries({ queryKey: ['briefing', day] })
    void qc.invalidateQueries({ queryKey: ['briefings'] })
  }, [generating, statusQuery.data, qc, day, recordRunning])

  const mutateRecord = useMutation({
    mutationFn: ({ action, target }: { action: 'strip-unverified' | 'restore'; target: string }) =>
      api<BriefingRecord>(`/api/briefings/${target}/${action}`, { method: 'POST' }),
    onSuccess: (updated, { target }) => {
      qc.setQueryData(['briefing', target], updated)
      void qc.invalidateQueries({ queryKey: ['briefings'] })
    },
  })

  // 归档（移到资料库归档区）与彻底删除
  const removeRecord = useMutation({
    mutationFn: ({ action, target }: { action: 'archive' | 'delete'; target: string }) =>
      action === 'archive'
        ? api(`/api/briefings/${target}/archive`, { method: 'POST' })
        : api(`/api/briefings/${target}`, { method: 'DELETE' }),
    onSuccess: (_data, { target }) => {
      qc.removeQueries({ queryKey: ['briefing', target] })
      void qc.invalidateQueries({ queryKey: ['briefing', target] })
      void qc.invalidateQueries({ queryKey: ['briefings'] })
      void qc.invalidateQueries({ queryKey: ['library-archive'] })
    },
  })

  const selectDay = (next: string) => {
    setMode('briefings')
    setPicked(next)
    setAttempt(null)
    setStaleMessage(null)
    generate.reset()
    mutateRecord.reset()
    removeRecord.reset()
  }

  const busy = mutateRecord.isPending || removeRecord.isPending
  const days = [...(history.data?.days ?? [])].sort((a, b) => b.day.localeCompare(a.day))
  const loading = recordQuery.isPending && statusOf(recordQuery.error) !== 404
  const recordError =
    recordQuery.error && statusOf(recordQuery.error) !== 404 ? errorMessage(recordQuery.error) : null

  // 外部传入的 onOpenTemplate（测试/上级页面）优先；否则在页面内打开模板抽屉
  const openTemplate = onOpenTemplate ?? (() => setTemplateOpen(true))
  const templateSaved = () => {
    void qc.invalidateQueries({ queryKey: ['briefing-template'] })
    void qc.invalidateQueries({ queryKey: ['briefing', day] })
  }

  const emptyText = generating
    ? '正在生成…'
    : staleMessage
      ? staleMessage
      : (Array.isArray(archived.data) ? archived.data : []).some((item) => item.ref === day)
        ? '这天的晨报已归档，可在“归档区”查看或恢复'
        : day === today
        ? tradingDay
          ? '今天的晨报尚未生成'
          : '今天不是交易日，晨报尚未生成（新闻从上一交易日收盘起算）'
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
        <Button
          size="small"
          block
          type={mode === 'archive' ? 'primary' : 'default'}
          aria-pressed={mode === 'archive'}
          style={{ marginBottom: 10 }}
          onClick={() => setMode('archive')}
        >
          归档区
        </Button>
        <div className="g-muted" style={{ fontSize: 12, padding: '0 6px 8px' }}>
          历史晨报
        </div>
        {days.length === 0 && (
          <div className="g-muted" style={{ fontSize: 13, padding: '0 6px' }}>
            暂无
          </div>
        )}
        {days.map((item) => {
          const active = mode === 'briefings' && item.day === day
          return (
            <div key={item.day} style={{ marginBottom: 4 }}>
              <button
                type="button"
                onClick={() => selectDay(item.day)}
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
        {mode === 'archive' ? (
          <ArchiveArea onRestored={(restored) => selectDay(restored)} />
        ) : (
        <>
        {!(record && !recordRunning) && (
          <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 8 }}>
            <Button size="small" onClick={openTemplate}>
              模板设置
            </Button>
          </div>
        )}
        {record && !recordRunning ? (
          <BriefingView
            record={record}
            generating={generating}
            busy={busy}
            canRegenerate={day === today}
            generateError={errorMessage(generate.error)}
            actionError={errorMessage(mutateRecord.error ?? removeRecord.error)}
            onRegenerate={() => generate.mutate(day)}
            onStrip={() => mutateRecord.mutate({ action: 'strip-unverified', target: day })}
            onRestore={() => mutateRecord.mutate({ action: 'restore', target: day })}
            onOpenTemplate={openTemplate}
            onArchive={() => removeRecord.mutate({ action: 'archive', target: day })}
            onDelete={() => removeRecord.mutate({ action: 'delete', target: day })}
          />
        ) : recordError ? (
          <div style={{ height: '100%', display: 'grid', placeItems: 'center' }}>
            <Empty description={recordError}>
              <Button onClick={() => void recordQuery.refetch()}>重试</Button>
            </Empty>
          </div>
        ) : loading ? (
          <Skeleton active paragraph={{ rows: 6 }} />
        ) : (
          <div style={{ height: '100%', display: 'grid', placeItems: 'center' }}>
            <Empty description={emptyText}>
              {day === today && !generating && (
                <Button type="primary" loading={generate.isPending} onClick={() => generate.mutate(day)}>
                  立即生成
                </Button>
              )}
              {generate.error && !generating && (
                <div style={{ color: '#cf1322', marginTop: 8 }}>{generate.error.message}</div>
              )}
            </Empty>
          </div>
        )}
        </>
        )}
      </div>
      <TemplateDrawer
        open={templateOpen}
        onClose={() => setTemplateOpen(false)}
        onSaved={templateSaved}
      />
    </div>
  )
}

export function BriefingPage({
  pollIntervalMs = 2000,
  recordPollIntervalMs = 5000,
  onOpenTemplate,
}: {
  /** 测试注入更短的轮询间隔；正式界面用 2 秒 */
  pollIntervalMs?: number
  /** 今天尚无终止晨报时低频检查后台任务写库结果的间隔；正式界面用 5 秒 */
  recordPollIntervalMs?: number
  onOpenTemplate?: () => void
}) {
  // 与 Shell 共用 ['workspaces'] 缓存；用工作空间 id 做 key，切换时丢弃全部页面状态
  const workspaces = useQuery({
    queryKey: ['workspaces'],
    queryFn: () => api<WorkspaceList>('/api/workspaces'),
    retry: false,
  })
  const workspace = workspaces.data?.current ?? ''
  return (
    <BriefingBody
      key={workspace}
      workspace={workspace}
      pollIntervalMs={pollIntervalMs}
      recordPollIntervalMs={recordPollIntervalMs}
      onOpenTemplate={onOpenTemplate}
    />
  )
}
