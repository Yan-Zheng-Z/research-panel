import { useState } from 'react'
import { Button, Typography } from 'antd'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type { IndustryReportRow, LibraryItem, ResearchDetail, ResearchStock } from '../api/types'
import { ResearchReport } from './ResearchReport'

type Props = {
  name: string
  reports: IndustryReportRow[]
  onOpenStock?: (s: ResearchStock) => void
}

export function IndustryResearchCard({ name, reports, onOpenStock }: Props) {
  const qc = useQueryClient()
  const detail = useQuery({
    queryKey: ['industry-research', 'detail', 'industry', name],
    queryFn: () => api<ResearchDetail>(`/api/industry-research/detail?kind=industry&target=${encodeURIComponent(name)}`),
  })
  const stocks = useQuery({
    queryKey: ['industry-research', 'industry-stocks', name],
    queryFn: () => api<ResearchStock[]>(`/api/industry-research/industry-stocks?industry=${encodeURIComponent(name)}`),
  })
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const lib = detail.data?.library
  const hasPdf = reports.some((r) => r.pdf_url)

  const addLatest = async () => {
    setBusy(true)
    setMsg(null)
    try {
      const latest = reports
        .filter((r) => r.pdf_url)
        .sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0))
        .slice(0, 5)
      const existing = await api<{ items: LibraryItem[] }>('/api/library/items')
      const saved = new Set((existing.items ?? []).map((i) => i.source_url))
      let added = 0
      let skipped = 0
      for (const r of latest) {
        if (saved.has(r.pdf_url)) {
          skipped += 1
          continue
        }
        const res = await api<{ item_id: number; duplicate: boolean }>('/api/library/research', {
          method: 'POST',
          body: JSON.stringify({ pdf_url: r.pdf_url, title: r.title, date: r.date, industry: name }),
        })
        if (res?.duplicate) skipped += 1
        else added += 1
      }
      setMsg(`已加入 ${added} 篇，跳过 ${skipped} 篇（已在资料库）`)
      void qc.invalidateQueries({ queryKey: ['library-items'] })
      void qc.invalidateQueries({ queryKey: ['library-status'] })
      void qc.invalidateQueries({ queryKey: ['industry-research', 'detail', 'industry', name] })
    } catch (e) {
      setMsg(e instanceof Error && e.message ? e.message : '加入资料库失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section data-testid="industry-research-card" style={{ marginTop: 8 }}>
      <h4 style={{ margin: '0 0 6px' }}>AI 分析</h4>
      <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
        <span className="g-muted" style={{ fontSize: 12 }}>
          {lib ? `资料库已有 ${lib.items} 篇该行业资料（已索引 ${lib.ready} 篇）` : '资料库暂无该行业资料'}
        </span>
        <Button size="small" loading={busy} disabled={busy || !hasPdf} onClick={() => void addLatest()}>
          把最近 5 篇研报加入资料库
        </Button>
        {!hasPdf && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            该行业近 30 天没有可加入的研报
          </Typography.Text>
        )}
        {msg && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {msg}
          </Typography.Text>
        )}
      </div>
      <ResearchReport kind="industry" target={name} title={name} />
      {stocks.data && stocks.data.length > 0 && (
        <div style={{ marginTop: 16 }}>
          <h4 style={{ margin: '0 0 6px' }}>持仓 / 关注中属于该行业的股票</h4>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {stocks.data.map((s) =>
              onOpenStock ? (
                <Button key={s.instrument_id} size="small" onClick={() => onOpenStock(s)}>
                  {s.name}
                </Button>
              ) : (
                <span key={s.instrument_id}>{s.name}</span>
              ),
            )}
          </div>
        </div>
      )}
    </section>
  )
}
