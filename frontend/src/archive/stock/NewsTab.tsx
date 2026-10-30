import { useState } from 'react'
import { Button, Tag } from 'antd'
import { DataBlock } from '../DataBlock'
import { useBlock } from '../useBlock'
import { mdHm } from '../../format'
import type { Instrument } from '../../api/types'
import { openUrl } from './util'

type News = { title: string; content: string; published_at: string; source: string; url: string }
type Notice = { title: string; type: string; date: string; url: string }

function NewsItem({ n }: { n: News }) {
  const [open, setOpen] = useState(false)
  return (
    <div style={{ padding: '8px 0', borderBottom: '1px solid var(--ant-color-split, #f0f0f0)' }}>
      <div style={{ cursor: 'pointer' }} onClick={() => setOpen(!open)}>
        <div>{n.title}</div>
        <div className="g-muted" style={{ fontSize: 12 }}>
          {n.source || '—'} · {mdHm(n.published_at)}
        </div>
      </div>
      {open && (
        <div style={{ marginTop: 8 }}>
          <div style={{ whiteSpace: 'pre-wrap' }}>{n.content || '暂无正文'}</div>
          {n.url && (
            <Button type="link" size="small" style={{ padding: 0 }} onClick={() => openUrl(n.url)}>
              查看原文
            </Button>
          )}
        </div>
      )}
    </div>
  )
}

export function NewsTab({ instrument }: { instrument: Instrument }) {
  const news = useBlock<News[]>(instrument.id, 'news')
  const notices = useBlock<Notice[]>(instrument.id, 'notices')
  return (
    <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap' }}>
      <div style={{ flex: '1 1 360px', minWidth: 0 }}>
        <DataBlock title="新闻" block={news.block} onRetry={() => void news.refresh()}>
          {(rows) => (rows.length === 0 ? <div className="g-muted">暂无</div> : rows.map((n, i) => <NewsItem key={i} n={n} />))}
        </DataBlock>
      </div>
      <div style={{ flex: '1 1 360px', minWidth: 0 }}>
        <DataBlock title="公告" block={notices.block} onRetry={() => void notices.refresh()}>
          {(rows) =>
            rows.length === 0 ? (
              <div className="g-muted">暂无</div>
            ) : (
              rows.map((n, i) => (
                <div key={i} style={{ padding: '8px 0', display: 'flex', gap: 8, alignItems: 'baseline' }}>
                  {n.type && <Tag>{n.type}</Tag>}
                  <span style={{ flex: 1 }}>{n.title}</span>
                  <span className="g-muted" style={{ fontSize: 12 }}>{mdHm(n.date)}</span>
                  {n.url && (
                    <Button type="link" size="small" onClick={() => openUrl(n.url)}>
                      原文
                    </Button>
                  )}
                </div>
              ))
            )
          }
        </DataBlock>
      </div>
    </div>
  )
}
