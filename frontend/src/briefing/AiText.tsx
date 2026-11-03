import { Fragment, useState, type ReactNode } from 'react'
import { Button, Modal } from 'antd'
import { SOURCE_KIND_LABEL, type NumberCheck, type Source } from '../api/types'
import { mdHm } from '../format'

type Props = {
  text: string
  checks?: NumberCheck[]
  sources: Source[]
  /** 后端 strip-unverified 生成的替换文本；提供时不再按原偏移标未核实数字 */
  strippedText?: string
  /** 自一致性复核结论；false 时整条标黄并显示理由 */
  consistent?: boolean | null
  consistencyReason?: string | null
}

type Mark =
  | { start: number; end: number; kind: 'check'; check: NumberCheck }
  | { start: number; end: number; kind: 'cite'; id: number }

/** 晨报页面里有该来源的条目时，滚动过去并高亮 2 秒；没有则返回 false（改为弹出来源卡） */
function jumpTo(id: number): boolean {
  const el = document.getElementById(`brief-src-${id}`)
  if (!el) return false
  el.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
  el.dataset.flash = 'on'
  el.style.outline = '2px solid var(--accent)'
  el.style.borderRadius = '6px'
  window.setTimeout(() => {
    el.style.outline = ''
    delete el.dataset.flash
  }, 2000)
  return true
}

function collectMarks(text: string, checks: NumberCheck[]): Mark[] {
  const marks: Mark[] = []
  for (const check of checks) {
    if (check.status !== 'unverified') continue
    if (check.start < 0 || check.end > text.length || check.start >= check.end) continue
    marks.push({ start: check.start, end: check.end, kind: 'check', check })
  }
  for (const match of text.matchAll(/\[(\d+)\]/g)) {
    if (match.index == null) continue
    marks.push({ start: match.index, end: match.index + match[0].length, kind: 'cite', id: Number(match[1]) })
  }
  return marks.sort((a, b) => a.start - b.start || a.end - b.end)
}

export function AiText({
  text,
  checks = [],
  sources,
  strippedText,
  consistent,
  consistencyReason,
}: Props) {
  const [activeId, setActiveId] = useState<number | null>(null)
  const display = strippedText ?? text
  const activeChecks = strippedText != null ? [] : checks
  const marks = collectMarks(display, activeChecks)
  const nodes: ReactNode[] = []
  let cursor = 0
  for (const mark of marks) {
    if (mark.start < cursor) continue
    if (mark.start > cursor) nodes.push(display.slice(cursor, mark.start))
    if (mark.kind === 'check') {
      nodes.push(
        <span
          key={`check-${mark.start}`}
          data-testid="unverified-number"
          title={mark.check.reason ?? '未核实数字'}
          style={{
            color: '#cf1322',
            textDecoration: 'underline',
            backgroundColor: 'rgba(207, 19, 34, 0.08)',
            borderRadius: 2,
          }}
        >
          {display.slice(mark.start, mark.end)}
        </span>,
      )
    } else {
      nodes.push(
        <sup key={`cite-${mark.start}`}>
          <button
            type="button"
            aria-label={`引用 ${mark.id}`}
            onClick={() => (jumpTo(mark.id) ? undefined : setActiveId(mark.id))}
            style={{
              border: 'none',
              background: 'none',
              padding: '0 1px',
              color: 'var(--accent)',
              cursor: 'pointer',
              fontSize: '0.72em',
              verticalAlign: 'super',
            }}
          >
            [{mark.id}]
          </button>
        </sup>,
      )
    }
    cursor = mark.end
  }
  if (cursor < display.length) nodes.push(display.slice(cursor))

  const source = activeId == null ? undefined : sources.find((item) => item.id === activeId)
  const blockStyle =
    consistent === false
      ? {
          display: 'block',
          backgroundColor: '#fffbe6',
          // 深色主题下页面文字是浅色；黄底必须配深色文字才可读
          color: '#3b2f00',
          padding: '6px 8px',
          borderRadius: 6,
        }
      : undefined

  return (
    <span
      data-testid={consistent === false ? 'highlight-inconsistent' : undefined}
      style={blockStyle}
    >
      {nodes.map((node, index) => (
        <Fragment key={index}>{node}</Fragment>
      ))}
      {consistent === false && consistencyReason && (
        <span style={{ display: 'block', color: '#8c6d1f', fontSize: 12, marginTop: 4 }}>
          复核不一致：{consistencyReason}
        </span>
      )}
      <Modal
        open={activeId != null}
        onCancel={() => setActiveId(null)}
        footer={null}
        title={activeId == null ? '来源' : `来源 ${activeId}`}
        width={460}
        destroyOnHidden
      >
        {activeId == null ? null : source ? (
          <div data-testid="source-card">
            <div className="g-muted" style={{ fontSize: 12 }}>
              {SOURCE_KIND_LABEL[source.kind] ?? source.kind}
            </div>
            <div style={{ fontWeight: 600, margin: '2px 0 4px' }}>{source.title}</div>
            <div className="g-muted" style={{ fontSize: 12, marginBottom: 8 }}>
              {mdHm(source.time)}
            </div>
            {source.fields ? (
              <table style={{ width: '100%', fontSize: 13, borderCollapse: 'collapse' }}>
                <tbody>
                  {Object.entries(source.fields).map(([key, value]) => (
                    <tr key={key}>
                      <td className="g-muted" style={{ padding: '2px 8px 2px 0', whiteSpace: 'nowrap' }}>
                        {key}
                      </td>
                      <td>{value == null || value === '' ? '—' : String(value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <div style={{ whiteSpace: 'pre-wrap', maxHeight: 200, overflow: 'auto', fontSize: 13 }}>
                {source.text}
              </div>
            )}
            {source.url && (
              <Button
                type="link"
                size="small"
                style={{ paddingLeft: 0, marginTop: 8 }}
                onClick={() => window.open(source.url as string, '_blank', 'noopener')}
              >
                打开原文
              </Button>
            )}
          </div>
        ) : (
          <div className="g-muted">来源不存在</div>
        )}
      </Modal>
    </span>
  )
}
