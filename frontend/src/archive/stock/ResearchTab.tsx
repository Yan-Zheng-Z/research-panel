import { useState } from 'react'
import { Button, Table } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import { DataBlock } from '../DataBlock'
import { useBlock } from '../useBlock'
import type { Instrument } from '../../api/types'
import { openUrl } from './util'
import { SaveToLibraryButton } from '../../library/SaveToLibraryButton'

type Report = { title: string; rating: string; org: string; date: string; pdf_url: string; industry: string }
type FileItem = { id: number; title: string; source_url: string | null }

export function ResearchTab({ instrument }: { instrument: Instrument }) {
  const id = instrument.id
  const qc = useQueryClient()
  const { block, refresh } = useBlock<Report[]>(id, 'research')
  const files = useQuery({ queryKey: ['files', id], queryFn: () => api<{ items: FileItem[] }>(`/api/instruments/${id}/files`) })
  const saved = new Set((files.data?.items ?? []).map((f) => f.source_url).filter(Boolean))
  const [errors, setErrors] = useState<Record<string, string>>({})

  const save = useMutation({
    mutationFn: (r: Report) =>
      api(`/api/archive/${id}/research/download`, {
        method: 'POST',
        body: JSON.stringify({ url: r.pdf_url, title: r.title, date: r.date }),
      }),
    onSuccess: (_d, r) => {
      setErrors((e) => ({ ...e, [r.pdf_url]: '' }))
      void qc.invalidateQueries({ queryKey: ['files', id] })
    },
    onError: (e, r) => setErrors((m) => ({ ...m, [r.pdf_url]: e instanceof ApiError ? e.message : '保存失败' })),
  })

  return (
    <DataBlock title="研报" block={block} onRetry={() => void refresh()}>
      {(rows) =>
        rows.length === 0 ? (
          <div className="g-muted">暂无</div>
        ) : (
          <Table
            size="small"
            pagination={{ pageSize: 20, hideOnSinglePage: true }}
            rowKey={(r) => r.pdf_url || r.title + r.date}
            dataSource={rows}
            columns={[
              { title: '日期', dataIndex: 'date', width: 110 },
              { title: '标题', dataIndex: 'title' },
              { title: '机构', dataIndex: 'org' },
              { title: '评级', dataIndex: 'rating' },
              {
                title: 'PDF',
                key: 'pdf',
                render: (_: unknown, r: Report) => {
                  if (!r.pdf_url) return <span className="g-muted">—</span>
                  const err = errors[r.pdf_url]
                  return (
                    <div>
                      <Button type="link" size="small" onClick={() => openUrl(r.pdf_url)}>
                        打开
                      </Button>
                      {saved.has(r.pdf_url) ? (
                        <span className="g-muted">已保存</span>
                      ) : (
                        <Button
                          size="small"
                          loading={save.isPending && save.variables?.pdf_url === r.pdf_url}
                          onClick={() => save.mutate(r)}
                        >
                          保存到资料
                        </Button>
                      )}
                      <SaveToLibraryButton pdfUrl={r.pdf_url} title={r.title} date={r.date} instrumentId={id} />
                      {err && <div style={{ color: '#cf1322', fontSize: 12 }}>{err}</div>}
                    </div>
                  )
                },
              },
            ]}
          />
        )
      }
    </DataBlock>
  )
}
