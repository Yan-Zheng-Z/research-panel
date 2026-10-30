import { useState } from 'react'
import { Button, Dropdown, Input, Modal, message } from 'antd'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import type { Workspace, WorkspaceList } from '../api/types'
import { useSelection } from '../state/selection'
import { flushPendingNotes, NotesUnsavedError } from '../archive/noteSaves'

const NEW_KEY = '__new__'

export function WorkspaceSwitcher() {
  const qc = useQueryClient()
  const { select } = useSelection()
  const reset = () => {
    // 工作空间完全隔离：重置其他查询（已挂载的会重新拉取）并清空已选标的
    void qc.resetQueries({ predicate: (q) => q.queryKey[0] !== 'workspaces' })
    select(null)
    void qc.invalidateQueries({ queryKey: ['workspaces'] })
  }
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [error, setError] = useState<string | null>(null)

  const { data } = useQuery({
    queryKey: ['workspaces'],
    queryFn: () => api<WorkspaceList>('/api/workspaces'),
  })

  const activate = useMutation({
    mutationFn: async (id: string) => {
      await flushPendingNotes() // 未保存的笔记先写入当前空间
      return api('/api/workspaces/' + id + '/activate', { method: 'POST' })
    },
    onSuccess: reset,
    onError: (e) => message.error(e instanceof ApiError || e instanceof NotesUnsavedError ? e.message : '切换失败'),
  })

  const create = useMutation({
    mutationFn: async (n: string) => {
      await flushPendingNotes()
      const ws = await api<Workspace>('/api/workspaces', { method: 'POST', body: JSON.stringify({ name: n }) })
      await api('/api/workspaces/' + ws.id + '/activate', { method: 'POST' })
      return ws
    },
    onSuccess: () => {
      setCreating(false)
      setName('')
      setError(null)
      reset()
    },
    onError: (e) => setError(e instanceof ApiError || e instanceof NotesUnsavedError ? e.message : '创建失败'),
  })

  const current = data?.workspaces.find((w) => w.id === data.current)

  return (
    <>
      <Dropdown
        trigger={['click']}
        menu={{
          selectedKeys: data ? [data.current] : [],
          items: [
            ...(data?.workspaces ?? []).map((w) => ({ key: w.id, label: w.name })),
            { type: 'divider' as const },
            { key: NEW_KEY, label: '新建空间' },
          ],
          onClick: ({ key }) => {
            if (key === NEW_KEY) setCreating(true)
            else if (key !== data?.current) activate.mutate(key)
          },
        }}
      >
        <Button className="g-pill">{current?.name ?? '…'} ▾</Button>
      </Dropdown>
      <Modal
        title="新建空间"
        open={creating}
        okText="创建"
        cancelText="取消"
        confirmLoading={create.isPending}
        onOk={() => create.mutate(name)}
        onCancel={() => {
          setCreating(false)
          setError(null)
        }}
      >
        <Input placeholder="空间名称" value={name} onChange={(e) => setName(e.target.value)} onPressEnter={() => create.mutate(name)} />
        {error && <div role="alert" style={{ color: '#ff4d4f', marginTop: 8 }}>{error}</div>}
      </Modal>
    </>
  )
}
