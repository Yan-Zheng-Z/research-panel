import { createContext, useContext, useMemo, useState, type ReactNode } from 'react'
import type { Instrument } from '../api/types'

type Selection = { selected: Instrument | null; select: (i: Instrument | null) => void }

const Ctx = createContext<Selection | null>(null)

export function SelectionProvider({ children }: { children: ReactNode }) {
  const [selected, select] = useState<Instrument | null>(null)
  const value = useMemo(() => ({ selected, select }), [selected])
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useSelection(): Selection {
  const v = useContext(Ctx)
  if (!v) throw new Error('useSelection 必须在 SelectionProvider 内使用')
  return v
}
