// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Shapes returned by /playground/api (hand-kept in step with playground/api/*.py).
import type { NwError } from '../ui';

export interface Status {
  version: string;
  multitenancy: boolean;
  default_tenant: string;
  mcp_transport: 'in-process' | 'proxy';
  claude_available: boolean;
  llm_models: { id: string; label: string }[];
  repo: string;
  /** `deployed`: a shared server with sign-in and no Claude Code (playground.mode). */
  mode?: PlaygroundMode;
}

export type PlaygroundMode = 'local' | 'deployed';

/** A tenant (`GET /tenants`): created in the playground, or known through its configs. */
export interface TenantRow {
  id: string;
  connectors: Record<string, string[]>;
  enabled?: boolean;
  /** False until its first connector config: only then can it be switched off. */
  has_configs?: boolean;
}

export type SetupStatus = 'ready' | 'not_configured' | 'not_set_up';
export interface ConnectorSummary {
  id: string; name: string; description: string; category: string; monogram: string;
  action_count: number; status: SetupStatus; configs: string[];
  /** Which of `configs` is the tenant's default. */
  default_config?: string | null;
  /** How many of `configs` passed Test connection (and are unchanged since). */
  ready_configs?: number;
  /** How many of `configs` failed their last Test connection (and are unchanged since). */
  failed_configs?: number;
}
export interface ActionSummary {
  name: string; title: string; summary: string; method: string | null; read_only: boolean; hidden_by?: string;
}
export interface ConfigTest {
  passed: boolean; live: boolean; stage: string; error_code: string | null; message: string | null; tested_at: string;
  error?: NwError;
}
export interface ConfigEntry { name: string; default: boolean; doc: Record<string, any>; test: ConfigTest | null; ready: boolean }
export interface ConfigFields {
  settings: { key: string; label: string; default: unknown; required: boolean }[];
  secrets: { key: string; label: string; required: boolean; one_of: string[] }[];
  auth_provider: string | null;
  auth_template: Record<string, unknown>;
  auth_schemes_template: Record<string, Record<string, unknown>>;
}
export interface ConnectorDetail {
  connector: Omit<ConnectorSummary, 'status' | 'configs'>;
  config_fields: ConfigFields;
  configs: ConfigEntry[];
  actions: { connector_id: string; total: number; offset: number; items: ActionSummary[]; profile: string | null };
  editable: boolean;
}
export interface ActionSchema {
  connector_id: string; action: string; title: string; description: string; method: string | null; read_only: boolean;
  input_schema: JsonSchema; output_schema: JsonSchema;
}
export type JsonSchema = Record<string, any>;
export interface RunActionResult {
  response: { success: boolean; data?: unknown; error_code?: string; message?: string; trace_id: string };
  duration_ms: number; config_used: string | null; tenant: string; error: NwError | null;
}

