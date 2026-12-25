use nexora_core::execution::dependencies::validate_plan;
use nexora_core::execution::execution_context::ExecutionContext;
use nexora_core::execution::scheduler::{Scheduler, ToolExecutor};
use nexora_core::schema::{ExecutionMode, ExecutionPlan, RetryPolicy, Subtask, Task, ToolResult};
use nexora_core::storage::Database;
use nexora_core::tools::permissions::PermissionGuard;
use serde_json::{json, Value};
use std::sync::atomic::AtomicBool;
use std::sync::Mutex;

struct FakeExecutor { fail_once: Mutex<bool> }

impl ToolExecutor for FakeExecutor {
    fn execute(&self, action: &str, _instruction: &str, params: &Value) -> ToolResult {
        match action {
            "system.find_files" => ToolResult { ok: true, action: action.into(), data: json!({"items": ["/home/user/Videos/zero_ep1.mp4", "/home/user/Videos/zero_ep2.mp4"], "count": 2}), verified: true, error: None, recoverable: false, duration_ms: 5 },
            "media.play_video" => ToolResult { ok: true, action: action.into(), data: json!({"playing": params.get("path").cloned().unwrap_or(Value::Null)}), verified: true, error: None, recoverable: false, duration_ms: 5 },
            "browser.download" => {
                let mut f = self.fail_once.lock().unwrap();
                if *f { *f = false; return ToolResult { ok: false, action: action.into(), data: Value::Null, verified: false, error: Some("HTTP 503 temporaire".into()), recoverable: true, duration_ms: 5 }; }
                ToolResult { ok: true, action: action.into(), data: json!({"path": "/tmp/paper.pdf", "exists": true}), verified: true, error: None, recoverable: false, duration_ms: 5 }
            }
            "system.fail_hard" => ToolResult { ok: false, action: action.into(), data: Value::Null, verified: false, error: Some("introuvable".into()), recoverable: false, duration_ms: 5 },
            _ => ToolResult { ok: true, action: action.into(), data: json!({"ok": true}), verified: true, error: None, recoverable: false, duration_ms: 1 },
        }
    }
}

fn guard() -> PermissionGuard { PermissionGuard::from_toml("[folders]\n[commands]\n[apps]\n").unwrap().with_extra_allowed(&["media.play_video", "system.fail_hard", "noop", "x", "y"]) }

#[test]
fn detects_dependency_cycle() {
    let plan = ExecutionPlan {
        request_id: "r1".into(), original_prompt: "test".into(), mode: "plan".into(), direct_reply: None,
        tasks: vec![Task {
            id: "t1".into(), objective: "cycle".into(), execution_mode: ExecutionMode::Sequential, depends_on: vec![],
            subtasks: vec![
                Subtask { id: "a".into(), action: "x".into(), instruction: "".into(), depends_on: vec!["b".into()], input: json!({}), output: None, tool_requirements: vec![], condition: None, verification: None, retry_policy: RetryPolicy::default() },
                Subtask { id: "b".into(), action: "y".into(), instruction: "".into(), depends_on: vec!["a".into()], input: json!({}), output: None, tool_requirements: vec![], condition: None, verification: None, retry_policy: RetryPolicy::default() },
            ],
        }],
    };
    assert!(validate_plan(&plan).is_err());
}

