import { useState } from 'react'
import { Alert, Button, Select, Space, Table } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api } from '../api/client'
import type { DdNavColumns, DdNavPreview, DdSubject } from '../api/types'

const err = (e: unknown, fallback: string) => (e instanceof Error && e.message ? e.message : fallback)

export function NavColumns({ subject, hasNav }: { subject: DdSubject; hasNav: boolean }) {
  const preview = useQuery({
    queryKey: ['dd', 'nav', subject.id],
    queryFn: () => api<DdNavPreview>(`/api/dd/subjects/${subject.id}/nav-preview`),
    enabled: hasNav,
    retry: false,
  })
  if (!hasNav) return null
  // 还没有净值表（404）不算错误，保持安静
  if (preview.isError) {
    if (preview.error instanceof ApiError && preview.error.status === 404) return null
    return <Alert style={{ marginTop: 12 }} type="warning" showIcon message={err(preview.error, '净值表未能识别')} />
  }
  const p = preview.data
  if (!p || p.detected != null || p.saved != null) return null
  // 换了净值表（item_id 变化）或换了对象，选择状态重新开始
  return <Picker key={`${subject.id}:${p.item_id}`} subject={subject} p={p} />
}

function Picker({ subject, p }: { subject: DdSubject; p: DdNavPreview }) {
  const qc = useQueryClient()
  const [headerRow, setHeaderRow] = useState(0)
  const [date, setDate] = useState<number | undefined>()
  const [value, setValue] = useState<number | undefined>()
  const save = useMutation({
    mutationFn: (itemId: number) =>
      api<DdNavColumns>(`/api/dd/subjects/${subject.id}/nav-columns`, {
        method: 'PUT',
        body: JSON.stringify({ item_id: itemId, header_row: headerRow, date, value }),
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['dd', 'subject', subject.id] })
      void qc.invalidateQueries({ queryKey: ['dd', 'nav', subject.id] })
    },
  })

  const header = p.rows[headerRow] ?? []
  const width = Math.max(...p.rows.map((r) => r.length), 0)
  const colOptions = Array.from({ length: width }, (_, i) => ({ value: i, label: header[i]?.trim() ? header[i] : `第 ${i + 1} 列` }))
  const rowOptions = p.rows.map((_, i) => ({ value: i, label: `第 ${i + 1} 行` }))

  return (
    <div style={{ marginTop: 16 }}>
      <h4>请指定净值表的列</h4>
      <div className="g-muted" style={{ marginBottom: 8 }}>
        没能自动识别日期和净值所在的列，请对照下面前 {p.rows.length} 行选择。
      </div>
      <div style={{ overflowX: 'auto' }}>
        <Table<{ key: number; cells: string[] }>
          size="small"
          pagination={false}
          rowKey="key"
          dataSource={p.rows.map((cells, key) => ({ key, cells }))}
          columns={[
            { title: '#', dataIndex: 'key', width: 40, render: (k: number) => k + 1 },
            ...Array.from({ length: width }, (_, i) => ({ title: `第 ${i + 1} 列`, key: i, render: (_: unknown, r: { cells: string[] }) => r.cells[i] ?? '' })),
          ]}
        />
      </div>
      <Space wrap style={{ marginTop: 8 }}>
        <Select aria-label="标题行" style={{ width: 110 }} value={headerRow} options={rowOptions} onChange={setHeaderRow} />
        <Select aria-label="日期列" placeholder="日期列" style={{ width: 150 }} value={date} options={colOptions} onChange={setDate} />
        <Select aria-label="净值列" placeholder="净值列" style={{ width: 150 }} value={value} options={colOptions} onChange={setValue} />
        <Button type="primary" loading={save.isPending} disabled={date == null || value == null} onClick={() => save.mutate(p.item_id)}>
          保存
        </Button>
      </Space>
      {save.isError && <div style={{ marginTop: 8 }}>{err(save.error, '保存失败')}</div>}
    </div>
  )
}
