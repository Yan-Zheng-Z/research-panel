import { useRef, useState, type RefObject } from 'react'
import { Alert, Button, Input, Modal, Space, Table, Tag } from 'antd'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, apiUpload } from '../api/client'
import type { DdMaterial, DdSubject } from '../api/types'

const ROLE_LABEL: Record<string, string> = { nav: '净值表', custody: '托管估值表' }
const err = (e: unknown, fallback: string) => (e instanceof Error && e.message ? e.message : fallback)

function statusTag(m: DdMaterial) {
  if (m.status === 'indexed') return <Tag color="success">已入库</Tag>
  if (m.status === 'failed')
    return (
      <span>
        <Tag color="warning">解析失败</Tag>
        {m.error && (
          <span className="g-muted" style={{ fontSize: 12 }}>
            {m.error}
          </span>
        )}
      </span>
    )
  return <Tag>待处理</Tag>
}

type Role = 'nav' | 'custody'

export function Materials({ subject, materials }: { subject: DdSubject; materials: DdMaterial[] }) {
  const qc = useQueryClient()
  const [notes, setNotes] = useState<string[]>([])
  const [urlOpen, setUrlOpen] = useState(false)
  const [url, setUrl] = useState('')
  const plain = useRef<HTMLInputElement>(null)
  const nav = useRef<HTMLInputElement>(null)
  const custody = useRef<HTMLInputElement>(null)
  const isProduct = subject.kind === 'product'
  const instrumentId = subject.kind === 'public' ? subject.instrument_id : null

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['dd', 'subject', subject.id] })
    void qc.invalidateQueries({ queryKey: ['dd', 'nav', subject.id] })
    void qc.invalidateQueries({ queryKey: ['library-items'] })
    void qc.invalidateQueries({ queryKey: ['library-status'] })
  }

  const upload = useMutation({
    mutationFn: async ({ files, role }: { files: File[]; role?: Role }) => {
      const out: string[] = []
      for (const f of files) {
        const form = new FormData()
        form.append('file', f)
        form.append('dd_subject_id', String(subject.id))
        if (role) form.append('dd_role', role)
        if (instrumentId != null) form.append('instrument_id', String(instrumentId))
        try {
          const r = await apiUpload<{ item_id: number; duplicate?: boolean; linked_elsewhere?: boolean }>('/api/library/files', form)
          if (r.linked_elsewhere) out.push(`${f.name}：已归属其他尽调对象`)
          else if (r.duplicate) out.push(`${f.name}：已在资料库中`)
        } catch (e) {
          out.push(`${f.name}：${err(e, '上传失败')}`)
        }
      }
      return out
    },
    onSuccess: (out) => {
      setNotes(out)
      refresh()
    },
  })

  const addUrl = useMutation({
    mutationFn: () =>
      api<{ item_id: number; duplicate?: boolean; linked_elsewhere?: boolean }>('/api/library/url', {
        method: 'POST',
        body: JSON.stringify({ url: url.trim(), dd_subject_id: subject.id, ...(instrumentId != null ? { instrument_id: instrumentId } : {}) }),
      }),
    onSuccess: (r) => {
      setUrlOpen(false)
      setUrl('')
      setNotes(r.linked_elsewhere ? ['该网页已归属其他尽调对象'] : r.duplicate ? ['该网页已在资料库中'] : [])
      refresh()
    },
  })

  const pick = (list: FileList | null, role?: Role) => {
    const files = list ? Array.from(list) : []
    if (files.length > 0) upload.mutate({ files, role })
  }
  const hidden = (ref: RefObject<HTMLInputElement | null>, label: string, role?: Role, multiple = true) => (
    <input
      ref={ref}
      aria-label={label}
      type="file"
      multiple={multiple}
      hidden
      onChange={(e) => {
        pick(e.target.files, role)
        e.target.value = ''
      }}
    />
  )

  return (
    <div style={{ marginTop: 16 }}>
      <h4>资料</h4>
      <Space wrap style={{ marginBottom: 8 }}>
        {hidden(plain, '选择资料文件')}
        <Button loading={upload.isPending} onClick={() => plain.current?.click()}>
          上传资料
        </Button>
        {isProduct && (
          <>
            {hidden(nav, '选择净值表文件', 'nav', false)}
            <Button loading={upload.isPending} onClick={() => nav.current?.click()}>
              上传净值表
            </Button>
            {hidden(custody, '选择托管估值表文件', 'custody')}
            <Button loading={upload.isPending} onClick={() => custody.current?.click()}>
              上传托管估值表
            </Button>
          </>
        )}
        <Button onClick={() => setUrlOpen(true)}>贴网址</Button>
        <span className="g-muted">例如基金业协会公示页</span>
      </Space>
      {notes.length > 0 && (
        <Alert type="warning" showIcon closable onClose={() => setNotes([])} style={{ marginBottom: 8 }} message={notes.map((n) => <div key={n}>{n}</div>)} />
      )}
      <Table<DdMaterial>
        size="small"
        rowKey="id"
        pagination={{ pageSize: 10, hideOnSinglePage: true }}
        locale={{ emptyText: '还没有资料' }}
        dataSource={materials}
        columns={[
          { title: '标题', dataIndex: 'title' },
          { title: '用途', key: 'role', width: 110, render: (_: unknown, m) => (m.dd_role ? (ROLE_LABEL[m.dd_role] ?? m.dd_role) : '资料') },
          { title: '加入时间', dataIndex: 'added_at', width: 150, render: (v: string) => v.slice(0, 16).replace('T', ' ') },
          { title: '状态', key: 'status', width: 180, render: (_: unknown, m) => statusTag(m) },
        ]}
      />
      <Modal
        title="贴网址"
        open={urlOpen}
        okText="加入资料"
        cancelText="取消"
        confirmLoading={addUrl.isPending}
        onOk={() => addUrl.mutate()}
        onCancel={() => setUrlOpen(false)}
        okButtonProps={{ disabled: !url.trim() }}
      >
        <Input aria-label="网址" placeholder="https://" value={url} onChange={(e) => setUrl(e.target.value)} onPressEnter={() => url.trim() && addUrl.mutate()} />
        {addUrl.isError && <div style={{ marginTop: 8 }}>{err(addUrl.error, '添加失败')}</div>}
      </Modal>
    </div>
  )
}
