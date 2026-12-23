use nexora_core::communication::python_client::PythonWorkerClient;
use nexora_core::execution::execution_context::ExecutionContext;
use nexora_core::execution::scheduler::{Scheduler, ToolExecutor};
use nexora_core::monitoring::log_event;
use nexora_core::schema::{AggregatedReport, ExecutionPlan, ToolResult};
use nexora_core::storage::Database;
use nexora_core::tools::permissions::PermissionGuard;
use serde_json::{json, Value};
use std::io::{self, BufRead, Write};
use std::path::PathBuf;
use std::sync::atomic::AtomicBool;
use std::time::Instant;

struct WorkerToolExecutor<'a> { worker: &'a PythonWorkerClient, execute_real: bool }

impl<'a> ToolExecutor for WorkerToolExecutor<'a> {
    fn execute(&self, action: &str, instruction: &str, params: &Value) -> ToolResult {
        let t0 = Instant::now();
        let res = self.worker.call("execute_tool", json!({"action": action, "instruction": instruction, "params": params, "dry_run": !self.execute_real}));
        let dur = t0.elapsed().as_millis() as u64;
        match res {
            Ok(v) => ToolResult {
                ok: v.get("ok").and_then(Value::as_bool).unwrap_or(false),
                action: action.to_string(),
                data: v.get("data").cloned().unwrap_or(Value::Null),
                verified: v.get("verified").and_then(Value::as_bool).unwrap_or(false),
                error: v.get("error").and_then(Value::as_str).map(String::from),
                recoverable: v.get("recoverable").and_then(Value::as_bool).unwrap_or(false),
                duration_ms: dur,
            },
            Err(e) => ToolResult { ok: false, action: action.to_string(), data: Value::Null, verified: false, error: Some(e), recoverable: false, duration_ms: dur },
        }
    }
}

fn find_repo_root() -> PathBuf {
    std::env::var("NEXORA_ROOT").map(PathBuf::from).unwrap_or_else(|_| std::env::current_dir().unwrap_or_else(|_| PathBuf::from(".")))
}

fn prompt_confirm(action: &str, reason: &str) -> bool {
    eprint!("Confirmation requise pour [{action}] ({reason}) — continuer ? [o/N] : ");
    let _ = io::stderr().flush();
    let mut line = String::new();
    if io::stdin().read_line(&mut line).is_ok() {
        return matches!(line.trim().to_lowercase().as_str(), "o" | "oui" | "y" | "yes");
    }
    false
}

fn run_turn(
    prompt: &str, worker: &PythonWorkerClient, guard: &PermissionGuard, scheduler: &Scheduler, db: &Database,
    ctx: &ExecutionContext, execute_real: bool, show_events: bool, plan_only: bool, history: &mut Vec<Value>,
) -> Result<String, String> {
    let t0 = Instant::now();
    log_event(show_events, "plan", "Appel du planificateur Python (JSON strict)");
    let plan_val = worker.call("plan", json!({
        "prompt": prompt,
        "history": history.iter().rev().take(8).rev().cloned().collect::<Vec<_>>(),
        "state": {"last_url": ctx.get("last_url"), "last_downloaded_files": ctx.get("last_downloaded_files")}
    }))?;
    let plan: ExecutionPlan = serde_json::from_value(plan_val.clone()).map_err(|e| format!("Plan JSON invalide reçu de Python: {e}"))?;
    if plan_only { return Ok(serde_json::to_string_pretty(&plan_val).unwrap_or_default()); }
    if plan.mode == "chat" && plan.tasks.is_empty() {
        let reply = plan.direct_reply.unwrap_or_else(|| "Je suis prêt. Que veux-tu que je fasse ?".to_string());
        history.push(json!({"role": "user", "content": prompt}));
        history.push(json!({"role": "assistant", "content": reply}));
        return Ok(reply);
    }
    log_event(show_events, "execute", &format!("{} tâche(s) transmise(s) au moteur Rust", plan.tasks.len()));
    let exec = WorkerToolExecutor { worker, execute_real };
    let cancel = AtomicBool::new(false);
    let mut report: AggregatedReport = scheduler.run(&plan, &exec, guard, &cancel, &prompt_confirm, ctx)?;
    log_event(show_events, "synthesize", &format!("Statut agrégé: {} ({} ms)", report.status, t0.elapsed().as_millis()));
    let synth_val = worker.call("synthesize", json!({"prompt": prompt, "report": report}))?;
    report.summary = synth_val.get("reply").and_then(Value::as_str).unwrap_or("Opération terminée.").to_string();
    let _ = db.save_report(prompt, &report);
    history.push(json!({"role": "user", "content": prompt}));
    history.push(json!({"role": "assistant", "content": report.summary}));
    Ok(report.summary)
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let execute_real = args.iter().any(|a| a == "--execute");
    let show_events = args.iter().any(|a| a == "--show-events");
    let plan_only = args.iter().any(|a| a == "--plan-only");
    let root = find_repo_root();
    let commands_toml = std::fs::read_to_string(root.join("config/commands.toml")).unwrap_or_else(|_| "[folders]\n[commands]\n[apps]\n".to_string());
    let guard = PermissionGuard::from_toml(&commands_toml).expect("config/commands.toml invalide");
    let db = Database::open(&root.join("storage/database/nexora.db")).expect("SQLite indisponible");
    let python_bin = std::env::var("NEXORA_PYTHON").unwrap_or_else(|_| "python3".to_string());
    let python_src = root.join("intelligence-python/src").to_string_lossy().to_string();
    let worker = PythonWorkerClient::new(python_bin, python_src, root.to_string_lossy().to_string());
    let scheduler = Scheduler::new(4);
    let ctx = ExecutionContext::new();
    let mut history: Vec<Value> = Vec::new();
    println!("NEXORA V1 (Rust Core + Python Intelligence) — mode={}", if execute_real { "EXÉCUTION RÉELLE" } else { "DRY-RUN" });
    println!("Tapez 'quit' pour quitter.");
    let stdin = io::stdin();
    loop {
        print!("nexora> ");
        let _ = io::stdout().flush();
        let mut line = String::new();
        if stdin.lock().read_line(&mut line).unwrap_or(0) == 0 { break; }
        let prompt = line.trim();
        if prompt.is_empty() { continue; }
        if matches!(prompt, "quit" | "exit") { break; }
        match run_turn(prompt, &worker, &guard, &scheduler, &db, &ctx, execute_real, show_events, plan_only, &mut history) {
            Ok(reply) => println!("{reply}"),
            Err(err) => eprintln!("[ERREUR] {err}"),
        }
    }
}
