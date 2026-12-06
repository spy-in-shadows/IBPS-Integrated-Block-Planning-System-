// API types mirroring backend Pydantic schemas

export interface HealthResponse {
  status: string;
  system: string;
  version: string;
  data_mode: string;
  description: string;
  human_in_the_loop_notice: string;
}

export type PriorityBand = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'ROUTINE';
export type Department = 'ENGINEERING' | 'S&T' | 'TRD';
export type Severity = 'CRITICAL' | 'MAJOR' | 'MINOR' | 'ROUTINE';
export type TaskStatus = 'SCHEDULED' | 'UNSCHEDULED' | 'PENDING';
export type SolverStatus = 'OPTIMAL' | 'FEASIBLE' | 'INFEASIBLE' | 'TIMEOUT' | 'MODEL_INVALID' | 'UNKNOWN' | 'ERROR';
export type TrafficDensity = 'HIGH' | 'MEDIUM' | 'LOW';

// ─── Dashboard ─────────────────────────────────────────────────────────────
export interface MetricDetail {
  metric_name: string;
  display_name: string;
  baseline_value: number;
  optimized_value: number;
  delta: number;
  percentage_change: number;
  unit: string;
  higher_is_better: boolean;
  label: string;
  /** Plain-text formula used to compute the metric. */
  formula?: string | null;
  /** Baseline strategy whose value is baseline_value (strongest on this metric), when several were compared. */
  baseline_name?: string | null;
  /** This metric under every baseline strategy compared. */
  baseline_values?: Record<string, number>;
}

export interface TaskDashboardSummary {
  total: number;
  critical: number;
  high: number;
  medium: number;
  routine: number;
  scheduled_baseline: number;
  scheduled_optimized: number;
  unscheduled_optimized: number;
}

export interface BlockDashboardSummary {
  available: number;
  used_baseline: number;
  used_optimized: number;
  total_possession_hours_baseline: number;
  total_possession_hours_optimized: number;
}

export interface DashboardSummaryResponse {
  data_badge: string;
  positioning_statement: string;
  active_dataset: string;
  tasks: TaskDashboardSummary;
  blocks: BlockDashboardSummary;
  metrics_summary: MetricDetail[];
  departments: string[];
  corridors: string[];
  last_plan_generated_at: string | null;
}

// ─── Tasks ──────────────────────────────────────────────────────────────────
/** Line of a double-line corridor a block takes (BOTH = full traffic block) or a task's work is on. */
export type Line = 'UP' | 'DN' | 'BOTH';

export interface TaskItemResponse {
  task_id: string;
  department: Department;
  asset_id: string;
  asset_type: string;
  corridor_id: string;
  location: string;
  /** Track section (e.g. "KYN-PUN:KM100-110"); clubbing only counts work in the same section. */
  section_id?: string | null;
  /** Line the work is on; null = not known (any block). */
  line?: Line | null;
  defect_type: string;
  severity: string;
  criticality: number;
  safety_risk: number;
  overdue_days: number;
  estimated_duration_min: number;
  crew_required: number;
  resource_requirements: string[];
  precedence: string[];
  incompatible_tasks: string[];
  earliest_start: string;
  deadline: string;
  status: TaskStatus;
  traffic_criticality: number;
  priority_score: number | null;
  priority_band: PriorityBand | null;
  score_breakdown: Record<string, number> | null;
  scheduled_block_id: string | null;
  scheduled_start: string | null;
  scheduled_end: string | null;
  assignment_explanation: string | null;
}

export interface CandidateFeasibilityItem {
  block_id: string;
  corridor_id: string;
  line?: Line;
  start_time: string;
  end_time: string;
  duration_minutes: number;
  feasible: boolean;
  reasons: string[];
}

export interface TaskDetailResponse {
  task: TaskItemResponse;
  feasible_blocks_count: number;
  feasible_blocks: string[];
  candidate_evaluations: CandidateFeasibilityItem[];
  precedence_tasks_details: Record<string, unknown>[];
  incompatible_tasks_details: Record<string, unknown>[];
  current_scheduled_block: Record<string, unknown> | null;
}

