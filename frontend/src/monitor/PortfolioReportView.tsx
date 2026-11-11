import type { PortfolioReportRecord } from '../api/types'
import { pnlColor } from '../format'
import { Highlights, StatusBar, anchorId, bubbleValue } from '../briefing/BriefingView'
import { AiText } from '../briefing/AiText'
import { SignalLine, WatchList } from '../briefing/sections'
import { REPORT_RISK_NOTICE } from '../briefing/ReportView'

type Props = {
  record: PortfolioReportRecord
  generating: boolean
  busy?: boolean
  canRegenerate: boolean
  generateError: string | null
  onRegenerate: () => void
}

/** 周报 / 月报：共用块（信号、要点、下期关注）+ 涨跌前后各三的持仓及原因 */
export function PortfolioReportView({ record, generating, busy = false, canRegenerate, generateError, onRegenerate }: Props) {
  const content = record.content
  const movers = content.movers ?? []
  return (
    <div data-testid="portfolio-report" data-kind={record.kind}>
      <StatusBar
        record={record}
        label={record.kind === 'weekly' ? '周报' : '月报'}
        generating={generating}
        busy={busy}
        canRegenerate={canRegenerate}
        generateError={generateError}
        actionError={null}
        onRegenerate={onRegenerate}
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
      {movers.length > 0 && (
        <section data-section="movers" style={{ marginBottom: 20 }}>
          <h3 style={{ margin: '0 0 8px' }}>本期涨跌前后持仓</h3>
          {movers.map((m) => (
            <div
              key={`${m.instrument.kind}-${m.instrument.code}`}
              data-testid="mover-row"
              style={{ padding: '6px 0', borderTop: '1px solid rgba(127, 127, 127, 0.16)', fontSize: 14 }}
            >
              <div>
                {m.instrument.name}{' '}
                <strong style={{ color: pnlColor(m.pct) }}>
                  {m.pct_text ?? `${m.pct > 0 ? '+' : ''}${(m.pct * 100).toFixed(2)}%`}
                </strong>
              </div>
              {m.reason ? (
                <div style={{ lineHeight: 1.6 }}>
                  <AiText text={m.reason.text} checks={m.reason.checks} sources={record.sources} />
                </div>
              ) : (
                m.reason_error && (
                  <div className="g-muted" style={{ fontSize: 12 }}>
                    原因暂不可用：{m.reason_error}
                  </div>
                )
              )}
            </div>
          ))}
        </section>
      )}
      <Highlights record={record} />
      <WatchList watch={content.watch} sources={record.sources} title="下期关注" />
      <div className="g-muted" data-testid="risk-notice" style={{ fontSize: 12, margin: '0 0 16px' }}>
        {REPORT_RISK_NOTICE}
      </div>
    </div>
  )
}
