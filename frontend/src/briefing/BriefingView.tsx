import { useState } from 'react'
import { Button, Popconfirm, Table, Tag, type TableColumnsType } from 'antd'
import type {
  BriefingRecord,
  HoldingNewsItem,
  HoldingSection,
  MacroItem,
  MarketNewsItem,
  OvernightItem,
  Source,
} from '../api/types'
import { SOURCE_KIND_LABEL } from '../api/types'
import { mdHm, pnlColor } from '../format'
import { AiText } from './AiText'

function display(value: unknown): string {
  return value == null || value === '' ? '—' : String(value)
}

/** 完整时间戳里取出 HH:MM；解析失败显示 "—" */
function hm(value: unknown): string {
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

function SourceLink({ url }: { url: string | null }) {
  if (!url) return null
  return (
    <Button type="link" size="small" style={{ padding: 0 }} onClick={() => window.open(url, '_blank', 'noopener')}>
      原文
    </Button>
  )
}

function SectionError({ error }: { error: string | null }) {
  if (!error) return null
  return <div style={{ color: '#cf1322', marginBottom: 8 }}>{error}</div>
}

function StatusBar({
  record,
  generating,
  busy,
  canRegenerate,
  generateError,
  actionError,
  onRegenerate,
  onStrip,
  onRestore,
  onOpenTemplate,
}: {
  record: BriefingRecord
  generating: boolean
  busy: boolean
  canRegenerate: boolean
  generateError: string | null
  actionError: string | null
  onRegenerate: () => void
  onStrip: () => void
  onRestore: () => void
  onOpenTemplate?: () => void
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
        本份晨报 {tokens} tokens（缓存命中 {cached} 次）
      </span>
      {omitted > 0 && <span>另有 {omitted} 条资料因篇幅未送给模型</span>}
      <span>
        共 {verification.total} 个数字，已核实 {verification.verified} 个，未核实 {verification.unverified} 个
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
      <span style={{ display: 'flex', gap: 8, marginLeft: 'auto' }}>
        <Popconfirm
          title="重新生成晨报？"
          description="将重新抓取资料并调用模型。"
          okText="重新生成"
          cancelText="取消"
          onConfirm={onRegenerate}
          disabled={disabled || !canRegenerate}
        >
          <Button
            size="small"
            disabled={disabled || !canRegenerate}
            title={canRegenerate ? undefined : '只能重新生成今天的晨报'}
          >
            重新生成
          </Button>
        </Popconfirm>
        <Button size="small" disabled={disabled} onClick={onStrip}>
          删除所有未核实数字
        </Button>
        <Button size="small" disabled={disabled} onClick={onRestore}>
          恢复原文
        </Button>
        <Button size="small" onClick={onOpenTemplate}>
          模板设置
        </Button>
      </span>
    </div>
  )
}

function NewsRow({ item, sources }: { item: HoldingNewsItem; sources: Source[] }) {
  return (
    <div style={{ padding: '6px 0', borderBottom: '1px solid rgba(127, 127, 127, 0.16)' }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
        {item.importance == null ? (
          <Tag>未分类</Tag>
        ) : (
          <Tag color={item.importance === '重要' ? 'red' : 'default'}>{item.importance}</Tag>
        )}
        {item.url ? (
          <a
            href={item.url}
            style={{ flex: 1, minWidth: 0 }}
            onClick={(event) => {
              event.preventDefault()
              window.open(item.url as string, '_blank', 'noopener')
            }}
          >
            {item.title}
          </a>
        ) : (
          <span style={{ flex: 1, minWidth: 0 }}>{item.title}</span>
        )}
        <span className="g-muted" style={{ fontSize: 12 }}>
          {mdHm(item.time)}
        </span>
      </div>
      {item.impact && (
        <div style={{ marginTop: 2 }}>
          <AiText
            text={item.impact}
            checks={item.checks}
            sources={sources}
            strippedText={item.stripped_text}
          />
        </div>
      )}
    </div>
  )
}

function InstrumentBlock({ block, sources }: { block: HoldingSection; sources: Source[] }) {
  return (
    <div style={{ marginBottom: 12 }}>
      <div style={{ fontWeight: 600, marginBottom: 2 }}>
        {block.instrument.name}
        <span className="g-muted" style={{ fontWeight: 400, fontSize: 12, marginLeft: 6 }}>
          {block.instrument.code}
        </span>
      </div>
      <SectionError error={block.error} />
      {block.news.length === 0 ? (
        <div className="g-muted" style={{ fontSize: 13 }}>
          无新闻
        </div>
      ) : (
        block.news.map((item) => <NewsRow key={`${item.source}-${item.title}`} item={item} sources={sources} />)
      )}
    </div>
  )
}

function Highlights({ record }: { record: BriefingRecord }) {
  const section = record.content.highlights
  return (
    <section style={{ marginBottom: 20 }}>
      <h3 data-section="highlights" style={{ margin: '0 0 8px' }}>
        今日要点
      </h3>
      <SectionError error={section.error} />
      {section.items.map((item, index) => (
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
      ))}
    </section>
  )
}

function Holdings({ record }: { record: BriefingRecord }) {
  const blocks = record.content.holdings
  return (
    <section style={{ marginBottom: 20 }}>
      <h3 data-section="holdings" style={{ margin: '0 0 8px' }}>
        我的持仓 · 隔夜相关新闻
      </h3>
      {['持仓', '关注'].map((group) => {
        const grouped = blocks.filter((block) => block.group === group)
        if (grouped.length === 0) return null
        return (
          <div key={group} style={{ marginBottom: 10 }}>
            <div style={{ fontWeight: 600, color: 'var(--ink-2)', marginBottom: 4 }}>{group}</div>
            {grouped.map((block) => (
              <InstrumentBlock key={block.instrument.id} block={block} sources={record.sources} />
            ))}
          </div>
        )
      })}
    </section>
  )
}

function Macro({ record }: { record: BriefingRecord }) {
  const section = record.content.macro
  const columns: TableColumnsType<MacroItem> = [
    { title: '时间', key: 'time', width: 72, render: (_, item) => hm(item.fields?.['时间']) },
    { title: '地区', key: 'region', width: 80, render: (_, item) => display(item.fields?.['地区']) },
    { title: '事件', key: 'event', render: (_, item) => display(item.fields?.['事件']) },
    { title: '公布', key: 'actual', width: 80, render: (_, item) => display(item.fields?.['公布']) },
    { title: '预期', key: 'forecast', width: 80, render: (_, item) => display(item.fields?.['预期']) },
    { title: '前值', key: 'previous', width: 80, render: (_, item) => display(item.fields?.['前值']) },
    {
      title: '重要性',
      key: 'importance',
      width: 90,
      render: (_, item) => (
        <span style={{ color: '#faad14' }}>{stars(item.fields?.['重要性'])}</span>
      ),
    },
  ]
  return (
    <section style={{ marginBottom: 20 }}>
      <h3 data-section="macro" style={{ margin: '0 0 8px' }}>
        今日 / 今晚宏观数据日历
      </h3>
      <SectionError error={section.error} />
      {section.items.length > 0 && (
        <Table<MacroItem>
          rowKey={(item) => item.source}
          columns={columns}
          dataSource={section.items}
          pagination={false}
          size="small"
        />
      )}
    </section>
  )
}

function OvernightCard({ item }: { item: OvernightItem }) {
  const fields = item.fields ?? {}
  const isBond = '收益率' in fields
  const price = isBond ? fields['收益率'] : (fields['收盘'] ?? fields['最新价'] ?? fields['现价'])
  const change = fields['涨跌'] ?? fields['变化']
  const pct = fields['涨跌幅']
  const color = pnlColor(numeric(change) ?? numeric(pct))
  return (
    <div
      style={{
        minWidth: 170,
        padding: 10,
        borderRadius: 10,
        border: '1px solid rgba(127, 127, 127, 0.2)',
        background: 'rgba(255, 255, 255, 0.18)',
      }}
    >
      <div style={{ fontWeight: 600, marginBottom: 4 }}>{item.title}</div>
      <div style={{ fontSize: 13 }}>
        {isBond ? '收益率' : '价格'}：<strong>{display(price)}</strong>
      </div>
      <div style={{ fontSize: 13, color }}>
        涨跌：{display(change)}
        {pct != null && pct !== '' && <span>（{display(pct)}）</span>}
      </div>
      <SourceLink url={item.url} />
    </div>
  )
}

function Overnight({ record }: { record: BriefingRecord }) {
  const section = record.content.overnight
  return (
    <section style={{ marginBottom: 20 }}>
      <h3 data-section="overnight" style={{ margin: '0 0 8px' }}>
        隔夜市场
      </h3>
      <SectionError error={section.error} />
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10 }}>
        {section.items.map((item) => (
          <OvernightCard key={item.source} item={item} />
        ))}
      </div>
    </section>
  )
}

