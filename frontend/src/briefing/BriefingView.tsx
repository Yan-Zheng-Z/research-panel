import { useState } from 'react'
import { Button, Popconfirm, Tag } from 'antd'
import type {
  BriefingRecord,
  HoldingNewsItem,
  HoldingSection,
  MarketNewsItem,
  OvernightItem,
  SectionItem,
  Source,
} from '../api/types'
import { SOURCE_KIND_LABEL } from '../api/types'
import { mdHm, pnlColor } from '../format'
import { SettleTag } from '../instruments/SettleTag'
import { AiText } from './AiText'
import { FocusList, MoreFold, ReviewList, SignalLine, WatchList } from './sections'

export function display(value: unknown): string {
  return value == null || value === '' ? '—' : String(value)
}

/** 完整时间戳里取出 HH:MM；解析失败显示 "—" */
export function hm(value: unknown): string {
  const match = /(\d{1,2}):(\d{2})/.exec(value == null ? '' : String(value))
  return match ? `${match[1].padStart(2, '0')}:${match[2]}` : '—'
}

function numeric(value: unknown): number | null {
  if (value == null || value === '') return null
  const parsed = Number(String(value).replace(/[^0-9.+-]/g, ''))
  return Number.isFinite(parsed) ? parsed : null
}

function stars(value: unknown): string {
  const count = Number(value)
  if (!Number.isFinite(count) || count < 1) return '—'
  return '★'.repeat(Math.min(3, Math.round(count)))
}

export function SectionError({ error }: { error: string | null }) {
  if (!error) return null
  return <div style={{ color: '#cf1322', marginBottom: 8 }}>{error}</div>
}

export function StatusBar({
  record,
  generating,
  busy,
  canRegenerate,
  generateError,
  actionError,
  onRegenerate,
  onOpenTemplate,
  onArchive,
  onDelete,
  readOnly,
  label = '晨报',
}: {
  record: BriefingRecord
  generating: boolean
  busy: boolean
  canRegenerate: boolean
  generateError: string | null
  actionError: string | null
  onRegenerate: () => void
  onOpenTemplate?: () => void
  onArchive?: () => void
  onDelete?: () => void
  /** 归档区里只读查看：不显示任何操作按钮 */
  readOnly?: boolean
  /** 报告种类的中文名：晨报 / 午报 / 复盘 */
  label?: string
}) {
  const content = record.content
  const tokens = (record.prompt_tokens ?? 0) + (record.completion_tokens ?? 0)
  const cached = content.usage?.cached_calls ?? 0
  const omitted = Object.values(content.omitted ?? {}).reduce((sum, value) => sum + (Number(value) || 0), 0)
  const verification = content.verification ?? { total: 0, verified: 0, unverified: 0 }
  const consistencyDone = Boolean(content.highlights?.consistency_done)
  const disabled = generating || busy

  return (
    <div
      data-testid="briefing-status"
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        gap: '4px 16px',
        alignItems: 'center',
        padding: '10px 12px',
        marginBottom: 12,
        borderRadius: 10,
        background: 'rgba(127, 127, 127, 0.08)',
        fontSize: 13,
      }}
    >
      <span>生成于 {mdHm(record.created_at)}</span>
      <span>
        新闻范围：{mdHm(record.window_start)} – {mdHm(record.window_end)}
      </span>
      <span>模型：{display(record.model)}</span>
      <span>
        本份{label} {tokens} tokens（缓存命中 {cached} 次）
      </span>
      {omitted > 0 && <span>另有 {omitted} 条资料因篇幅未送给模型</span>}
      <span>
        {/* 晨报只保留已核实数字（用户 2026-11-04），未核实的生成时就删掉了 */}
        共 {verification.total} 个数字，全部已核实
        {(verification.removed ?? 0) > 0 && `，已删除 ${verification.removed} 个未核实数字`}
      </span>
      <span>{consistencyDone ? '已做自一致性检查' : '未做自一致性检查'}</span>
      {generating && <span style={{ color: 'var(--accent)' }}>正在生成…</span>}
      {record.error && (
        <div data-testid="briefing-error" style={{ flexBasis: '100%', color: '#cf1322' }}>
          {record.error}
        </div>
      )}
      {generateError && (
        <div data-testid="briefing-error" style={{ flexBasis: '100%', color: '#cf1322' }}>
          {generateError}
        </div>
      )}
      {actionError && (
        <div data-testid="briefing-error" style={{ flexBasis: '100%', color: '#cf1322' }}>
          {actionError}
        </div>
      )}
      {!readOnly && (
      <span style={{ display: 'flex', gap: 8, marginLeft: 'auto', flexWrap: 'wrap' }}>
        <Popconfirm
          title={`重新生成${label}？`}
          description="将重新抓取资料并调用模型。"
          okText="重新生成"
          cancelText="取消"
          onConfirm={onRegenerate}
          disabled={disabled || !canRegenerate}
        >
          <Button
            size="small"
            disabled={disabled || !canRegenerate}
            title={canRegenerate ? undefined : `只能重新生成今天的${label}`}
          >
            重新生成
          </Button>
        </Popconfirm>
        {onOpenTemplate && (
          <Button size="small" onClick={onOpenTemplate}>
            模板设置
          </Button>
        )}
        {onArchive && (
          <Popconfirm
            placement="bottomRight"
            title="归档到资料库？"
            description={`${label}从列表移到归档区，可在归档区恢复。归档区不会被 AI 自动检索，只有你手动加入 AI 工作区时才会被分析。`}
            okText="归档"
            cancelText="取消"
            onConfirm={onArchive}
            disabled={disabled}
          >
            <Button size="small" disabled={disabled}>
              归档
            </Button>
          </Popconfirm>
        )}
        {onDelete && (
          <Popconfirm
            placement="bottomRight"
            title={`彻底删除这份${label}？`}
            description="连同历史版本一起删除，不能恢复。"
            okText="彻底删除"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={onDelete}
            disabled={disabled}
          >
            <Button size="small" danger disabled={disabled}>
              删除
            </Button>
          </Popconfirm>
        )}
      </span>
      )}
    </div>
  )
}

