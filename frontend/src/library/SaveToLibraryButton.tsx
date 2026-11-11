import { Button, Typography } from 'antd'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'

type Props = { pdfUrl: string; title: string; date: string; instrumentId?: number; industry?: string }

/** 研报行上的“存入资料库”：成功显示“已存入”，重复显示“已在资料库中”，失败显示接口 message（警告色，不用红色） */
export function SaveToLibraryButton({ pdfUrl, title, date, instrumentId, industry }: Props) {
  const qc = useQueryClient()
  const save = useMutation({
    mutationFn: () =>
      api<{ item_id: number; duplicate: boolean }>('/api/library/research', {
        method: 'POST',
        body: JSON.stringify({
          pdf_url: pdfUrl,
          title,
          date,
          ...(instrumentId != null ? { instrument_id: instrumentId } : {}),
          ...(industry ? { industry } : {}),
        }),
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['library-items'] })
      void qc.invalidateQueries({ queryKey: ['library-status'] })
    },
  })

  if (save.isSuccess) return <span className="g-muted">{save.data.duplicate ? '已在资料库中' : '已存入'}</span>
  return (
    <span>
      <Button size="small" loading={save.isPending} onClick={() => save.mutate()}>
        存入资料库
      </Button>
      {save.isError && (
        <div>
          <Typography.Text type="warning" style={{ fontSize: 12 }}>
            {save.error instanceof Error ? save.error.message : '存入失败'}
          </Typography.Text>
        </div>
      )}
    </span>
  )
}
