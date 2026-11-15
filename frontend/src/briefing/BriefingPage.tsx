import { useEffect, useState } from 'react'
import { Button, Empty, Segmented, Skeleton, Tag } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type { BriefingDay, BriefingRecord, MarketStatus, ReportRecord, WorkspaceList } from '../api/types'
import { ArchiveArea, type ArchiveItem } from './ArchiveArea'
import { BriefingView } from './BriefingView'
import { ReportView } from './ReportView'
import { TemplateDrawer } from './TemplateDrawer'

type BriefingList = { days: BriefingDay[] }
type Kind = 'morning' | 'midday' | 'close'
type GenerateStatus = { state: 'idle' | 'running' | 'done' | 'error'; message: string | null }
type Attempt = { day: string; workspace: string; kind: Kind }

const KIND_LABEL: Record<Kind, string> = { morning: '晨报', midday: '午报', close: '复盘' }
const KINDS: Kind[] = ['morning', 'midday', 'close']
/** 归档区里的 kind 名与这里不同：晨报叫 briefing */
const ARCHIVE_KIND: Record<Kind, string> = { morning: 'briefing', midday: 'midday', close: 'close' }
const DEFAULT_MIDDAY = '12:10'
const DEFAULT_CLOSE = '15:30'

/** 每种报告的接口路径与缓存键；晨报沿用原来的 /api/briefings，其余走 /api/reports */
function endpoints(kind: Kind) {
  const morning = kind === 'morning'
  return {
    listPath: morning ? '/api/briefings' : `/api/reports?kind=${kind}`,
    recordPath: (day: string) => (morning ? `/api/briefings/${day}` : `/api/reports/${kind}/${day}`),
    listKey: morning ? ['briefings'] : ['reports', kind],
    recordKey: (day: string) => (morning ? ['briefing', day] : ['report', kind, day]),
    statusKey: (workspace: string, day: string) =>
      morning ? ['briefing-status', workspace, day] : ['report-status', kind, workspace, day],
  }
}

function timeOr(value: unknown, fallback: string): string {
  return typeof value === 'string' && /^\d{1,2}:\d{2}$/.test(value) ? value.padStart(5, '0') : fallback
}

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
  onOpenIndustryResearch?: (kind: string, target: string) => void
}