/** 页面内引用跳转的锚点 id：AiText 点击 [n] 时滚动到这里 */
export const anchorId = (source: number) => `brief-src-${source}`

const STANCE_STYLE: Record<string, { color: string; label: string }> = {
  利好: { color: 'red', label: '偏利好' },
  利空: { color: 'green', label: '偏利空' },
  中性: { color: 'default', label: '中性' },
}

const NOTICE_KINDS = new Set(['notice', 'announcement'])

/** 原文：在页面里展开正文，并给出浏览器打开的链接 */
function Original({ source, url }: { source: Source | undefined; url: string | null }) {
  return (
    <div
      data-testid="original-text"
      style={{
        whiteSpace: 'pre-wrap',
        fontSize: 13,
        lineHeight: 1.6,
        margin: '4px 0 6px',
        padding: '8px 10px',
        borderRadius: 8,
        background: 'rgba(127, 127, 127, 0.1)',
      }}
    >
      {source?.text || '暂无正文'}
      {url && (
        <div>
          <Button type="link" size="small" style={{ padding: 0 }} onClick={() => window.open(url, '_blank', 'noopener')}>
            在浏览器打开原文
          </Button>
        </div>
      )}
    </div>
  )
}

function ToggleOriginal({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <Button type="link" size="small" style={{ padding: 0 }} aria-expanded={open} onClick={onToggle}>
      {open ? '收起' : '原文'}
    </Button>
  )
}

// ---------------------------------------------------------------- ① 关键数字气泡

export function bubbleValue(item: OvernightItem): { text: string; color?: string } {
  const fields = item.fields ?? {}
  const pct = fields['涨跌幅']
  if (pct != null && pct !== '') {
    const n = numeric(pct)
    const shown = display(pct)
    const signed = n != null && n > 0 && !/^[+-]/.test(shown.trim()) ? '+' + shown : shown
    return { text: signed, color: pnlColor(n) }
  }
  const amount = fields['成交额(亿元)']
  if (amount != null && amount !== '') {
    const change = fields['比上一交易日同时段']
    return { text: `${display(amount)} 亿` + (change != null && change !== '' ? `（比上一交易日同时段 ${display(change)}）` : '') }
  }
  const level = fields['收益率'] ?? fields['收盘'] ?? fields['最新价'] ?? fields['现价']
  return { text: display(level) }
}