// ---- circuits --------------------------------------------------------------------------
export type Ref = { $ref: string };
export type Tpl = { $template: string };
export type Value = unknown;
export type Port = 'ok' | 'error' | 'true' | 'false';
export type CondOp = 'equals' | 'not equals' | 'is empty' | 'is not empty' | 'greater than' | 'contains';
export interface StepDef {
  id: string;
  kind: 'connector' | 'llm' | 'condition' | 'transform';
  title?: string;
  connector_id?: string;
  action?: string | null;
  config?: string;
  model?: string;
  inputs?: Record<string, Value>;
  on_error?: 'stop' | 'error_output';
  match?: 'all' | 'any';
  rules?: { left: string; op: CondOp; right?: string }[];
  fields?: Record<string, Value>;
  /** LLM step: the instruction, with optional {{ ctx… }} placeholders. The model also gets ctx. */
  prompt?: string;
  /** LLM step: `text` gives output.text, `json` parses the reply into output.data. */
  reply?: 'text' | 'json';
  /** LLM step: a JSON Schema a `json` reply must match (kept from extract steps saved before prompts). */
  schema?: Record<string, unknown>;
}
export interface TriggerInput { key: string; type: string; required: boolean }
export interface CircuitDef {
  trigger: { kind: 'manual'; inputs: TriggerInput[] };
  steps: StepDef[];
  edges: { from: string; port: Port; to: string }[];
  layout: Record<string, { x: number; y: number }>;
}
export interface Circuit {
  id: string; name: string; version: number; created_at: string; updated_at: string;
  step_count: number; connectors: string[]; definition: CircuitDef; running?: string | null;
}
export interface CircuitRow extends Omit<Circuit, 'definition'> { last_run: RunSummary | null }
export type RunStatus = 'running' | 'succeeded' | 'failed' | 'cancelled';
export type StepStatus = 'waiting' | 'running' | 'ok' | 'failed' | 'skipped' | 'not_run';
export interface RunSummary {
  id: string; circuit_id: string; number: number; status: RunStatus; tenant: string; inputs: Record<string, unknown>;
  retry_of: string | null; from_step: string | null; handled_errors: number; failed_step: string | null;
  message: string | null; started_at: string; finished_at: string | null;
}
export interface StepRun {
  step_id: string; ord: number; status: StepStatus; started_at: string | null; finished_at: string | null;
  duration_ms: number | null; inputs: Record<string, unknown> | null; output: unknown; error: NwError | null;
  result: boolean | null; handled: boolean; config_used: string | null; trace_id: string | null;
  reused_from_run: string | null; note: string | null;
}
export interface Run extends RunSummary { definition: CircuitDef; steps: StepRun[] }
export interface Template { id: string; name: string; description: string; step_count: number; connectors: string[] }
export interface Issue { step: string | null; kind: string; message: string; blocking: boolean }
export interface RetryPlan { possible: boolean; reason: string | null; reuse: string[]; rerun: { step: string; why: string }[] }

// ---- chat ------------------------------------------------------------------------------
/** What a content safety check found (server: prompt injection, hidden text…; browser: active code). */
export interface SafetyFinding {
  kind: 'prompt_injection' | 'hidden_text' | 'active_code' | 'exfiltration';
  severity: 'high' | 'medium'; label: string; excerpt: string;
}
export interface ToolCall {
  id: string; message_id: string; tool: string; connector_id: string | null; action: string | null;
  tenant: string; config: string | null; input: unknown; output: unknown; error: NwError | null;
  /** The server's scan of the output (empty when clean or not scanned yet). */
  safety?: SafetyFinding[];
  status: 'running' | 'ok' | 'failed'; duration_ms: number | null; created_at: string;
}
export interface ChatMessage {
  id: string; role: 'user' | 'assistant' | 'system'; tenant: string | null; text: string;
  attachments: { name: string; size: number; safety?: SafetyFinding[] }[]; tokens: number | null;
  status: 'working' | 'done' | 'stopped' | 'failed'; created_at: string; tool_calls: ToolCall[];
}
export interface Chat {
  id: string; title: string; model: string | null; connector_switches: Record<string, boolean>;
  /** Config picked per connector, per tenant ({tenant: {connector: config}}); none = the default. */
  connector_configs?: Record<string, Record<string, string>>;
  created_at: string; updated_at: string; working: boolean; transport: string; messages: ChatMessage[];
}
export interface ModelOption { id: string; label: string; provider: string; model: string; note: string | null; source: string }
/** A provider type (Groq, OpenAI, …, Ollama). */
export interface ModelKind { kind: string; label: string; endpoint: string; editable: boolean; needs_key: boolean }
export type ProviderStatus = 'ok' | 'fail' | 'untested';
/**
 * A provider saved in AI models. `catalog` is what the service lists; `models` the ones turned on
 * for the pickers (may include ids it didn't list). The API key never comes back, only `key_hint`.
 */
