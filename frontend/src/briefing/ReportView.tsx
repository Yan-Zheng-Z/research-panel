import type { HoldingSection, ReportRecord } from '../api/types'
import { pnlColor } from '../format'
import {
  HoldingCard,
  Highlights,
  SectionError,
  StatusBar,
  anchorId,
  bubbleValue,
  display,
  hm,
  macroEvent,
} from './BriefingView'
import { AngleCards, FocusList, MoreFold, ReviewList, SignalLine, WatchList } from './sections'

export const REPORT_RISK_NOTICE = '以上为基于公开数据的分析，不构成投资建议'

type Row = Record<string, unknown>

type Props = {
  record: ReportRecord
  /** 归档区里记录可能不带 kind，由调用方指定 */
  kind?: 'midday' | 'close'
  generating: boolean
  busy: boolean
  canRegenerate: boolean
  generateError: string | null
  actionError: string | null
  onRegenerate: () => void
  onArchive?: () => void
  onDelete?: () => void
  readOnly?: boolean
}

function rows(value: unknown): Row[] {
  return Array.isArray(value) ? (value.filter((row) => row && typeof row === 'object') as Row[]) : []
}

function pctText(value: unknown): string {
  const n = typeof value === 'number' ? value : Number(value)
  if (value == null || value === '' || !Number.isFinite(n)) return '—'
  return `${n > 0 ? '+' : ''}${n.toFixed(2)}%`
}

function yiText(value: unknown): string {
  const n = typeof value === 'number' ? value : Number(value)
  if (value == null || value === '' || !Number.isFinite(n)) return '—'
  return `${n > 0 ? '+' : ''}${n.toFixed(2)} 亿`
}

type MoreItem = { key: string; name: string; text: string; color?: string; tag?: string }

function MoreList({ title, items }: { title: string; items: MoreItem[] }) {
  if (items.length === 0) return null
  return (
    <div style={{ marginBottom: 12 }}>
      <div className="g-muted" style={{ fontSize: 12, marginBottom: 4 }}>
        {title}
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 16px', fontSize: 13 }}>
        {items.map((item) => (
          <span key={item.key}>
            {item.tag && <span className="g-muted">{item.tag} </span>}
            {item.name} <strong style={{ color: item.color }}>{item.text}</strong>
          </span>
        ))}
      </div>
    </div>
  )
}

function MoreDetails({ record }: { record: ReportRecord }) {
  const more = (record.content.more ?? {}) as Record<string, unknown>
  const industries = rows(more.industries).map((row, index) => ({
    key: `i${index}`,
    name: display(row.name),
    text: pctText(row.pct),
    color: pnlColor(Number(row.pct)),
    tag: row.side ? String(row.side) : undefined,
  }))
  const concepts = rows(more.concepts).map((row, index) => ({
    key: `c${index}`,
    name: display(row.name),
    text: pctText(row.pct),
    color: pnlColor(Number(row.pct)),
  }))
  const flows = rows(more.flows).map((row, index) => ({
    key: `f${index}`,
    name: display(row.name),
    text: yiText(row.net_yi),
    color: pnlColor(Number(row.net_yi)),
    tag: row.side ? String(row.side) : undefined,
  }))
  if (industries.length + concepts.length + flows.length === 0) return null
  return (
    <MoreFold>
      <MoreList title="行业板块" items={industries} />
      <MoreList title="概念板块" items={concepts} />
      <MoreList title="资金流" items={flows} />
    </MoreFold>
  )
}

function TomorrowMacro({ record }: { record: ReportRecord }) {
  const tomorrow = record.content.tomorrow
  const items = tomorrow?.macro ?? []
  if (!tomorrow || (items.length === 0 && !tomorrow.error)) return null
  return (
    <section data-section="tomorrow" style={{ marginBottom: 20 }}>
      <h3 style={{ margin: '0 0 8px' }}>明日重要宏观数据</h3>
      <SectionError error={tomorrow.error} />
      {items.map((item) => {
        const f = item.fields ?? {}
        return (
          <div
            key={item.source}
            id={anchorId(item.source)}
            data-testid="tomorrow-macro-row"
            style={{
              display: 'flex',
              gap: 8,
              alignItems: 'baseline',
              padding: '5px 0',
              borderTop: '1px solid rgba(127, 127, 127, 0.16)',
              fontSize: 14,
            }}
          >
            <span className="g-muted" style={{ width: 44 }}>
              {hm(f['时间'])}
            </span>
            <span style={{ flex: 1, minWidth: 0 }}>{macroEvent(item)}</span>
            <span className="g-muted" style={{ fontSize: 12 }}>
              前值 {display(f['前值'])} · 预期 {display(f['预期'])}
            </span>
          </div>
        )
      })}
    </section>
  )
}