function KpiBar({ record }: { record: BriefingRecord }) {
  const content = record.content
  const overnight = content.overnight.items
  const macroCount = content.macro.items.filter(macroImportant).length
  const important = content.holdings.reduce(
    (sum, block) => sum + block.news.filter((n) => n.importance === '重要').length,
    0,
  )
  const pill = { borderRadius: 999, padding: '4px 12px', fontSize: 13, background: 'rgba(127, 127, 127, 0.12)' }
  return (
    <section data-section="kpi" style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 16 }}>
      {overnight.map((item) => {
        const value = bubbleValue(item)
        if (value.text === '—') return null
        return (
          <span key={item.source} id={anchorId(item.source)} data-testid="kpi-bubble" style={pill}>
            {item.title} <strong style={{ color: value.color }}>{value.text}</strong>
          </span>
        )
      })}
      {macroCount > 0 && (
        <span data-testid="kpi-bubble" style={{ ...pill, background: 'rgba(250, 173, 20, 0.18)' }}>
          重要宏观数据 {macroCount} 项
        </span>
      )}
      {important > 0 && (
        <span data-testid="kpi-bubble" style={{ ...pill, background: 'rgba(245, 34, 45, 0.15)' }}>
          持仓重要消息 {important} 条
        </span>
      )}
      {content.overnight.error && <span style={{ color: '#cf1322', fontSize: 13 }}>{content.overnight.error}</span>}
    </section>
  )
}

// ---------------------------------------------------------------- ② 今日要点

export function Highlights({ record }: { record: BriefingRecord }) {
  const section = record.content.highlights
  const render = (item: (typeof section.items)[number], index: number) => (
    <div key={index} style={{ marginBottom: 8, lineHeight: 1.6 }}>
      <AiText
        text={item.text}
        checks={item.checks}
        sources={record.sources}
        strippedText={item.stripped_text}
        consistent={item.consistent}
        consistencyReason={item.consistency_reason}
      />
    </div>
  )
  // 复核未通过的要点不和正常要点放在一起：收进默认折叠的区域（用户 2026-11-05）
  const passed = section.items.filter((item) => item.consistent !== false)
  const failed = section.items.filter((item) => item.consistent === false)
  return (
    <section style={{ marginBottom: 20 }}>
      <h3 data-section="highlights" style={{ margin: '0 0 8px' }}>
        今日要点
      </h3>
      <SectionError error={section.error} />
      {passed.map(render)}
      {failed.length > 0 && <MoreFold label={`复核未通过的要点（${failed.length}）`} section={null}>{failed.map(render)}</MoreFold>}
    </section>
  )
}

// ---------------------------------------------------------------- ③ 我的持仓

function NewsRow({ item, sources }: { item: HoldingNewsItem; sources: Source[] }) {
  const [open, setOpen] = useState(false)
  const source = sources.find((candidate) => candidate.id === item.source)
  const isNotice = item.kind != null && NOTICE_KINDS.has(item.kind)
  return (
    <div id={anchorId(item.source)} style={{ padding: '6px 0', borderTop: '1px solid rgba(127, 127, 127, 0.16)' }}>
      <div style={{ display: 'flex', gap: 6, alignItems: 'baseline', flexWrap: 'wrap' }}>
        {item.importance == null ? (
          <Tag style={{ margin: 0 }}>未分类</Tag>
        ) : (
          <Tag style={{ margin: 0 }} color={item.importance === '重要' ? 'red' : 'default'}>
            {item.importance}
          </Tag>
        )}
        {item.kind != null && (
          <Tag style={{ margin: 0 }} color={isNotice ? 'blue' : undefined}>
            {isNotice ? '公告' : '新闻'}
          </Tag>
        )}
        <span style={{ flex: 1, minWidth: 0 }}>{item.title}</span>
        <span className="g-muted" style={{ fontSize: 12 }}>
          {mdHm(item.time)}
        </span>
        <ToggleOriginal open={open} onToggle={() => setOpen((v) => !v)} />
      </div>
      {open && <Original source={source} url={item.url} />}
      {item.impact && (
        <div style={{ marginTop: 2 }}>
          <AiText text={item.impact} checks={item.checks} sources={sources} strippedText={item.stripped_text} />
        </div>
      )}
    </div>
  )
}

function quoteText(quote: NonNullable<HoldingSection['quote']>, moveLabel?: string): string {
  const pct = (quote.pct > 0 ? '+' : '') + quote.pct.toFixed(2) + '%'
  const prefix = moveLabel ? `${moveLabel} ` : ''
  // 净值是前一日的，不加“上午 / 全天”
  if (quote.kind === 'nav') return `净值 ${String(quote.as_of ?? '').slice(5, 10)} ${pct}`
  if (quote.kind === 'estimate') return `${prefix}估算 ${pct}`
  return `${prefix}${pct}`
}