function MarketNewsRow({ item, sources }: { item: MarketNewsItem; sources: Source[] }) {
  const [open, setOpen] = useState(false)
  const source = sources.find((candidate) => candidate.id === item.source)
  const label = source ? (SOURCE_KIND_LABEL[source.kind] ?? source.kind) : '—'
  return (
    <div style={{ padding: '6px 0', borderBottom: '1px solid rgba(127, 127, 127, 0.16)' }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
        <span
          role="button"
          tabIndex={0}
          aria-expanded={open}
          style={{ flex: 1, minWidth: 0, cursor: 'pointer' }}
          onClick={() => setOpen((value) => !value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault()
              setOpen((value) => !value)
            }
          }}
        >
          {item.title}
        </span>
        <span className="g-muted" style={{ fontSize: 12 }}>
          来源：{label}
        </span>
        <span className="g-muted" style={{ fontSize: 12 }}>
          {mdHm(item.time)}
        </span>
        <SourceLink url={item.url} />
      </div>
      {open && (
        <div style={{ marginTop: 6, whiteSpace: 'pre-wrap', fontSize: 13 }}>
          {source?.text || '暂无正文'}
        </div>
      )}
    </div>
  )
}

function MarketNews({ record }: { record: BriefingRecord }) {
  const section = record.content.market_news
  return (
    <section style={{ marginBottom: 20 }}>
      <h3 data-section="market_news" style={{ margin: '0 0 8px' }}>
        市场要闻
      </h3>
      <SectionError error={section.error} />
      {section.items.slice(0, 10).map((item) => (
        <MarketNewsRow key={`${item.source}-${item.title}`} item={item} sources={record.sources} />
      ))}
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
  onStrip: () => void
  onRestore: () => void
  onOpenTemplate?: () => void
}

export function BriefingView({
  record,
  generating,
  busy,
  canRegenerate,
  generateError,
  actionError,
  onRegenerate,
  onStrip,
  onRestore,
  onOpenTemplate,
}: Props) {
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
        onStrip={onStrip}
        onRestore={onRestore}
        onOpenTemplate={onOpenTemplate}
      />
      <Highlights record={record} />
      <Holdings record={record} />
      <Macro record={record} />
      <Overnight record={record} />
      <MarketNews record={record} />
    </div>
  )
}
