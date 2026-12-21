use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum TaskStatus {
    Pending,
    Running,
    AwaitingConfirmation,
    AwaitingInfo,
    Completed,
    Failed,
    Cancelled,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum TaskPriority {
    Low,
    Normal,
    High,
    Critical,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TaskEnvelope {
    pub request_id: String,
    pub task_id: String,
    pub parent_task_id: Option<String>,
    pub agent: String,
    pub action: String,
    pub objective: String,
    pub payload: Value,
    pub dependencies: Vec<String>,
    pub priority: TaskPriority,
    pub status: TaskStatus,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ResultEnvelope {
    pub request_id: String,
    pub task_id: String,
    pub agent: String,
    pub status: String,
    pub claimed_by_agent: Value,
    pub verified_by_system: bool,
    pub objective_reached: bool,
    pub error: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub needs_info: Option<Value>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ModelCallRecord {
    pub call_id: String,
    pub request_id: String,
    pub task_id: Option<String>,
    pub model_role: String,
    pub provider: String,
    pub model: String,
    pub status: String,
    pub latency_ms: Option<u64>,
    pub tokens_in: Option<u64>,
    pub tokens_out: Option<u64>,
}
