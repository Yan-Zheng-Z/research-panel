/** Note autosave bookkeeping shared by NotesTab and the workspace switcher. */

// 每个标的的保存串行化；读取笔记前先等待该标的未完成的保存，避免读到旧内容
export const saveChains = new Map<number, Promise<unknown>>()

type PendingEditor = { flushNow: () => void; isDirty: () => boolean }
const editors = new Set<PendingEditor>()

export function registerEditor(e: PendingEditor): () => void {
  editors.add(e)
  return () => {
    editors.delete(e)
  }
}

export class NotesUnsavedError extends Error {
  constructor() {
    super('笔记未能保存，已取消切换工作空间')
  }
}

/** 立即保存所有未保存的笔记并等待全部保存完成；切换工作空间前调用（之后的保存会写到新空间）。
 * 仍有未保存内容（保存失败）时拒绝，调用方应取消切换。 */
export async function flushPendingNotes(): Promise<void> {
  for (const e of editors) e.flushNow()
  await Promise.all([...saveChains.values()].map((p) => p.catch(() => undefined)))
  if ([...editors].some((e) => e.isDirty())) throw new NotesUnsavedError()
}
