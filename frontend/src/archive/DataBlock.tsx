import type { ReactNode } from 'react'
import { Button, Skeleton } from 'antd'
import type { Block } from '../api/types'
import { mdHm } from '../format'

type Props<T> = {
  block: Block<T> | undefined
  title?: string
  onRetry?: () => void
  children: (data: T) => ReactNode
}

export function DataBlock<T>({ block, title, onRetry, children }: Props<T>) {
  let body: ReactNode
  let meta: ReactNode = null
  if (!block || block.status === 'loading') {
    if (block?.data != null) {
      meta = (
        <span className="g-muted" style={{ fontSize: 12 }}>
          更新于 {mdHm(block.fetched_at)}（正在更新）
        </span>
      )
      body = children(block.data)
    } else {
      body = (
        <div>
          <Skeleton active paragraph={{ rows: 3 }} />
          <div className="g-muted">正在获取数据…</div>
        </div>
      )
    }
  } else if (block.data == null) {
    body = (
      <div>
        <div>数据暂不可用</div>
        {block.error && <div className="g-muted">{block.error}</div>}
        <div className="g-muted">上次成功：{block.last_success_at ? mdHm(block.last_success_at) : '从未成功'}</div>
        {onRetry && (
          <Button size="small" style={{ marginTop: 8 }} onClick={onRetry}>
            重试
          </Button>
        )}
      </div>
    )
  } else {
    meta = (
      <span className="g-muted" style={{ fontSize: 12 }}>
        更新于 {mdHm(block.fetched_at)}
        {block.stale && '（正在更新）'}
      </span>
    )
    body = children(block.data)
  }
  return (
    <section style={{ marginBottom: 16 }}>
      {(title || meta) && (
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginBottom: 8 }}>
          <strong>{title}</strong>
          {meta}
        </div>
      )}
      {body}
    </section>
  )
}
