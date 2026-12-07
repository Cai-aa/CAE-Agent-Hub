export type BackendMode = 'wsl_local' | 'remote_linux' | 'offline_replay';

export interface BackendModeInfo {
  id: BackendMode;
  label: string;
  description: string;
  writable: boolean;
}

export interface BackendConfig {
  mode: BackendMode;
  workspaces_root: string;
  demo_packs_root: string;
  remote_url: string;
  remote_token_set: boolean;
  ssh_hint: string;
  supported_modes: BackendModeInfo[];
}

export interface WorkspaceListItem {
  id: string;
  title: string;
  subtitle: string;
  kind: 'demo_pack' | 'workspace';
  readonly: boolean;
  scenario: string;
  path: string;
  has_exodus: boolean;
  verdict?: string | null;
}

export interface HealthResponse {
  ok: boolean;
  service: string;
  version: string;
  backend: BackendConfig;
  env: Record<string, any> | null;
  workspaces: WorkspaceListItem[];
  time: string;
}

export interface SpecEntry {
  spec_id: string;
  status: 'draft' | 'frozen';
  revision: number;
  parent_revision: number | null;
  frozen_hash: string | null;
  revisions: number[];
  spec: Record<string, any>;
  summary: {
    spec_id: string;
    revision: number;
    status: string;
    confirm_token?: string;
    missing_protected?: string[];
    rows?: Array<{
      path: string;
      group?: string;
      value: any;
      source: string | null;
      status: string;
      quote?: string;
      rule?: string;
      note?: string;
    }>;
  } | null;
  gaps: {
    items: Array<{ path: string; kind: string; impact: string; recommendable: boolean; detail: any; rule?: string }>;
    ask_next: string[];
    auto: string[];
    ready_to_freeze: boolean;
    counts: Record<string, number>;
  } | null;
  recommendations: Record<string, any>;
}

export interface RuleResult {
  id: string;
  category?: string;
  status: 'PASS' | 'FAIL' | 'UNKNOWN' | 'N/A';
  required?: boolean;
  detail?: Record<string, any>;
  error_class?: string;
}

export interface CheckReport {
  snapshot_hash?: string;
  spec_hash?: string;
  all_required_pass: boolean;
  failed: string[];
  unknown: string[];
  results: RuleResult[];
}

export interface Diagnosis {
  target: string;
  kind: string;
  cls: string | null;
  source: string;
  signals: string[];
  failed_rules: string[];
  actions: Array<{ id: string; doc: string }>;
  next?: string;
  budget?: BudgetInfo;
}

export interface SnapshotEntry {
  snapshot_id: string;
  spec_id: string | null;
  revision: number | null;
  input_hash: string;
  n_points: number;
  manifest: Record<string, any>;
  checks: CheckReport | null;
  diagnosis: Diagnosis | null;
  input_yaml: string | null;
}

export interface RunEntry {
  run_id: string;
  spec_id: string | null;
  revision: number | null;
  state: string;
  np: number;
  wall_s: number | null;
  returncode: number | null;
  solver: Record<string, any> | null;
  error: Record<string, any> | null;
  parent_run_id: string | null;
  repair: Record<string, any> | null;
  history: Array<[string, string]>;
  verdict: 'accepted' | 'rejected' | 'unresolved' | null;
  has_exodus: boolean;
  manifest: Record<string, any> | null;
  checks: CheckReport | null;
  qoi: {
    times?: { n: number; first: number; last: number };
    qoi: Record<string, any>;
  } | null;
  verify: {
    run_id: string;
    verdict: 'accepted' | 'rejected' | 'unresolved';
    results: RuleResult[];
    failed: string[];
    unknown: string[];
    caveats?: string[];
  } | null;
  chain: Record<string, any> | null;
  report_md: string | null;
  replay_result: Record<string, any> | null;
  diagnosis: Diagnosis | null;
  log_tail: string[];
}

export interface RepairEntry {
  repair_id: string | null;
  root: string;
  parent: string;
  parent_kind?: string;
  action: string;
  cls: string;
  diagnosis_source?: string;
  signals?: string[];
  changes?: Record<string, any>;
  protected_diff?: any[];
  scope_diff?: any[];
  child_spec_revision?: number;
  child_snapshot?: string;
  child_run?: string;
  child_state?: string;
  checks?: { all_required_pass: boolean; failed: string[]; unknown: string[] };
  verdict?: string;
  attempt?: { class_count: number; total: number };
}

export interface BudgetInfo {
  per_class_left: Record<string, number>;
  total_left: number;
  used: number;
  limits: { per_class: number; total: number };
}

export interface RefusalAlert {
  ts?: string;
  rule: string;
  code?: string;
  provenance_code?: string;
  title?: string;
  message?: string;
  user_prompt?: string;
  formula?: any;
  s0_attempt?: Record<string, any>;
  unquoted_protected_attempt?: Record<string, any>;
}

