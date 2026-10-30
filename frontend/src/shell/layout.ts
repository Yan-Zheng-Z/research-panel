export type Layout = { listWidth: number; sidebarWidth: number; sidebarCollapsed: boolean }

const KEY = 'rp.layout'
export const DEFAULT_LAYOUT: Layout = { listWidth: 260, sidebarWidth: 320, sidebarCollapsed: false }

export function loadLayout(): Layout {
  try {
    const raw = localStorage.getItem(KEY)
    if (raw) return { ...DEFAULT_LAYOUT, ...JSON.parse(raw) }
  } catch {
    /* 存储不可用时使用默认值 */
  }
  return DEFAULT_LAYOUT
}

export function saveLayout(layout: Layout): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(layout))
  } catch {
    /* 忽略 */
  }
}