// ─── Blocks ─────────────────────────────────────────────────────────────────
export interface BlockItemResponse {
  block_id: string;
  corridor_id: string;
  /** Line the block takes; BOTH = full traffic block on both lines. */
  line: Line;
  start_time: string;
  end_time: string;
  duration_minutes: number;
  duration_hours: number;
  available_capacity: number;
  resource_capacity: number;
  safety_constraints: string[];
  permitted_departments: Department[];
  traffic_density: TrafficDensity;
  /** Track sections the block covers; empty = the whole corridor. */
  section_ids?: string[];
  used_slots: number;
  /** Peak crew working at the same time in the block. */
  used_crew: number;
  slot_utilization_pct: number;
  crew_utilization_pct: number;
  assigned_departments: Department[];
  is_multi_department_clubbed: boolean;
  scheduled_tasks_count: number;
  train_disruption_cost: number;
  /** Possession the active optimized plan takes in this block (null when unused). */
  possession_start_time?: string | null;
  possession_end_time?: string | null;
  possession_hours?: number;
  /** True when the optimiser chose the possession's start and length (flexible timing). */
  timing_chosen_by_solver?: boolean;
  /** Periods inside the window with no priority-1 train where a possession can go. */
  traffic_gaps?: TimeWindow[];
}

export interface TimeWindow {
  start_time: string;
  end_time: string;
}

export interface TrainPathResponse {
  train_id: string;
  corridor_id: string;
  train_type: string;
  direction: string;
  start_time: string;
  end_time: string;
  /** 1 = premium train; blocks may not overlap it. */
  operational_priority: number;
  disruption_penalty: number;
}

export interface BlockTaskAssignmentSummary {
  task_id: string;
  department: Department;
  defect_type: string;
  asset_id: string;
  priority_score: number;
  priority_band: string;
  crew_required: number;
  estimated_duration_min: number;
  section_id?: string | null;
  line?: Line | null;
  /** Task start and end inside the block (not the block window). */
  scheduled_start: string;
  scheduled_end: string;
  explanation: string;
}

export interface BlockTrainImpactSummary {
  train_id: string;
  train_type: string;
  direction: string;
  start_time: string;
  end_time: string;
  operational_priority: number;
  disruption_penalty: number;
  is_hard_conflict: boolean;
}

export interface BlockFreightImpactSummary {
  time_window: string;
  expected_goods_trains: number;
  probability: number;
  traffic_density: string;
}

export interface BlockDetailResponse {
  block: BlockItemResponse;
  assigned_tasks: BlockTaskAssignmentSummary[];
  train_conflicts: BlockTrainImpactSummary[];
  freight_forecasts: BlockFreightImpactSummary[];
  clubbing_status_description: string;
  safety_clearance_notes: string[];
}

// ─── Plans ──────────────────────────────────────────────────────────────────
export interface PlanMetrics {
  plan_id?: string;
  total_tasks: number;
  scheduled_tasks?: number;
  unscheduled_tasks?: number;
  scheduled_tasks_count?: number;
  unscheduled_tasks_count?: number;
  total_critical_tasks?: number;
  critical_tasks_completed: number;
  total_priority_score?: number;
  completed_priority_score?: number;
  priority_score_completion_pct: number;
  cross_department_clubbed_blocks?: number;
  multi_department_clubbed_blocks_count?: number;
  average_block_utilization_pct: number;
  blocks_used_count?: number;
  total_block_hours: number;
  train_conflict_count?: number;
  train_conflicts_count?: number;
  total_train_disruption_penalty?: number;
  expected_goods_trains_affected?: number;
  /** (corridor-hours in horizon - possession hours of blocks used) / corridor-hours x 100. */
  track_availability_pct: number;
  track_availability_pct_by_corridor?: Record<string, number>;
  corridor_horizon_hours?: number;
  possession_hours_used?: number;
  /** Per used block: min(100, sum of task durations / (block duration x available capacity) x 100). */
  time_utilization_pct_by_block?: Record<string, number>;
  average_time_utilization_pct: number;
  /** Sum over unscheduled tasks of priority score x days at risk (lower is better). */
  deferred_risk: number;
  /** deferred_risk / the same sum over all tasks x 100 (lower is better). */
  deferred_risk_pct: number;
  /** Unscheduled tasks with CRITICAL priority band or CRITICAL severity (lower is better). */
  deferred_critical_tasks: number;
}

export interface ScheduledTask {
  task_id: string;
  block_id: string;
  /** Task start and end inside the block (not the block window). */
  scheduled_start: string;
  scheduled_end: string;
  explanation: string;
}

