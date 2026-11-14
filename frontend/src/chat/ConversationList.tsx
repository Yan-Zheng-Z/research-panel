import { useState } from 'react'
import { Button, Input, Modal, Popconfirm, Select, Space } from 'antd'
import type { ChatConversation } from '../api/types'

type Props = {
  conversations: ChatConversation[]
  activeId: number | null
  onSelect: (id: number) => void
  onCreate: () => void
  onRename: (id: number, title: string) => void
  onDelete: (id: number) => void
  /** 该对话正在回答时不能删除 */
  deleteDisabled?: boolean
}

/** 对话列表：选择、新建、重命名、删除 */
export function ConversationList({ conversations, activeId, onSelect, onCreate, onRename, onDelete, deleteDisabled }: Props) {
  const [renaming, setRenaming] = useState(false)
  const [title, setTitle] = useState('')
  const active = conversations.find((c) => c.id === activeId)

  return (
    <Space.Compact style={{ width: '100%' }}>
      <Select
        aria-label="对话"
        style={{ flex: 1, minWidth: 0 }}
        placeholder="还没有对话"
        value={active?.id}
        onChange={onSelect}
        options={conversations.map((c) => ({ value: c.id, label: c.title }))}
      />
      <Button onClick={onCreate}>新建对话</Button>
      <Button
        disabled={!active}
        onClick={() => {
          setTitle(active?.title ?? '')
          setRenaming(true)
        }}
      >
        重命名
      </Button>
      <Popconfirm
        title="确定删除这个对话？"
        okText="确定删除"
        cancelText="取消"
        disabled={!active || deleteDisabled}
        onConfirm={() => active && onDelete(active.id)}
      >
        <Button disabled={!active || deleteDisabled}>删除</Button>
      </Popconfirm>
      <Modal
        title="重命名对话"
        open={renaming}
        okText="确定"
        cancelText="取消"
        okButtonProps={{ disabled: !title.trim() }}
        onOk={() => {
          if (active) onRename(active.id, title.trim())
          setRenaming(false)
        }}
        onCancel={() => setRenaming(false)}
      >
        <Input aria-label="对话名称" maxLength={100} value={title} onChange={(e) => setTitle(e.target.value)} />
      </Modal>
    </Space.Compact>
  )
}
