import { useEffect, useState } from 'react'
import { Alert, Empty, Spin, Tag } from 'antd'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import type { DdSubject, DdSubjectDetail } from '../api/types'
import { SubjectList } from './SubjectList'
import { Materials } from './Materials'
import { NavColumns } from './NavColumns'
import { DdReportView } from './DdReportView'

const KIND_LABEL: Record<string, string> = { public: '公募基金', manager: '私募管理人', product: '私募产品' }

export function DdPage({ subjectId, onSelect }: { subjectId?: number; onSelect?: (id: number | undefined) => void }) {
  const [selected, setSelectedRaw] = useState<number | undefined>(subjectId)
  useEffect(() => setSelectedRaw(subjectId), [subjectId])
  const setSelected = (id: number | undefined) => {
    setSelectedRaw(id)
    onSelect?.(id)
  }

  const subjects = useQuery({ queryKey: ['dd', 'subjects'], queryFn: () => api<DdSubject[]>('/api/dd/subjects') })
  const detail = useQuery({
    queryKey: ['dd', 'subject', selected],
    queryFn: () => api<DdSubjectDetail>(`/api/dd/subjects/${selected}`),
    enabled: selected != null,
    retry: false,
  })
  const list = Array.isArray(subjects.data) ? subjects.data : []
  const d = detail.data

  return (
    <div style={{ display: 'flex', height: '100%', minHeight: 0 }}>
      <div style={{ width: 280, flex: 'none', borderRight: '1px solid rgba(128,128,128,.2)', overflow: 'auto', padding: 12 }}>
        {subjects.isError ? (
          <Alert type="warning" showIcon message={subjects.error instanceof Error ? subjects.error.message : '加载失败'} />
        ) : (
          <SubjectList subjects={list} selectedId={selected} onSelect={setSelected} onDeleted={(id) => id === selected && setSelected(undefined)} />
        )}
      </div>
      <div style={{ flex: 1, minWidth: 0, overflow: 'auto', padding: 16 }}>
        {selected == null ? (
          <div style={{ height: '100%', display: 'grid', placeItems: 'center' }}>
            <Empty description="请在左侧选择或新建一个尽调对象" />
          </div>
        ) : detail.isLoading ? (
          <Spin />
        ) : detail.isError || !d ? (
          <Alert type="warning" showIcon message={detail.error instanceof Error ? detail.error.message : '加载失败'} />
        ) : (
          <>
            <h3 style={{ marginTop: 0 }}>
              {d.subject.name} <Tag>{KIND_LABEL[d.subject.kind] ?? d.subject.kind}</Tag>
            </h3>
            {d.subject.benchmark && <div className="g-muted">比较指数：{d.subject.benchmark}</div>}
            {d.subject.note && <div className="g-muted">备注：{d.subject.note}</div>}
            <Materials key={d.subject.id} subject={d.subject} materials={d.materials} />
            {d.subject.kind === 'product' && <NavColumns key={`nav-${d.subject.id}`} subject={d.subject} hasNav={d.materials.some((m) => m.dd_role === 'nav')} />}
            <DdReportView key={`report-${d.subject.id}`} subjectId={d.subject.id} />
          </>
        )}
      </div>
    </div>
  )
}