export interface PlanResponse {
  plan_id: string;
  plan_type: string;
  horizon: string;
  generated_at: string;
  solver_status: SolverStatus;
  objective_value: number | null;
  blocks_used: string[];
  scheduled_tasks_count: number;
  unscheduled_tasks_count: number;
  scheduled_tasks: ScheduledTask[];
  unscheduled_tasks: string[];
  metrics: PlanMetrics;
  /** 'flexible' = the optimiser chose each used block's start and length; 'fixed' = whole windows. */
  block_timing?: 'fixed' | 'flexible' | string;
  /** block_id -> chosen possession (flexible plans only). */
  block_windows?: Record<string, { block_id: string } & TimeWindow>;
  /** Work slack (%) the plan was optimised with: share of the objective IBPS could give up to free whole blocks. */
  work_slack_pct?: number;
  /** 'best_baseline' = same-work plan (at least the best greedy baseline's work, fewest block-hours). */
  work_floor?: 'none' | 'best_baseline' | string;
  objective_breakdown: Record<string, number> | null;
  warnings: string[];
  /** End-to-end optimizer time (model build + all CP-SAT passes); null for baseline plans. */
  wall_time_seconds?: number | null;
  model_build_seconds?: number | null;
  /** Gap between best objective and proven bound, in percent (0 = proven optimal). */
  optimality_gap_pct?: number | null;
  /** Planner review workflow: DRAFT -> REVIEWED -> APPROVED (or REJECTED). */
  status: PlanStatus;
  approved_by: string | null;
  approved_at: string | null;
  status_note: string | null;
  /** task_id -> pinned block_id (hard constraints on re-optimise). */
  pinned_assignments: Record<string, string>;
  audit_log: PlanAuditEntry[];
  /** Planning horizon [plan_start, horizon_end): WEEKLY = 7 days, MONTHLY = 30 days. */
  plan_start?: string | null;
  horizon_end?: string | null;
  /** Rolling re-plans: the approved plan rolled forward, and the frozen period/blocks. */
  rolled_from_plan_id?: string | null;
  frozen_until?: string | null;
  frozen_block_ids?: string[];
}

/** One point of the work-slack trade-off (results/tradeoff.json, means per synthetic scenario). */
export interface TradeoffPoint {
  key: string;
  label: string;
  /** 'ibps_same_work' = IBPS with at least the best baseline's work and the fewest block-hours. */
  kind: 'ibps' | 'ibps_same_work' | 'baseline';
  work_slack_pct?: number;
  work_floor?: string;
  /** Same-work point: mean block-hours freed against the strongest baseline per scenario. */
  block_hours_freed_vs_best_baseline?: number;
  scenarios?: number;
  objective_retention_ratio?: number;
  block_hours: number;
  tasks_scheduled: number;
  priority_fulfilled_pct: number;
  deferred_risk_pct: number;
  clubbed_blocks: number;
  block_hours_freed?: number;
  priority_given_up_pts?: number;
  optimal_runs?: number;
}

/** GET /api/benchmark/tradeoff: synthetic benchmark results, read-only. */
export interface TradeoffResponse {
  description: string;
  synthetic: boolean;
  command: string;
  source: string;
  scenarios: number;
  seed: number;
  tasks_per_scenario: number;
  work_slack_pct: number[];
  block_hours_non_increasing_scenarios: number;
  points: TradeoffPoint[];
}

export type PlanStatus = 'DRAFT' | 'REVIEWED' | 'APPROVED' | 'REJECTED';

export interface PlanAuditEntry {
  timestamp: string;
  actor: string;
  action: string;
  task_id: string | null;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  note: string | null;
}

export interface FeasibleBlockOption {
  block_id: string;
  corridor_id: string;
  line: Line;
  start_time: string;
  end_time: string;
  feasible: boolean;
  is_current: boolean;
  reasons: string[];
}

export interface BaselineSummary {
  strategy: 'siloed' | 'priority_first' | 'round_robin';
  label: string;
  scheduled_tasks_count: number;
  blocks_used_count: number;
  total_block_hours: number;
  metrics: PlanMetrics;
}

