import type { ReactNode } from 'react'
import { Button, Spin, Table, Typography } from 'antd'
import { useQuery } from '@tanstack/react-query'
import type { EChartsOption } from 'echarts'
import { api } from '../api/client'
import type { Block, IndustryDetailData, IndustryIndexRow, IndustryReport, ResearchStock } from '../api/types'
import { Chart } from '../charts/Chart'
import { fixed as fmt, pnlColor } from '../format'
import { BlockMeta } from '../monitor/AlertsPanel'
import { openUrl } from '../archive/stock/util'
import { SaveToLibraryButton } from '../library/SaveToLibraryButton'
import { IndustryResearchCard } from './IndustryResearchCard'

export function indexOption(rows: IndustryIndexRow[]): EChartsOption {
  return {
    grid: { left: 48, right: 16, top: 16, bottom: 28 },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: rows.map((r) => r.date) },
    yAxis: { type: 'value', scale: true },
    series: [{ type: 'line', showSymbol: false, data: rows.map((r) => r.close), lineStyle: { width: 1.5 } }],
  }
}

function Section({ title, block, children }: { title: string; block: Block<unknown>; children: ReactNode }) {
  return (
    <section style={{ marginBottom: 16 }}>
      <h4 style={{ margin: '0 0 6px' }}>
        {title} <BlockMeta block={block} />
      </h4>
      {block.status === 'error' ? (
        <Typography.Text type="warning">
          {title}暂不可用：{block.error ?? '未知错误'}
        </Typography.Text>
      ) : (
        children
      )}
    </section>
  )
}

export function IndustryDetail({ name, onBack, onOpenStock }: { name: string; onBack: () => void; onOpenStock?: (s: ResearchStock) => void }) {
  const q = useQuery({
    queryKey: ['industry-detail', name],
    queryFn: () => api<IndustryDetailData>(`/api/industry/${encodeURIComponent(name)}`),
    retry: false,
  })
  const d = q.data

  return (
    <div style={{ padding: 16, height: '100%', overflow: 'auto' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 12 }}>
        <Button size="small" onClick={onBack}>
          返回列表
        </Button>
        <h3 style={{ margin: 0 }}>{name}</h3>
      </div>
      {q.isLoading && (
        <div className="g-muted" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Spin size="small" /> 加载中…
        </div>
      )}
      {q.isError && <Typography.Text type="warning">行业详情请求失败</Typography.Text>}
      {d && (
        <>
          <Section title="指数走势" block={d.index}>
            {d.index.data && d.index.data.length > 0 ? (
              <Chart option={indexOption(d.index.data)} height={260} />
            ) : (
              <div className="g-muted">暂无指数数据</div>
            )}
          </Section>
          <Section title="当日资金与涨跌家数" block={d.flow}>
            {d.flow.data && (
              <div data-testid="industry-flow" style={{ display: 'flex', gap: 24, flexWrap: 'wrap' }}>
                <span>
                  涨跌幅 <b style={{ color: pnlColor(d.flow.data.pct) }}>{fmt(d.flow.data.pct, 2, '%')}</b>
                </span>
                <span>流入 {fmt(d.flow.data.inflow_yi)} 亿</span>
                <span>流出 {fmt(d.flow.data.outflow_yi)} 亿</span>
                <span>
                  净额 <b style={{ color: pnlColor(d.flow.data.net_yi) }}>{fmt(d.flow.data.net_yi)} 亿</b>
                </span>
              </div>
            )}
          </Section>
          <Section title="近 30 天研报" block={d.reports}>
            {!d.reports.data || d.reports.data.length === 0 ? (
              <div className="g-muted">近 30 天暂无该行业研报</div>
            ) : (
              <Table<IndustryReport>
                size="small"
                pagination={{ pageSize: 10, hideOnSinglePage: true }}
                rowKey={(r) => r.info_code || r.pdf_url || r.title + r.date}
                dataSource={d.reports.data}
                columns={[
                  { title: '日期', dataIndex: 'date', width: 110 },
                  {
                    title: '标题',
                    dataIndex: 'title',
                    render: (t: string, r) => (r.pdf_url ? <a onClick={() => openUrl(r.pdf_url)}>{t}</a> : t),
                  },
                  { title: '机构', dataIndex: 'org' },
                  { title: '评级', dataIndex: 'rating' },
                  {
                    title: '资料库',
                    key: 'library',
                    render: (_: unknown, r) =>
                      r.pdf_url ? <SaveToLibraryButton pdfUrl={r.pdf_url} title={r.title} date={r.date} industry={name} /> : null,
                  },
                ]}
              />
            )}
          </Section>
        </>
      )}
      <IndustryResearchCard name={name} reports={d?.reports.data ?? []} onOpenStock={onOpenStock} />
    </div>
  )
}
