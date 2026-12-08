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

export type TreeNode = {
  name: string
  path: string
  type: 'file' | 'dir' | 'symlink'
  size?: number
  children?: TreeNode[]
}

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

export type ModelInfo = {
  id: string
  context: number
  tools: boolean
  provider?: string
  ready?: boolean
  routable?: boolean
}

export type ProviderHealthState = {
  provider: string
  day: string
  attempts_today: number
  ok_today: number
  failed_today: number
  daily_limit: number
  remaining: number | null
  limit_source: string
  consecutive_failures: number
  last_error: string | null
  last_error_kind: string | null
  last_error_at: number | null
  last_success_at: number | null
  circuit_open: boolean
  cooldown_remaining_s: number
  total_attempts: number
  total_failed: number
  latency_ms_avg: number | null
  latency_ms_last: number | null
  ready?: boolean
  routable?: boolean
  paid?: boolean
  label?: string
  seen?: boolean
}

export type ProvidersResponse = {
  providers: Record<string, ProviderHealthState>
  ready_providers: string[]
  routable_providers: string[]
  policy: string
  primary?: string | null
}

export type PrimaryStatus = {
  official: boolean
  enabled: boolean
  ready: boolean
  model: string | null
  options: { id: string; label: string; note: string }[]
  opt_in_env: string
  model_env: string
  key_env: string
  key_present: boolean
  billed: boolean
  policy: string
  note: string
  docs: string
}

export type ModelStats = {
  hours: number
  attempts: number
  ok: number
  failed: number
  success_rate: number | null
  latency_ms: { avg: number | null; p50: number | null; p95: number | null }
  failovers: number
  by_provider: Record<string, { attempts: number; ok: number; failed: number; latency_ms_avg: number | null }>
  by_model: {
    model: string
    provider: string
    attempts: number
    ok: number
    failed: number
    latency_ms_avg: number | null
    last_used: number
  }[]
  error_kinds: Record<string, number>
}

export type SelectionHistoryItem = {
  run_id: string
  project_id: string
  goal: string
  task_id: string
  title?: string | null
  role?: string | null
  kind?: string | null
  model?: string | null
  reason?: string | null
  attempt?: number | null
  at: number
  ok: boolean | null
}

export type AiWeights = {
  kinds: Record<string, { context: number; latency: number }>
  providers: Record<string, Record<string, number>>
}
export type Settings = {
  model_pin: string | null
  critic: boolean
  github_mode: string
  allow_catalog_fetch: boolean
  theme: string
  github_configured: boolean
  limits: Record<string, number>
  ai_weights?: unknown
  effective_weights?: AiWeights
  provider_limits?: Record<string, number>
  circuit?: { failure_threshold: number; cooldown_s: number; max_cooldown_s: number }
  task_kinds?: string[]
}