function BriefingBody({ workspace, pollIntervalMs, recordPollIntervalMs, onOpenTemplate, onOpenIndustryResearch }: BodyProps) {
  const qc = useQueryClient()
  const [picked, setPicked] = useState<string | null>(null)
  // 一次生成尝试只属于“某天 + 某个工作空间”；切换后不再沿用
  const [attempt, setAttempt] = useState<Attempt | null>(null)
  const [staleMessage, setStaleMessage] = useState<string | null>(null)
  const [templateOpen, setTemplateOpen] = useState(false)
  // 左侧“归档区”入口：在晨报和归档区之间切换主区域
  const [mode, setMode] = useState<'briefings' | 'archive'>('briefings')
  // 晨报 / 午报 / 复盘：用户点选后固定；没点过时用首次加载算出的默认值
  const [userKind, setUserKind] = useState<Kind | null>(null)
  const [autoKind, setAutoKind] = useState<Kind | null>(null)
  const kind: Kind = userKind ?? autoKind ?? 'morning'
  const ep = endpoints(kind)
  const kindLabel = KIND_LABEL[kind]
  const resolved = userKind !== null || autoKind !== null

  const market = useQuery({
    queryKey: ['market-status'],
    queryFn: () => api<MarketStatus>('/api/market/status'),
    retry: false,
  })
  const settings = useQuery({
    queryKey: ['settings'],
    queryFn: () => api<Record<string, unknown>>('/api/settings'),
    retry: false,
  })
  // 三种报告的历史都要读：默认类型要知道“今天哪些已有”
  const lists = {
    morning: useQuery({ queryKey: endpoints('morning').listKey, queryFn: () => api<BriefingList>(endpoints('morning').listPath), retry: false }),
    midday: useQuery({ queryKey: endpoints('midday').listKey, queryFn: () => api<BriefingList>(endpoints('midday').listPath), retry: false }),
    close: useQuery({ queryKey: endpoints('close').listKey, queryFn: () => api<BriefingList>(endpoints('close').listPath), retry: false }),
  }
  const history = lists[kind]

  // 与归档区共用缓存：用来提示“这天的报告已归档”
  const archived = useQuery({
    queryKey: ['library-archive', 'all'],
    queryFn: () => api<ArchiveItem[]>('/api/library/archive'),
    retry: false,
  })

  const today = market.data?.now?.slice(0, 10) ?? lists.morning.data?.days?.[0]?.day ?? beijingToday()

  const defaultsReady =
    !market.isPending && !settings.isPending && KINDS.every((k) => !lists[k].isPending)
  useEffect(() => {
    if (autoKind !== null || !defaultsReady) return
    const hhmm = market.data?.now?.slice(11, 16) ?? ''
    const middayAt = timeOr(settings.data?.['report.midday.time'], DEFAULT_MIDDAY)
    const closeAt = timeOr(settings.data?.['report.close.time'], DEFAULT_CLOSE)
    // 非交易日没有午报 / 复盘；晨报每天都生成，默认看晨报
    const tradingToday = market.data?.trading_day ?? true
    const current: Kind =
      !tradingToday || !hhmm || hhmm < middayAt ? 'morning' : hhmm < closeAt ? 'midday' : 'close'
    const hasToday = (k: Kind) => (lists[k].data?.days ?? []).some((d) => d.day === today)
    // 当前时段没有报告：退回今天已有的最新一份（复盘 > 午报 > 晨报）
    const fallback = (['close', 'midday', 'morning'] as Kind[]).find(hasToday)
    setAutoKind(hasToday(current) ? current : (fallback ?? current))
  }, [autoKind, defaultsReady, market.data, settings.data, lists, today])
  const day = picked ?? today
  // 非交易日也生成晨报（用户决定 2026-11-01），只在页面上注明
  const tradingDay = market.data?.trading_day ?? true

  const recordQuery = useQuery({
    queryKey: ep.recordKey(day),
    queryFn: () => api<BriefingRecord>(ep.recordPath(day)),
    enabled: resolved,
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
  const attemptMatches = attempt !== null && attempt.day === day && attempt.workspace === workspace && attempt.kind === kind
  // 刷新页面时记录可能仍是 running 占位行；若后端已给出终止状态，staleMessage 会停止轮询
  const generating = attemptMatches || (recordRunning && staleMessage === null)

  const statusKey = ep.statusKey(workspace, day)

  const generate = useMutation({
    // kind 随请求一起带上：请求返回前切了标签页，也不会记到别的类型上
    mutationFn: ({ target, kind: k }: { target: string; kind: Kind }) =>
      api<{ started: boolean }>(`${endpoints(k).recordPath(target)}/generate`, { method: 'POST' }),
    onSuccess: (_data, { target, kind: k }) => {
      qc.removeQueries({ queryKey: endpoints(k).statusKey(workspace, target) })
      setStaleMessage(null)
      setAttempt({ day: target, workspace, kind: k })
    },
  })

  const statusQuery = useQuery({
    queryKey: statusKey,
    queryFn: () => api<GenerateStatus>(`${ep.recordPath(day)}/status`),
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
    void qc.invalidateQueries({ queryKey: ep.recordKey(day) })
    void qc.invalidateQueries({ queryKey: ep.listKey })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [generating, statusQuery.data, qc, day, recordRunning])

  // 归档（移到资料库归档区）与彻底删除
  const removeRecord = useMutation({
    mutationFn: ({ action, target }: { action: 'archive' | 'delete'; target: string }) =>
      action === 'archive'
        ? api(`${ep.recordPath(target)}/archive`, { method: 'POST' })
        : api(ep.recordPath(target), { method: 'DELETE' }),
    onSuccess: (_data, { target }) => {
      qc.removeQueries({ queryKey: ep.recordKey(target) })
      void qc.invalidateQueries({ queryKey: ep.recordKey(target) })
      void qc.invalidateQueries({ queryKey: ep.listKey })
      void qc.invalidateQueries({ queryKey: ['library-archive'] })
    },
  })

  const selectDay = (next: string) => {
    setMode('briefings')
    setPicked(next)
    setAttempt(null)
    setStaleMessage(null)
    generate.reset()
    removeRecord.reset()
  }

  const selectKind = (next: Kind) => {
    setMode('briefings')
    setUserKind(next)
    setPicked(null)
    setAttempt(null)
    setStaleMessage(null)
    generate.reset()
    removeRecord.reset()
  }

  const busy = removeRecord.isPending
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
  const canRegenerate = day === today && (kind === 'morning' || tradingDay)

  // 午报 / 复盘只在交易日生成；晨报非交易日也生成
  const closedToday = kind !== 'morning' && day === today && !tradingDay
  const emptyText = generating
    ? '正在生成…'
    : staleMessage
      ? staleMessage
      : (Array.isArray(archived.data) ? archived.data : []).some(
            (item) => item.kind === ARCHIVE_KIND[kind] && item.ref === day,
          )
        ? `这天的${kindLabel}已归档，可在“归档区”查看或恢复`
        : closedToday
          ? '今天休市'
          : day === today
            ? kind !== 'morning'
              ? `今天的${kindLabel}尚未生成`
              : tradingDay
                ? '今天的晨报尚未生成'
                : '今天不是交易日，晨报尚未生成（新闻从上一交易日收盘起算）'
            : `当天没有${kindLabel}`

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
          历史{kindLabel}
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
                  已核实 {item.verification?.verified ?? 0}
                </Tag>
              </button>
            </div>
          )
        })}
      </aside>
      <div style={{ flex: 1, minWidth: 0, height: '100%', overflow: 'auto', padding: 16, boxSizing: 'border-box' }}>
        <div style={{ display: 'flex', marginBottom: 12 }}>
          <Segmented<Kind>
            aria-label="报告类型"
            value={kind}
            options={KINDS.map((k) => ({ value: k, label: KIND_LABEL[k] }))}
            onChange={selectKind}
          />
        </div>
        {!resolved ? (
          <Skeleton active paragraph={{ rows: 6 }} />
        ) : mode === 'archive' ? (
          <ArchiveArea
            onOpenIndustryResearch={onOpenIndustryResearch}
            onRestored={(restored, archivedKind) => {
              setUserKind(archivedKind === 'briefing' ? 'morning' : archivedKind)
              selectDay(restored)
            }}
          />
        ) : (
        <>
        {kind === 'morning' && !(record && !recordRunning) && (
          <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 8 }}>
            <Button size="small" onClick={openTemplate}>
              模板设置
            </Button>
          </div>
        )}
        {record && !recordRunning ? (
          kind === 'morning' ? (
            <BriefingView
              record={record}
              generating={generating}
              busy={busy}
              canRegenerate={day === today}
              generateError={errorMessage(generate.error)}
              actionError={errorMessage(removeRecord.error)}
              onRegenerate={() => generate.mutate({ target: day, kind })}
              onOpenTemplate={openTemplate}
              onArchive={() => removeRecord.mutate({ action: 'archive', target: day })}
              onDelete={() => removeRecord.mutate({ action: 'delete', target: day })}
            />
          ) : (
            <ReportView
              record={record as ReportRecord}
              kind={kind}
              generating={generating}
              busy={busy}
              canRegenerate={canRegenerate}
              generateError={errorMessage(generate.error)}
              actionError={errorMessage(removeRecord.error)}
              onRegenerate={() => generate.mutate({ target: day, kind })}
              onArchive={() => removeRecord.mutate({ action: 'archive', target: day })}
              onDelete={() => removeRecord.mutate({ action: 'delete', target: day })}
            />
          )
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
              {day === today && !closedToday && !generating && (
                <Button type="primary" loading={generate.isPending} onClick={() => generate.mutate({ target: day, kind })}>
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
  onOpenIndustryResearch,
}: {
  /** 测试注入更短的轮询间隔；正式界面用 2 秒 */
  pollIntervalMs?: number
  /** 今天尚无终止晨报时低频检查后台任务写库结果的间隔；正式界面用 5 秒 */
  recordPollIntervalMs?: number
  onOpenTemplate?: () => void
  onOpenIndustryResearch?: (kind: string, target: string) => void
}) {
  // 与 Shell 共用 ['workspaces'] 缓存；用工作空间 id 做 key，切换时丢弃全部页面状态
  const workspaces = useQuery({
    queryKey: ['workspaces'],
    queryFn: () => api<WorkspaceList>('/api/workspaces'),
    retry: false,
  })
  const workspace = workspaces.data?.current ?? ''
  // 工作空间还没读到时先不挂载：否则读到后 key 变化会让整页重挂载，丢掉刚点开的状态
  if (workspaces.isPending) return null
  return (
    <BriefingBody
      key={workspace}
      workspace={workspace}
      pollIntervalMs={pollIntervalMs}
      recordPollIntervalMs={recordPollIntervalMs}
      onOpenTemplate={onOpenTemplate}
      onOpenIndustryResearch={onOpenIndustryResearch}
    />
  )
}