export interface WorkspaceState {
  workspace_id: string;
  readonly: boolean;
  meta: {
    title?: string;
    subtitle?: string;
    scenario?: string;
    verdict?: string;
    highlights?: string[];
    initial_chat?: Array<{ role: 'user' | 'assistant'; content: string }>;
  };
  specs: SpecEntry[];
  snapshots: SnapshotEntry[];
  runs: RunEntry[];
  repairs: RepairEntry[];
  budget: BudgetInfo;
  refusals: RefusalAlert[];
  s0_formula: Record<string, any>;
}

export interface RegionGeometry {
  name: string;
  count: number;
  bbox: number[][] | null;
  peridigm_type?: string;
  coordinate?: string;
  function?: string;
  indices: number[];
}

export interface PrecrackGeometry {
  plane: { x0: number; x1: number; y0: number; z0: number; z1: number };
  n_severed_bonds: number;
  severed_segments_b64: string;
}

export interface SnapshotGeometry {
  snapshot_id: string;
  n_points: number;
  h: number;
  horizon: number;
  bbox: number[][];
  positions_b64: string;
  regions: RegionGeometry[];
  precrack: PrecrackGeometry | null;
}

export interface RunFramesMeta {
  run_id: string;
  num_nodes: number;
  num_steps: number;
  times: number[];
  h: number;
  horizon: number;
  bbox: number[][];
  positions_b64: string;
  has_damage: boolean;
  nodal_vars: string[];
  element_vars: string[];
  damage_max_per_step: number[];
  regions: RegionGeometry[];
  precrack: PrecrackGeometry | null;
}

export interface RunFrameData {
  step: number;
  time: number;
  damage_b64: string;
  displacement_b64: string;
  stats: {
    step: number;
    time: number;
    u_max: number;
    u_mean: number;
    damage_max?: number;
    damage_mean?: number;
    damaged_gt0?: number;
    damaged_gt05?: number;
  };
}

export interface LLMConfig {
  base_url: string;
  api_key: string;
  model: string;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  action_pills?: string[];
  tool_trace?: Array<{ tool: string; args: Record<string, any>; result: Record<string, any> }>;
  refusal_alert?: RefusalAlert | null;
  mode?: string;
}

// ---------------------------------------------------------------- P2-modular 8-block YAML types

export type AppWorkbenchMode = 'modular' | 'p1';

export type ModularBlockStatusKind = 'complete' | 'partial' | 'missing' | 'optional';

export interface ModularBlockStatus {
  id: string;
  yaml_key: string;
  title: string;
  short: string;
  status: ModularBlockStatusKind;
  missing: string[];
  summary: string;
}

export interface ModularAnnotatedLine {
  line_no: number;
  block_id: string;
  text: string;
  state: 'added' | 'placeholder' | 'unchanged';
}

export interface ModularQuestionOption {
  id: string;
  label: string;
  badge?: string;
  desc: string;
  auto_solve?: boolean;
  primary?: boolean;
  patch: Record<string, any>;
}

export interface ModularQuestion {
  block_id: string;
  block_title: string;
  step_label?: string;
  question: string;
  missing: string[];
  options: ModularQuestionOption[];
  hint?: string;
}

export interface ModularStarter {
  id: string;
  title: string;
  subtitle: string;
  prompt: string;
}

export interface ModularCheckResult {
  all_required_pass: boolean;
  failed: string[];
  results: Array<{
    id: string;
    status: 'PASS' | 'FAIL' | 'N/A';
    required: boolean;
    detail: Record<string, any>;
  }>;
  checked_at: string;
}

export interface ModularRunRecord {
  run_id: string;
  profile: string;
  draft_id: string;
  revision: number;
  snapshot_id: string;
  np: number;
  wall_s: number;
  returncode: number | null;
  state: string;
  verdict: string;
  solver?: Record<string, any>;
  outputs?: Record<string, string>;
  error?: Record<string, any> | null;
}

export interface ModularSessionItem {
  id: string;
  title: string;
  scenario_kind: string;
  updated_at: string;
  done_count: number;
  total_count: number;
  ready_to_solve: boolean;
  has_run: boolean;
  latest_run_id: string | null;
}

export interface ModularStatePayload {
  workspace_id: string;
  readonly: boolean;
  chat_history?: ChatMessage[];
  draft: {
    draft_id: string;
    profile: string;
    revision: number;
    title: string;
    scenario_kind: string;
    user_idea: string;
    updated_at: string;
    blocks: Record<string, any>;
    history: Array<{ revision: number; ts: string; actor: string; summary: string; changed_blocks: string[] }>;
    last_check: ModularCheckResult | null;
    runs: ModularRunRecord[];
  };
  assembled: {
    yaml_text: string;
    clean_yaml: string;
    xml_preview: string;
    annotated_lines: ModularAnnotatedLine[];
    block_ranges: Record<string, { start: number; end: number }>;
    added_line_count: number;
    evaluation: {
      blocks: ModularBlockStatus[];
      done_count: number;
      total_count: number;
      convergence_pct: number;
      ready_to_solve: boolean;
    };
  };
  questions: ModularQuestion[];
  starters: ModularStarter[];
  material_presets: Record<string, any>;
  reply?: string;
  applied_notes?: string[];
  auto_solve?: boolean;
  seed_prompt?: string;
  mode?: string;
}
