export type AgentName =
  | 'classifier'
  | 'execution'
  | 'investigator'
  | 'repair'
  | 'language'
  | 'vision'
  | 'browser';

export interface TaskEnvelope {
  request_id: string;
  task_id: string;
  parent_task_id: string | null;
  agent: AgentName;
  action: string;
  objective: string;
  payload: Record<string, unknown>;
  dependencies: string[];
  priority: 'low' | 'normal' | 'high' | 'critical';
  status: 'pending' | 'running' | 'awaiting_confirmation' | 'awaiting_info' | 'completed' | 'failed' | 'cancelled';
}

export interface NeedsInfoRequest {
  question: string;
  missing_fields: string[];
  resume_context?: Record<string, unknown>;
}

export interface ResultEnvelope {
  request_id: string;
  task_id: string;
  agent: string;
  status: 'success' | 'failed' | 'blocked' | 'cancelled' | 'needs_info';
  claimed_by_agent: Record<string, unknown>;
  verified_by_system: boolean;
  objective_reached: boolean;
  error: string | null;
  needs_info?: NeedsInfoRequest | null;
}

export interface ModelCallRecord {
  call_id: string;
  request_id: string;
  task_id: string | null;
  model_role: string;
  provider: string;
  model: string;
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';
  latency_ms: number | null;
  tokens_in: number | null;
  tokens_out: number | null;
}