export interface PlanComparisonResponse {
  /** The stored (siloed) baseline plan. */
  baseline_plan_id: string;
  optimized_plan_id: string;
  baseline_metrics: PlanMetrics;
  optimized_metrics: PlanMetrics;
  /** One row per KPI; baseline_value is the strongest baseline on that KPI. */
  comparisons: MetricDetail[];
  /** Every baseline strategy compared, in tie-break order. */
  baselines: BaselineSummary[];
  /**
   * 'trimmed' when the optimized plan has flexible block timing: each baseline block is then possessed only
   * from its first task start to its last task end (15-minute grid, at least 1 h, inside a traffic gap).
   */
  baseline_possessions?: 'whole_window' | 'trimmed';
  /** Fewest block hours of any baseline minus optimized total block hours (positive = IBPS uses fewer). */
  possession_hours_saved: number;
  human_in_the_loop_positioning: string;
}

// ─── What-If ─────────────────────────────────────────────────────────────────
export interface EmergencyTaskInput {
  task_id: string;
  department: Department;
  asset_id: string;
  asset_type: string;
  corridor_id: string;
  location: string;
  defect_type: string;
  severity: Severity;
  criticality: number;
  safety_risk: number;
  duration_minutes: number;
  crew_required: number;
  traffic_criticality: number;
  incompatible_tasks: string[];
}

export interface ReplanTaskChange {
  task_id: string;
  action: string;
  previous_block_id: string | null;
  new_block_id: string | null;
  reason: string;
}

export interface ReplanDiffResponse {
  previous_plan_id: string;
  new_plan_id: string;
  emergency_task_id: string;
  tasks_added: ReplanTaskChange[];
  tasks_moved: ReplanTaskChange[];
  tasks_displaced: ReplanTaskChange[];
  tasks_unchanged: string[];
  metric_deltas: MetricDetail[];
}

export interface WhatIfReplanResponse {
  status: string;
  before: PlanResponse;
  after: PlanResponse;
  diff: ReplanDiffResponse;
  kpi_impact: MetricDetail[];
}

// ─── Diagnostics ─────────────────────────────────────────────────────────────
export interface DiagnosticsResponse {
  total_candidate_pairs: number;
  feasible_pairs_count: number;
  rejected_pairs_count: number;
  rejected_reasons_tally: Record<string, number>;
  objective_contributions: Record<string, number>;
  blocks_used_count: number;
  department_combinations_by_block: Record<string, string[]>;
  unscheduled_tasks_diagnostics: Record<string, string[]>;
  solver_wall_time_seconds: number;
  solver_status?: SolverStatus | null;
  optimality_gap_pct?: number | null;
  wall_time_seconds?: number | null;
  model_build_seconds?: number | null;
  objective_value?: number | null;
  num_search_workers?: number | null;
  time_limit_seconds?: number | null;
  human_in_the_loop_positioning: string;
}

// ─── Ingestion & Audit ────────────────────────────────────────────────────────
export interface CleaningCorrection {
  row: number;
  field: string;
  original: string;
  corrected: string;
  reason: string;
}

export interface CleaningWarning {
  row?: number;
  task_id?: string;
  message: string;
}

export interface CleaningRejectedRow {
  row: number;
  task_id?: string;
  block_id?: string;
  train_id?: string;
  reason: string;
}

export interface EntityCleaningReport {
  entity_type: string;
  total_rows: number;
  valid_rows: number;
  auto_corrected_count: number;
  warnings_count: number;
  rejected_count: number;
  corrections: CleaningCorrection[];
  warnings: CleaningWarning[];
  rejected_rows: CleaningRejectedRow[];
}

export interface CleaningReportResponse {
  status: string;
  report?: {
    tasks: EntityCleaningReport;
    blocks?: EntityCleaningReport | null;
    trains?: EntityCleaningReport | null;
    summary: {
      total_tasks_ingested: number;
      total_blocks_available: number;
      total_trains_scheduled: number;
      corrections_count: number;
      warnings_count: number;
      rejected_count: number;
    };
  } | null;
}

export interface IngestCsvResponse {
  status: string;
  message: string;
  report: {
    tasks: EntityCleaningReport;
    blocks?: EntityCleaningReport | null;
    trains?: EntityCleaningReport | null;
    summary: {
      total_tasks_ingested: number;
      total_blocks_available: number;
      total_trains_scheduled: number;
      corrections_count: number;
      warnings_count: number;
      rejected_count: number;
    };
  };
  baseline_plan_id: string | null;
  optimized_plan_id: string | null;
}
