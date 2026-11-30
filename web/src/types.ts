export type Project = {
  id: string
  name: string
  goal: string
  status: string
  config: Record<string, unknown>
  created_at: number
  updated_at: number
  latest_run?: Run | null
  running?: boolean
  workspace?: string
}

export type Run = {
  id: string
  project_id: string
  goal: string
  mode: string
  status: string
  created_at: number
  finished_at?: number | null
  requests: number
  cost_usd: number
  error?: string | null
  report?: Report | null
}

export type ReportTask = { id: string; title: string; role: string; status: string }
export type ReportResult = {
  task_id: string
  agent: string
  model: string
  ok: boolean
  summary: string
  files: string[]
  steps: number
  cost_usd: number
  error?: string | null
  verification?: { ok: boolean; unverified?: boolean; checks?: { name: string; ok: boolean; detail: string }[] } | null
}

export type Report = {
  goal: string
  ok: boolean
  tasks: ReportTask[]
  results: ReportResult[]
  requests: number
  cost_usd: number
  duration_s: number
  halted?: string | null
}

export type RunSummary = {
  id: string
  project_id: string
  goal: string
  status: string
  created_at: number
  finished_at?: number | null
  requests: number
  cost_usd: number
  error?: string | null
  active?: boolean
}

export type RunEvent = {
  seq: number
  kind: string
  at?: number
  [key: string]: unknown
}

export type Message = { id: number; role: string; body: string; created_at: number }

export type TreeNode = { name: string; path: string; type: 'file' | 'dir'; size?: number; children?: TreeNode[] }

export type Agent = {
  name: string
  title: string
  tags: string[]
  tools: string[]
  model_hints: string[]
  max_steps: number
  outputs: string
  permissions: { can_write: boolean; tools: string[] }
  metrics: {
    tasks: number
    ok: number
    failed: number
    success_rate: number | null
    avg_steps: number | null
    models: Record<string, number>
  }
}

export type ModelInfo = { id: string; context: number; tools: boolean }
export type Settings = {
  model_pin: string | null
  critic: boolean
  github_mode: string
  allow_catalog_fetch: boolean
  theme: string
  github_configured: boolean
  limits: Record<string, number>
}
