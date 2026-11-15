import { useState, type ReactNode } from 'react'
import { Button, Input, Modal, Select, Space, message } from 'antd'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type { DdSubject } from '../api/types'

export const BENCHMARKS = ['沪深300', '中证500', '中证1000', '中证全指']
const err = (e: unknown, fallback: string) => (e instanceof Error && e.message ? e.message : fallback)

type Props = {
  subjects: DdSubject[]
  selectedId?: number
  onSelect: (id: number) => void
  onDeleted?: (id: number) => void
}

type Form = { kind: 'manager' | 'product'; parentId: number | null; name: string; benchmark: string; note: string }

export function SubjectList({ subjects, selectedId, onSelect, onDeleted }: Props) {
  const qc = useQueryClient()
  const [form, setForm] = useState<Form | null>(null)

  const create = useMutation({
    mutationFn: (f: Form) =>
      api<DdSubject>('/api/dd/subjects', {
        method: 'POST',
        body: JSON.stringify({
          kind: f.kind,
          name: f.name.trim(),
          ...(f.kind === 'product' ? { parent_id: f.parentId, benchmark: f.benchmark } : {}),
          ...(f.note.trim() ? { note: f.note.trim() } : {}),
        }),
      }),
    onSuccess: (s) => {
      setForm(null)
      void qc.invalidateQueries({ queryKey: ['dd', 'subjects'] })
      onSelect(s.id)
    },
    onError: (e) => void message.warning(err(e, '创建失败')),
  })

  const remove = async (s: DdSubject) => {
    try {
      await api(`/api/dd/subjects/${s.id}`, { method: 'DELETE' })
      void qc.invalidateQueries({ queryKey: ['dd', 'subjects'] })
      onDeleted?.(s.id)
    } catch (e) {
      void message.warning(err(e, '删除失败'))
    }
  }
  const confirmDelete = (s: DdSubject) =>
    Modal.confirm({
      title: `确定删除“${s.name}”？`,
      content: '该对象的报告会一并删除，已上传的资料仍保留在资料库。',
      okText: '确定删除',
      cancelText: '取消',
      onOk: () => remove(s),
    })

  const publics = subjects.filter((s) => s.kind === 'public')
  const managers = subjects.filter((s) => s.kind === 'manager')
  const productsOf = (id: number) => subjects.filter((s) => s.kind === 'product' && s.parent_id === id)

  const row = (s: DdSubject, indent: boolean, extra?: ReactNode) => (
    <div
      key={s.id}
      style={{ paddingLeft: indent ? 16 : 0, marginBottom: 6, background: s.id === selectedId ? 'rgba(22,119,255,.12)' : undefined, borderRadius: 6 }}
    >
      <div onClick={() => onSelect(s.id)} style={{ padding: '4px 6px', cursor: 'pointer' }}>
        <div>{s.name}</div>
        <div className="g-muted" style={{ fontSize: 12 }}>
          {s.last_report_at ? `最近报告 ${s.last_report_at.slice(0, 16).replace('T', ' ')}` : '尚未生成'}
        </div>
      </div>
      <Space size={4} style={{ padding: '0 6px 4px' }}>
        {extra}
        <Button size="small" type="link" aria-label={`删除 ${s.name}`} onClick={() => confirmDelete(s)}>
          删除
        </Button>
      </Space>
    </div>
  )

  return (
    <div>
      <h4>公募基金</h4>
      {publics.length === 0 && <div className="g-muted">还没有。到档案页的基金里发起尽调</div>}
      {publics.map((s) => row(s, false))}
      <h4 style={{ marginTop: 16 }}>私募</h4>
      <Button size="small" onClick={() => setForm({ kind: 'manager', parentId: null, name: '', benchmark: BENCHMARKS[0], note: '' })}>
        新建私募管理人
      </Button>
      <div style={{ marginTop: 8 }}>
        {managers.map((m) => (
          <div key={m.id}>
            {row(
              m,
              false,
              <Button size="small" type="link" aria-label={`添加产品 ${m.name}`} onClick={() => setForm({ kind: 'product', parentId: m.id, name: '', benchmark: BENCHMARKS[0], note: '' })}>
                添加产品
              </Button>,
            )}
            {productsOf(m.id).map((p) => row(p, true))}
          </div>
        ))}
      </div>

      <Modal
        title={form?.kind === 'product' ? '添加产品' : '新建私募管理人'}
        open={form != null}
        okText="创建"
        cancelText="取消"
        confirmLoading={create.isPending}
        okButtonProps={{ disabled: !form?.name.trim() }}
        onOk={() => form && create.mutate(form)}
        onCancel={() => setForm(null)}
      >
        {form && (
          <Space direction="vertical" style={{ width: '100%' }}>
            <Input aria-label="名称" placeholder="名称" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            {form.kind === 'product' && (
              <Select
                aria-label="比较指数"
                style={{ width: '100%' }}
                value={form.benchmark}
                onChange={(v) => setForm({ ...form, benchmark: v })}
                options={BENCHMARKS.map((b) => ({ value: b, label: b }))}
              />
            )}
            <Input aria-label="备注" placeholder="备注（可选）" value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} />
          </Space>
        )}
      </Modal>
    </div>
  )
}