export interface ModelConnection {
  id: string; name: string; kind: string; endpoint: string;
  models: string[]; catalog: string[];
  status: ProviderStatus; checked_at: string | null;
  has_key: boolean; key_hint: string | null;
}
/** A CLI on the playground server used with its own login (today Claude Code). Models are `claude/<model>`. */
export interface CliConnection {
  id: 'claude'; label: string;
  installed: boolean; binary: string | null; version: string | null;
  models: string[]; catalog: string[];
  status: ProviderStatus; detail: string | null; checked_at: string | null;
}
/** The one read every model picker shares (`GET /models`). */
export interface Models {
  options: ModelOption[]; default: string | null;
  kinds: ModelKind[];
  local_models: ModelConnection[];
  /** Claude Code connection (status, models on). */
  cli: CliConnection[];
  /** The Claude Code models turned on (`claude/<model>`), run with the server's Claude Code login. */
  claude: { id: string; label: string }[];
  claude_available: boolean;
  mode?: PlaygroundMode;
}

// ---- builds ----------------------------------------------------------------------------
export interface BuildCheck { id: string; label: string; status: 'passed' | 'failed' | 'running'; detail?: string; fix?: string | null }
/** What an exported connector file holds (`nw_cli/bundle.py`). `problems` stop the import. */
export interface ConnectorBundle {
  connector_id: string; version: string; exported_with: string; entry: Record<string, unknown>; secrets: string[];
  file_count: number; exists: boolean; installed_version: string | null; problems: string[]; warnings: string[];
}
export interface Build {
  id: string; kind: 'cli' | 'ai' | 'import'; connector_id: string; stage: string; status: string; busy: boolean;
  /** Steps the server allows now (its build-flow table), plus `cancel` / `discard`. */
  can?: string[];
  created_at: string; updated_at: string; finished_at: string | null; cost_usd: number | null; duration_ms: number | null;
  touched: string[]; log: string[];
  /** When the current or last Generate / Test / Publish run started (ISO). */
  run_started_at?: string | null;
  options: { wiring: boolean; mcp: boolean; wheels: boolean; replace: boolean };
  /** `url` specs are downloaded by nw gen-all itself (with any files they refer to); no size. */
  spec: { filename: string; size: number | null; source: string; url?: string } | null;
  command: string | null;
  actions: { name: string; method: string | null; path: string | null; tags: string[]; summary: string }[];
  expose: { profile: string; select: string[]; exclude: string[]; count: number; total: number; hint: string } | null;
  checks: BuildCheck[]; not_checked: { id: string; label: string; reason: string }[];
  gate: { ok: boolean; message: string | null } | null; checks_passed: boolean | null;
  /** Spec host the egress allowlist refused (`NW_REST_ALLOWED_HOSTS`); the user can add it and re-run. */
  blocked_host?: string | null;
  /** Spec defects the generator fixed itself (`report.json` → `repairs`). */
  repairs?: { rule: string; where?: string; reason?: string; before?: unknown; after?: unknown; more?: number }[];
  publish: { tenants: string[]; published_at: string; restart_note: string; profile_hint: string | null } | null;
  discard?: { reverted: string[]; skipped: string[]; note: string | null };
  error: string | null;
  // AI
  resources?: { name: string; size: number; kind: string; status: 'waiting' | 'reading' | 'done'; findings: string[]; url?: string }[];
  links?: { url: string; file: string }[];
  notes?: string; model?: string;
  review?: {
    summary?: string;
    coverage?: { area: string; level: 'good' | 'partial' | 'missing'; note?: string }[];
    questions?: { id: string; question: string; reason?: string; options: { value: string; label: string }[]; allow_free?: boolean }[];
  } | null;
  answers?: Record<string, string>; let_agent_decide?: boolean;
  checklist?: string[];
  left_out?: { name: string; why: string }[]; pending_actions?: { leave_out: string[]; restore: string[] } | null;
  summary?: string;
}
