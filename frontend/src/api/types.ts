export interface User {
  id: string;
  email: string;
  full_name: string;
  role: "ADMIN" | "ENGINEER" | "VIEWER";
}

export interface Project {
  id: string;
  name: string;
  description: string;
  industry: string;
  source_system: string;
  target_system: string;
  status: string;
  business_context: string;
  files?: number;
  batches?: number;
  migrated?: number;
  created_at?: string;
}

export interface SourceFile {
  id: string;
  original_filename: string;
  size_bytes: number;
  encoding: string;
  encoding_confidence: number;
  content_sha256: string;
  sheet_names: string[];
  version: number;
  status: string;
  duplicate: boolean;
  uploaded_at: string;
}

export interface SourceField {
  name: string;
  index: number;
  inferred_type: string;
  nullable: boolean;
  type_confidence: number;
  samples: string[];
}

export interface SourceSchema {
  id: string;
  source_file_id: string;
  sheet_name: string;
  version: number;
  row_count: number;
  column_count: number;
  fields: SourceField[];
  file?: SourceFile;
}

export interface TargetField {
  name: string;
  type: string;
  required: boolean;
  description?: string;
  enum?: string[] | null;
  max_length?: number | null;
  pii?: boolean;
}

export interface TargetSchema {
  id: string;
  industry: string;
  entity: string;
  name: string;
  physical_table: string;
  fields: TargetField[];
  natural_key: string[];
}

export interface Mapping {
  id: string;
  source_field: string | null;
  target_field: string;
  status: string;
  method: string;
  confidence: number;
  business_meaning: string;
  reason: string;
  requires_confirmation: boolean;
  reviewed_at?: string | null;
}

export interface ProfileColumn {
  name: string;
  inferred_type: string;
  null_count: number;
  null_ratio: number;
  unique_count: number;
  duplicate_count: number;
  top_values: { value: string; count: number }[];
  length: { min: number; p50: number; p95: number; max: number; avg: number };
  format_anomalies: { count: number; ratio: number; samples: string[] };
  samples: string[];
}

export interface Profile {
  source_schema_id: string;
  total_rows: number;
  column_count: number;
  columns: ProfileColumn[];
}

export interface TransformRule {
  id: string;
  target_field: string;
  name: string;
  rule_type: string;
  config: Record<string, unknown>;
  priority: number;
  version: number;
  status: string;
  rationale: string;
}

export interface ValidationRule {
  id: string;
  code: string;
  name: string;
  rule_type: string;
  target_fields: string[];
  config: Record<string, unknown>;
  severity: string;
  message_template: string;
  version: number;
  status: string;
}

export interface ValidationRun {
  id: string;
  rows_total: number;
  rows_passed: number;
  rows_failed: number;
  rows_quarantined: number;
  duration_ms: number;
  summary: {
    failures_by_rule?: Record<string, number>;
    by_severity?: Record<string, number>;
  };
  created_at: string;
}

export interface ValidationResult {
  id: string;
  severity: string;
  status: string;
  message: string;
  details: Record<string, unknown>;
  rule_code?: string;
  rule_name?: string;
  rule_type?: string;
  row_number?: number;
  row_data?: Record<string, string>;
  is_quarantined: boolean;
}

export interface Batch {
  id: string;
  batch_no: number;
  status: string;
  total_records: number;
  succeeded: number;
  updated: number;
  failed: number;
  skipped: number;
  quarantined: number;
  retry_count: number;
  idempotency_key: string;
  checkpoint: Record<string, unknown>;
  dry_run: boolean;
  error_summary: { failures?: { row_number: number; error: string }[] };
  started_at?: string | null;
  finished_at?: string | null;
  created_at?: string;
  report?: Report | null;
}

export interface Report {
  counts: Record<string, number>;
  identity: { formula: string; accounted: number; difference: number; ok: boolean };
  primary_key_check: { expected: number; actual: number; missing_count: number; extra_count: number; ok: boolean };
  field_level_diff: {
    fields_checked: number;
    fields_with_mismatch: string[];
    details: { field: string; mismatched_rows: number }[];
    ok: boolean;
  };
  relationship_check: { rule: string; field: string; reference: string; orphan_rows: number }[];
  amount_check: { field: string; source_total: string; target_total: string; difference: string }[];
  duplicate_check: { duplicate_natural_keys: number };
}

export interface DashboardSummary {
  projects: number;
  batches_total: number;
  records_migrated: number;
  quarantined_records: number;
  success_rate: number | null;
  recent_batches: {
    id: string;
    batch_no: number;
    project_name: string;
    status: string;
    succeeded: number;
    failed: number;
    quarantined: number;
    finished_at: string | null;
  }[];
  status_distribution: Record<string, number>;
  ai: { provider: string; enabled: boolean; mode: string };
}

export interface Lineage {
  target_record_id: string;
  target_table: string;
  source: {
    file: string | null;
    sheet: string | null;
    row_number: number | null;
    source_record_id: string;
    row_data: Record<string, string> | null;
  };
  mappings: { source_field: string; target_field: string; method: string; confidence: number }[];
  rules_applied: { target_field: string; rule_type: string; version: number }[];
  validation: { rule: string; severity: string; status: string; message: string }[];
  batch: { batch_no: number | null; status: string | null; finished_at: string | null };
  target_record: Record<string, string> | null;
}
