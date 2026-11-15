import { useState } from 'react'
import { Spin, Table, Typography } from 'antd'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import type { Block, IndustryRow, ResearchStock } from '../api/types'
import { fixed as fmt, pnlColor } from '../format'
import { BlockMeta } from '../monitor/AlertsPanel'
import { IndustryDetail } from './IndustryDetail'

const sorter = (k: 'pct' | 'net_inflow_yi') => (a: IndustryRow, b: IndustryRow) =>
  (a[k] ?? -Infinity) - (b[k] ?? -Infinity)

/** 行业模块：列表 → 详情 */
export function IndustryPage({ initialName, onOpenStock }: { initialName?: string | null; onOpenStock?: (s: ResearchStock) => void }) {
  const [selected, setSelected] = useState<string | null>(initialName ?? null)
  const query = useQuery({
    queryKey: ['industry-list'],
    queryFn: () => api<Block<IndustryRow[]>>('/api/industry'),
    retry: false,
  })

  if (selected) return <IndustryDetail name={selected} onBack={() => setSelected(null)} onOpenStock={onOpenStock} />

  const block = query.data
  return (
    <div style={{ padding: 16, height: '100%', overflow: 'auto' }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 12, marginBottom: 8 }}>
        <h3 style={{ margin: 0 }}>行业</h3>
        <BlockMeta block={block} />
        <span className="g-muted" style={{ fontSize: 12, marginLeft: 'auto' }}>
          AI 行业分析将在第 5 阶段提供
        </span>
      </div>
      {query.isLoading && (
        <div className="g-muted" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Spin size="small" /> 加载中…
        </div>
      )}
      {(query.isError || block?.status === 'error') && (
        <div>
          {/* 红色表示上涨，错误提示用警示色 */}
          <Typography.Text type="warning">行业数据暂不可用：{block?.error ?? '请求失败'}</Typography.Text>{' '}
          <a onClick={() => void query.refetch()}>重试</a>
        </div>
      )}
      {block?.status === 'ok' && block.data && block.data.length === 0 && <div className="g-muted">暂无行业数据</div>}
      {block?.status === 'ok' && block.data && block.data.length > 0 && (
        <Table<IndustryRow>
          size="small"
          rowKey="name"
          pagination={false}
          dataSource={block.data}
          onRow={(r) => ({ onClick: () => setSelected(r.name), style: { cursor: 'pointer' } })}
          columns={[
            { title: '行业', dataIndex: 'name' },
            {
              title: '涨跌幅',
              dataIndex: 'pct',
              sorter: sorter('pct'),
              defaultSortOrder: 'descend',
              render: (v: number | null) => <span style={{ color: pnlColor(v) }}>{fmt(v, 2, '%')}</span>,
            },
            {
              title: '净流入(亿)',
              dataIndex: 'net_inflow_yi',
              sorter: sorter('net_inflow_yi'),
              render: (v: number | null) => <span style={{ color: pnlColor(v) }}>{fmt(v)}</span>,
            },
            { title: '成交额(亿)', dataIndex: 'amount_yi', render: (v: number | null) => fmt(v) },
            {
              title: '涨/跌家数',
              key: 'breadth',
              render: (_: unknown, r: IndustryRow) => (
                <span>
                  <span style={{ color: '#cf1322' }}>{r.up ?? '—'}</span> /{' '}
                  <span style={{ color: '#389e0d' }}>{r.down ?? '—'}</span>
                </span>
              ),
            },
            {
              title: '领涨股',
              key: 'leader',
              render: (_: unknown, r: IndustryRow) => (
                <span>
                  {r.leader ?? '—'} <span style={{ color: pnlColor(r.leader_pct) }}>{fmt(r.leader_pct, 2, '%')}</span>
                </span>
              ),
            },
          ]}
        />
      )}
    </div>
  )
}