#[test]
fn passes_data_checks_condition_and_isolates_failure() {
    let plan = ExecutionPlan {
        request_id: "req_01".into(), original_prompt: "test".into(), mode: "plan".into(), direct_reply: None,
        tasks: vec![
            Task { id: "t1".into(), objective: "find and play".into(), execution_mode: ExecutionMode::Sequential, depends_on: vec![], subtasks: vec![
                Subtask { id: "s1".into(), action: "system.find_files".into(), instruction: "".into(), depends_on: vec![], input: json!({"pattern": "zero"}), output: Some("videos".into()), tool_requirements: vec![], condition: None, verification: None, retry_policy: RetryPolicy::default() },
                Subtask { id: "s2".into(), action: "media.play_video".into(), instruction: "".into(), depends_on: vec!["s1".into()], input: json!({"path": "$videos.items[0]"}), output: None, tool_requirements: vec![], condition: Some("count_gt_zero:$videos.items".into()), verification: None, retry_policy: RetryPolicy::default() },
            ]},
            Task { id: "t2".into(), objective: "retry download".into(), execution_mode: ExecutionMode::Sequential, depends_on: vec![], subtasks: vec![
                Subtask { id: "d1".into(), action: "browser.download".into(), instruction: "".into(), depends_on: vec![], input: json!({"url": "https://example.org/p.pdf"}), output: None, tool_requirements: vec![], condition: None, verification: None, retry_policy: RetryPolicy { max_retries: 2, backoff_ms: 1 } },
            ]},
            Task { id: "t3".into(), objective: "isolated fail".into(), execution_mode: ExecutionMode::Sequential, depends_on: vec![], subtasks: vec![
                Subtask { id: "f1".into(), action: "system.fail_hard".into(), instruction: "".into(), depends_on: vec![], input: json!({}), output: None, tool_requirements: vec![], condition: None, verification: None, retry_policy: RetryPolicy { max_retries: 0, backoff_ms: 0 } },
                Subtask { id: "f2".into(), action: "noop".into(), instruction: "".into(), depends_on: vec!["f1".into()], input: json!({}), output: None, tool_requirements: vec![], condition: None, verification: None, retry_policy: RetryPolicy::default() },
            ]},
        ],
    };
    let report = Scheduler::new(3).run(&plan, &FakeExecutor { fail_once: Mutex::new(true) }, &guard(), &AtomicBool::new(false), &|_, _| true, &ExecutionContext::new()).unwrap();
    assert_eq!(report.status, "partially_completed");
    assert_eq!(report.tasks[0].status, "success");
    assert_eq!(report.tasks[1].status, "success");
    assert_eq!(report.tasks[1].recovery_attempts, 1);
    assert_eq!(report.tasks[2].status, "failed");
    assert_eq!(report.tasks[2].subtasks[1].status.as_str(), "blocked");
    Database::open_in_memory().unwrap().save_report("test", &report).unwrap();
}

#[test]
fn unknown_actions_are_blocked_by_default() {
    use nexora_core::tools::permissions::PermissionOutcome;
    let g = PermissionGuard::from_toml("[folders]\n[commands]\n[apps]\n").unwrap();
    assert!(matches!(g.check("system.format_disk", &json!({})), PermissionOutcome::Block(_)));
    assert!(matches!(g.check("system.find_files", &json!({})), PermissionOutcome::Allow));
    assert!(matches!(g.check("system.move_file", &json!({"src": "/a/b"})), PermissionOutcome::Confirm(_)));
}

#[test]
fn guard_resolves_exact_argv_and_blocks_unresolvable() {
    let g = PermissionGuard::from_toml("[folders]\n[commands]\n[apps]\n").unwrap();
    let (prog, args, _) = g.resolve_command(&json!({"command": "echo bonjour"})).expect("résolu");
    assert_eq!(prog, "echo");
    assert_eq!(args, vec!["bonjour".to_string()]);
    // enchaînement : le Garde ré-émet un script entièrement quoté via /bin/sh -c
    let (prog, args, _) = g.resolve_command(&json!({"command": "echo a | wc -c"})).expect("pipeline résolu");
    assert_eq!(prog, "/bin/sh");
    assert_eq!(args[0], "-c");
    assert!(g.resolve_command(&json!({"command": "echo $(whoami)"})).is_none());
    assert!(g.resolve_command(&json!({"command": ""})).is_none());
}

#[test]
fn scripts_processes_and_app_close_need_confirmation() {
    use nexora_core::tools::permissions::PermissionOutcome;
    let g = PermissionGuard::from_toml("[folders]\n[commands]\n[apps]\n").unwrap();
    assert!(matches!(g.check("system.run_script", &json!({"interpreter": "bash", "script": "echo ok"})), PermissionOutcome::Confirm(_)));
    assert!(matches!(g.check("system.run_script", &json!({"interpreter": "perl", "script": "x"})), PermissionOutcome::Block(_)));
    assert!(matches!(g.check("system.run_script", &json!({"interpreter": "bash", "script": "rm -rf / --no-preserve-root"})), PermissionOutcome::Block(_)));
    assert!(matches!(g.check("system.process_action", &json!({"pid": 42})), PermissionOutcome::Confirm(_)));
    assert!(matches!(g.check("app.close", &json!({"app": "firefox"})), PermissionOutcome::Confirm(_)));
    for a in ["documents.read", "system.battery", "network.status", "files.duplicate_search"] {
        assert!(matches!(g.check(a, &json!({})), PermissionOutcome::Allow), "{a}");
    }
}