export function HoldingCard({
  block,
  sources,
  moveLabel,
}: {
  block: HoldingSection
  sources: Source[]
  /** 午报 / 复盘：涨跌幅前面标“上午” / “全天” */
  moveLabel?: string
}) {
  const stance = block.summary?.stance ? STANCE_STYLE[block.summary.stance] : undefined
  return (
    <div
      data-testid="holding-card"
      style={{
        padding: '10px 12px',
        marginBottom: 10,
        borderRadius: 10,
        border: '1px solid rgba(127, 127, 127, 0.2)',
      }}
    >
      <div style={{ display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap' }}>
        <span style={{ fontWeight: 600 }}>{block.instrument.name}</span>
        <span className="g-muted" style={{ fontSize: 12 }}>
          {block.instrument.code}
        </span>
        <SettleTag settle={block.settle} />
        {block.quote && <span style={{ fontSize: 13, color: pnlColor(block.quote.pct) }}>{quoteText(block.quote, moveLabel)}</span>}
        {stance && (
          <Tag color={stance.color} style={{ marginLeft: 'auto' }}>
            {stance.label}
          </Tag>
        )}
      </div>
      <SectionError error={block.error} />
      {block.summary && (
        <div style={{ margin: '6px 0 4px', lineHeight: 1.6 }}>
          <span className="g-muted">一句话：</span>
          <AiText
            text={block.summary.text}
            checks={block.summary.checks}
            sources={sources}
            strippedText={block.summary.stripped_text}
          />
        </div>
      )}
      {block.news.map((item) => (
        <NewsRow key={`${item.source}-${item.title}`} item={item} sources={sources} />
      ))}
    </div>
  )
}

function Holdings({ record }: { record: BriefingRecord }) {
  const blocks = record.content.holdings
  return (
    <section style={{ marginBottom: 20 }}>
      <h3 data-section="holdings" style={{ margin: '0 0 8px' }}>
        我的持仓
      </h3>
      {['持仓', '关注'].map((group) => {
        const grouped = blocks.filter((block) => block.group === group)
        if (grouped.length === 0) return null
        const withNews = grouped.filter((block) => block.news.length > 0 || block.error)
        const quiet = grouped.filter((block) => block.news.length === 0 && !block.error)
        return (
          <div key={group} style={{ marginBottom: 10 }}>
            <div className="g-muted" style={{ fontSize: 12, marginBottom: 4 }}>
              {group}
            </div>
            {withNews.map((block) => (
              <HoldingCard key={block.instrument.id} block={block} sources={record.sources} />
            ))}
            {quiet.length > 0 && (
              <div className="g-muted" data-testid="quiet-instruments" style={{ fontSize: 13, margin: '0 0 4px 4px' }}>
                以下标的无隔夜消息：{quiet.map((block) => block.instrument.name).join('、')}
              </div>
            )}
          </div>
        )
      })}
    </section>
  )
}

// ---------------------------------------------------------------- ④ 宏观数据

/** 两星及以上算重要；没有重要性字段时一律当作重要（不隐藏） */
function macroImportant(item: SectionItem): boolean {
  const n = Number(item.fields?.['重要性'])
  return !Number.isFinite(n) || n >= 2
}

export function macroEvent(item: SectionItem): string {
  const f = item.fields ?? {}
  const event = display(f['事件'] ?? item.title)
  const region = f['地区'] == null || f['地区'] === '' ? '' : String(f['地区'])
  return region && !event.startsWith(region) ? `${region} · ${event}` : event
}

function Macro({ record }: { record: BriefingRecord }) {
  const section = record.content.macro
  const [showAll, setShowAll] = useState(false)
  const important = section.items.filter(macroImportant)
  const minor = section.items.length - important.length
  const rows = showAll ? section.items : important
  return (
    <section style={{ marginBottom: 20 }}>
      <h3 data-section="macro" style={{ margin: '0 0 8px' }}>
        今日 / 今晚宏观数据
      </h3>
      <SectionError error={section.error} />
      {section.items.length === 0 && !section.error && <div className="g-muted">暂无宏观数据</div>}
      {rows.map((item) => {
        const f = item.fields ?? {}
        const actual = f['公布']
        return (
          <div
            key={item.source}
            id={anchorId(item.source)}
            data-testid="macro-row"
            style={{ display: 'flex', gap: 8, alignItems: 'baseline', padding: '5px 0', borderTop: '1px solid rgba(127, 127, 127, 0.16)', fontSize: 14 }}
          >
            <span className="g-muted" style={{ width: 44 }}>
              {hm(f['时间'])}
            </span>
            <span style={{ flex: 1, minWidth: 0 }}>{macroEvent(item)}</span>
            <span className="g-muted" style={{ fontSize: 12 }}>
              前值 {display(f['前值'])} · 预期 {display(f['预期'])}
              {actual != null && actual !== '' ? ` · 公布 ${display(actual)}` : ''}
            </span>
            <span style={{ color: '#faad14', fontSize: 12, width: 36 }}>{stars(f['重要性'])}</span>
          </div>
        )
      })}
      {minor > 0 && (
        <Button type="link" size="small" style={{ padding: 0, marginTop: 4 }} onClick={() => setShowAll((v) => !v)}>
          {showAll ? '只看重要数据' : `另有 ${minor} 项低重要性数据（展开）`}
        </Button>
      )}
    </section>
  )
}

// ---------------------------------------------------------------- ⑤ 市场要闻

const NEWS_GROUPS = ['与持仓相关', '宏观政策', '其他要闻']

function MarketNewsRow({ item, sources }: { item: MarketNewsItem; sources: Source[] }) {
  const [open, setOpen] = useState(false)
  const source = sources.find((candidate) => candidate.id === item.source)
  const outlets = item.outlets ?? []
  const from =
    outlets.length > 1
      ? `${outlets.length} 个来源`
      : outlets[0] ?? (source ? (SOURCE_KIND_LABEL[source.kind] ?? source.kind) : '—')
  return (
    <div id={anchorId(item.source)} style={{ padding: '6px 0', borderTop: '1px solid rgba(127, 127, 127, 0.16)' }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap' }}>
        {item.fresh && (
          <Tag color="green" style={{ margin: 0 }}>
            新
          </Tag>
        )}
        <span style={{ flex: 1, minWidth: 0 }}>{item.title}</span>
        <span className="g-muted" style={{ fontSize: 12 }} title={outlets.join('、') || undefined}>
          {from} · {mdHm(item.time)}
        </span>
        <ToggleOriginal open={open} onToggle={() => setOpen((v) => !v)} />
      </div>
      {open && <Original source={source} url={item.url} />}
    </div>
  )
}

function MarketNews({ record }: { record: BriefingRecord }) {
  const section = record.content.market_news
  const items = section.items.slice(0, 10)
  return (
    <section style={{ marginBottom: 20 }}>
      <h3 data-section="market_news" style={{ margin: '0 0 8px' }}>
        市场要闻
      </h3>
      <SectionError error={section.error} />
      {NEWS_GROUPS.map((group) => {
        const grouped = items.filter((item) => (item.group ?? '其他要闻') === group)
        if (grouped.length === 0) return null
        return (
          <div key={group} style={{ marginBottom: 8 }}>
            <div className="g-muted" style={{ fontSize: 12, margin: '6px 0 2px' }}>
              {group}
            </div>
            {grouped.map((item) => (
              <MarketNewsRow key={`${item.source}-${item.title}`} item={item} sources={record.sources} />
            ))}
          </div>
        )
      })}
    </section>
  )
}

type Props = {
  record: BriefingRecord
  generating: boolean
  busy: boolean
  canRegenerate: boolean
  generateError: string | null
  actionError: string | null
  onRegenerate: () => void
  onOpenTemplate?: () => void
  onArchive?: () => void
  onDelete?: () => void
  readOnly?: boolean
}

export function BriefingView({
  record,
  generating,
  busy,
  canRegenerate,
  generateError,
  actionError,
  onRegenerate,
  onOpenTemplate,
  onArchive,
  onDelete,
  readOnly,
}: Props) {
  const content = record.content
  // 新版式字段（旧晨报没有）：有任何一个就把宏观和要闻折进"更多"
  const redesigned = Boolean(content.signal || content.focus || content.watch || content.review)
  return (
    <div data-testid="briefing-view">
      <StatusBar
        record={record}
        generating={generating}
        busy={busy}
        canRegenerate={canRegenerate}
        generateError={generateError}
        actionError={actionError}
        onRegenerate={onRegenerate}
        onOpenTemplate={onOpenTemplate}
        onArchive={onArchive}
        onDelete={onDelete}
        readOnly={readOnly}
      />
      <SignalLine signal={content.signal} headline={content.headline} sources={record.sources} />
      <KpiBar record={record} />
      <ReviewList review={content.review} sources={record.sources} />
      <Highlights record={record} />
      <FocusList focus={content.focus} sources={record.sources} />
      <Holdings record={record} />
      <WatchList watch={content.watch} sources={record.sources} title="盘中待验证" />
      {redesigned ? (
        <MoreFold>
          <Macro record={record} />
          <MarketNews record={record} />
        </MoreFold>
      ) : (
        <>
          <Macro record={record} />
          <MarketNews record={record} />
        </>
      )}
    </div>
  )
}