function ReportHoldings({ record, close, moveLabel }: { record: ReportRecord; close: boolean; moveLabel: string }) {
  const blocks: HoldingSection[] = record.content.holdings ?? []
  const navUpdated = close && Boolean(record.content.nav_updated)
  return (
    <section style={{ marginBottom: 20 }}>
      <h3 data-section="holdings" style={{ margin: '0 0 8px', display: 'flex', alignItems: 'baseline', gap: 8 }}>
        我的持仓
        {navUpdated && (
          <span className="g-muted" style={{ fontSize: 12, fontWeight: 400 }}>
            净值已更新
          </span>
        )}
      </h3>
      {blocks.length === 0 && <div className="g-muted">暂无持仓数据</div>}
      {['持仓', '关注'].map((group) => {
        const grouped = blocks.filter((block) => block.group === group)
        if (grouped.length === 0) return null
        return (
          <div key={group} style={{ marginBottom: 10 }}>
            <div className="g-muted" style={{ fontSize: 12, marginBottom: 4 }}>
              {group}
            </div>
            {grouped.map((block) => (
              <div key={block.instrument.id}>
                <HoldingCard block={block} sources={record.sources} moveLabel={moveLabel} />
                {close && !navUpdated && block.quote?.kind === 'estimate' && (
                  <div className="g-muted" data-testid="estimate-note" style={{ fontSize: 12, margin: '-6px 0 10px 4px' }}>
                    分析基于估算
                  </div>
                )}
              </div>
            ))}
          </div>
        )
      })}
    </section>
  )
}

/** 午报 / 收盘复盘页；块的顺序见设计 §5.2，内容块与晨报共用 sections */
export function ReportView({
  record,
  kind,
  generating,
  busy,
  canRegenerate,
  generateError,
  actionError,
  onRegenerate,
  onArchive,
  onDelete,
  readOnly,
}: Props) {
  const resolved = kind ?? (record.kind === 'close' ? 'close' : 'midday')
  const close = resolved === 'close'
  const content = record.content
  return (
    <div data-testid="report-view" data-kind={resolved}>
      <StatusBar
        record={record}
        label={close ? '复盘' : '午报'}
        generating={generating}
        busy={busy}
        canRegenerate={canRegenerate}
        generateError={generateError}
        actionError={actionError}
        onRegenerate={onRegenerate}
        onArchive={onArchive}
        onDelete={onDelete}
        readOnly={readOnly}
      />
      <SignalLine signal={content.signal} headline={content.headline} sources={record.sources} />
      <section data-section="kpi" style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 16 }}>
        {(content.bubbles ?? []).map((item) => {
          const value = bubbleValue(item)
          if (value.text === '—') return null
          return (
            <span
              key={item.source}
              id={anchorId(item.source)}
              data-testid="kpi-bubble"
              style={{ borderRadius: 999, padding: '4px 12px', fontSize: 13, background: 'rgba(127, 127, 127, 0.12)' }}
            >
              {item.title} <strong style={{ color: value.color }}>{value.text}</strong>
            </span>
          )
        })}
      </section>
      <ReviewList review={content.review} sources={record.sources} title="回看" />
      <Highlights record={record} />
      <AngleCards angles={content.angles} sources={record.sources} />
      <FocusList focus={content.focus} sources={record.sources} />
      <ReportHoldings record={record} close={close} moveLabel={close ? '全天' : '上午'} />
      <WatchList watch={content.watch} sources={record.sources} title={close ? '明日关注' : '午后待验证'} />
      {close && <TomorrowMacro record={record} />}
      <div className="g-muted" data-testid="risk-notice" style={{ fontSize: 12, margin: '0 0 16px' }}>
        {REPORT_RISK_NOTICE}
      </div>
      <MoreDetails record={record} />
    </div>
  )
}
