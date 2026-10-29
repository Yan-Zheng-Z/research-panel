export type Instrument = {
  id: number
  kind: 'stock' | 'etf' | 'fund'
  code: string
  name: string
  exchange: string | null
}

export type Workspace = { id: string; name: string; created_at: string }

export type WorkspaceList = { workspaces: Workspace[]; current: string }
