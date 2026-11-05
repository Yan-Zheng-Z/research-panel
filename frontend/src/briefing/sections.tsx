import type { ReactNode } from 'react'
import { Collapse, Tag } from 'antd'
import type { Angle, FocusItem, ReviewItem, Signal, Source, AiPiece, WatchPoint } from '../api/types'
import { mdHm } from '../format'
import { AiText } from './AiText'

/** 晨报 / 午报 / 收盘复盘共用的内容块 */

function SectionError({ error }: { error: string | null }) {
  if (!error) return null
  return <div style={{ color: '#cf1322', marginBottom: 8 }}>{error}</div>
}

const RULE = '1px solid rgba(127, 127, 127, 0.16)'

// 红涨绿跌：利好红、利空绿
const DIRECTION_COLOR: Record<string, string> = { 利好: 'red', 利空: 'green', 中性: 'default' }

// 信号标签颜色：偏暖 / 偏强偏红，偏冷 / 偏弱偏绿，其余灰
const SIGNAL_COLOR: Record<string, string> = {
  偏暖: 'red',
  隔夜偏强: 'red',
  偏冷: 'green',
  隔夜偏弱: 'green',
}

export function SignalLine({
  signal,
  headline,
  sources,
}: {
  signal: Signal | undefined
  headline: AiPiece | null | undefined
  sources: Source[]
}) {
  if (!signal && !headline) return null
  return (
    <section data-section="signal" style={{ marginBottom: 14 }}>
      {signal && (signal.label || signal.basis) && (
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          {signal.label && (
            <Tag color={SIGNAL_COLOR[signal.label] ?? 'default'} style={{ margin: 0 }}>
              {signal.label}
            </Tag>
          )}
          {signal.basis && (
            <span className="g-muted" style={{ fontSize: 13 }}>
              {signal.basis}
            </span>
          )}
        </div>
      )}
      {headline && (
        <div style={{ fontSize: 16, fontWeight: 600, lineHeight: 1.6, marginTop: 6 }}>
          <AiText text={headline.text} checks={headline.checks} sources={sources} />
        </div>
      )}
    </section>
  )
}

export function FocusList({
  focus,
  sources,
  title = '值得关注',
}: {
  focus: { items: FocusItem[]; error: string | null } | undefined
  sources: Source[]
  title?: string
}) {
  if (!focus || (focus.items.length === 0 && !focus.error)) return null
  return (
    <section data-section="focus" style={{ marginBottom: 20 }}>
      <h3 style={{ margin: '0 0 8px' }}>{title}</h3>
      {focus.items.length === 0 && <SectionError error={focus.error} />}
      {focus.items.map((item) => (
        <div key={`${item.source}-${item.title}`} data-testid="focus-item" style={{ padding: '8px 0', borderTop: RULE }}>
          <div style={{ display: 'flex', gap: 6, alignItems: 'baseline', flexWrap: 'wrap' }}>
            {item.direction && (
              <Tag color={DIRECTION_COLOR[item.direction] ?? 'default'} style={{ margin: 0 }}>
                {item.direction}
              </Tag>
            )}
            <span style={{ flex: 1, minWidth: 0, fontWeight: 500 }}>{item.title}</span>
            {item.sectors.map((sector) => (
              <Tag key={sector} style={{ margin: 0, fontSize: 12 }}>
                {sector}
              </Tag>
            ))}
            <span className="g-muted" style={{ fontSize: 12 }}>
              {mdHm(item.time)}
            </span>
          </div>
          {item.analysis && (
            <div style={{ marginTop: 4, lineHeight: 1.6 }}>
              <AiText text={item.analysis.text} checks={item.analysis.checks} sources={sources} />
            </div>
          )}
        </div>
      ))}
    </section>
  )
}

export function WatchList({
  watch,
  sources,
  title = '盘中待验证',
}: {
  watch: { items: WatchPoint[]; error: string | null } | undefined
  sources: Source[]
  title?: string
}) {
  if (!watch || (watch.items.length === 0 && !watch.error)) return null
  return (
    <section data-section="watch" style={{ marginBottom: 20 }}>
      <h3 style={{ margin: '0 0 8px' }}>{title}</h3>
      {watch.items.length === 0 && <SectionError error={watch.error} />}
      {watch.items.map((item, index) => (
        <div key={index} style={{ padding: '4px 0', lineHeight: 1.6 }}>
          <AiText text={item.text} checks={item.checks} sources={sources} />
        </div>
      ))}
    </section>
  )
}

const VERDICT_COLOR: Record<ReviewItem['verdict'], string> = {
  应验: 'success',
  未应验: 'default',
  无法判断: 'default',
}

export function ReviewList({
  review,
  sources,
  title = '回看昨日复盘',
}: {
  review: { items: ReviewItem[]; error: string | null } | undefined
  sources: Source[]
  title?: string
}) {
  if (!review || (review.items.length === 0 && !review.error)) return null
  return (
    <section data-section="review" style={{ marginBottom: 20 }}>
      <h3 style={{ margin: '0 0 8px' }}>{title}</h3>
      {review.items.length === 0 && <SectionError error={review.error} />}
      {review.items.map((item, index) => (
        <div key={index} data-testid="review-item" style={{ padding: '6px 0', borderTop: RULE }}>
          <div style={{ display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap' }}>
            <Tag color={VERDICT_COLOR[item.verdict] ?? 'default'} style={{ margin: 0 }}>
              {item.verdict}
            </Tag>
            <span className="g-muted" style={{ flex: 1, minWidth: 0 }}>{item.text.replace(/\[\d+\]/g, '').trim()}</span>
          </div>
          {item.reason && (
            <div className="g-muted" style={{ marginTop: 2, fontSize: 13, lineHeight: 1.6 }}>
              <AiText text={item.reason.text} checks={item.reason.checks} sources={sources} />
            </div>
          )}
        </div>
      ))}
    </section>
  )
}

export function AngleCards({ angles, sources }: { angles: Angle[] | undefined; sources: Source[] }) {
  if (!angles || angles.length === 0) return null
  return (
    <section data-section="angles" style={{ marginBottom: 20 }}>
      {angles.map((angle) => (
        <div
          key={angle.key}
          data-testid="angle-card"
          style={{
            padding: '10px 12px',
            marginBottom: 10,
            borderRadius: 10,
            border: '1px solid rgba(127, 127, 127, 0.2)',
          }}
        >
          <div style={{ fontWeight: 600 }}>{angle.title}</div>
          {angle.line && <div style={{ margin: '4px 0', fontSize: 14 }}>{angle.line}</div>}
          {angle.analysis && (
            <div style={{ lineHeight: 1.6 }}>
              <AiText text={angle.analysis.text} checks={angle.analysis.checks} sources={sources} />
            </div>
          )}
          {angle.error && !angle.analysis && <SectionError error={angle.error} />}
        </div>
      ))}
    </section>
  )
}

export function MoreFold({
  children,
  label = '更多',
  section = "more",
}: {
  children: ReactNode
  label?: string
  section?: string | null
}) {
  return (
    <section data-section={section ?? undefined} style={{ marginBottom: 20 }}>
      <Collapse ghost items={[{ key: 'more', label, children }]} />
    </section>
  )
}
