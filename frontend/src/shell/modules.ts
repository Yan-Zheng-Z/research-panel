export type ModuleId = 'archive' | 'briefing' | 'monitor' | 'industry' | 'dd' | 'templates' | 'library' | 'settings' | 'instrument-research'

export const MODULES: { id: ModuleId; icon: string; label: string; phase?: string }[] = [
  { id: 'archive', icon: '🗂', label: '档案', phase: '第 2 阶段' },
  { id: 'briefing', icon: '📰', label: '晨报', phase: '第 3 阶段' },
  { id: 'monitor', icon: '📊', label: '监控', phase: '第 4 阶段' },
  { id: 'industry', icon: '🏭', label: '行业', phase: '第 4 阶段' },
  { id: 'dd', icon: '🔍', label: '尽调' },
  { id: 'templates', icon: '📝', label: '模板', phase: '第 5 阶段' },
  { id: 'library', icon: '📚', label: '资料库' },
  { id: 'settings', icon: '⚙', label: '设置', phase: '本阶段稍后' },
]

export const WITH_INSTRUMENT_PANE: ModuleId[] = ['archive', 'monitor']
