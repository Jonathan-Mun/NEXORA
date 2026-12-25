use crate::execution::conditional::evaluate_condition;
use crate::execution::dependencies::validate_plan;
use crate::execution::execution_context::ExecutionContext;
use crate::recovery::{should_retry, verify_result};
use crate::schema::{AggregatedReport, ExecutionPlan, Subtask, SubtaskRecord, SubtaskStatus, TaskReport, ToolResult};
use crate::tools::permissions::{PermissionGuard, PermissionOutcome};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::Duration;

pub trait ToolExecutor: Sync {
    fn execute(&self, action: &str, instruction: &str, params: &Value) -> ToolResult;
}

pub struct Scheduler {
    max_concurrent: usize,
}

impl Scheduler {
    pub fn new(max_concurrent: usize) -> Self {
        Self { max_concurrent: max_concurrent.max(1) }
    }

    pub fn run(
        &self,
        plan: &ExecutionPlan,
        executor: &dyn ToolExecutor,
        guard: &PermissionGuard,
        cancel_flag: &AtomicBool,
        confirm_cb: &(dyn Fn(&str, &str) -> bool + Sync),
        ctx: &ExecutionContext,
    ) -> Result<AggregatedReport, String> {
        validate_plan(plan)?;

        let mut all_subtasks: HashMap<String, (&str, &Subtask)> = HashMap::new();
        let mut task_deps: HashMap<String, Vec<String>> = HashMap::new();
        let mut task_sub_ids: HashMap<String, Vec<String>> = HashMap::new();
        for t in &plan.tasks {
            task_deps.insert(t.id.clone(), t.depends_on.clone());
            task_sub_ids.insert(t.id.clone(), t.subtasks.iter().map(|s| s.id.clone()).collect());
            for s in &t.subtasks {
                all_subtasks.insert(s.id.clone(), (t.id.as_str(), s));
            }
        }

        let mut records: HashMap<String, SubtaskRecord> = HashMap::new();
        for (sid, (tid, s)) in &all_subtasks {
            records.insert(sid.clone(), SubtaskRecord {
                id: sid.clone(), task_id: (*tid).to_string(), action: s.action.clone(),
                status: SubtaskStatus::Pending, verified: false, attempts: 0, data: Value::Null, error: None,
            });
        }

        loop {
            if cancel_flag.load(Ordering::Relaxed) {
                for rec in records.values_mut() {
                    if !rec.status.is_terminal() {
                        rec.status = SubtaskStatus::Cancelled;
                        rec.error = Some("Annulé par l'utilisateur".into());
                    }
                }
                break;
            }

            let mut blocked_any = true;
            while blocked_any {
                blocked_any = false;
                let snap: HashMap<String, SubtaskStatus> = records.iter().map(|(k, v)| (k.clone(), v.status)).collect();
                for (sid, (tid, s)) in &all_subtasks {
                    if snap[sid] != SubtaskStatus::Pending { continue; }
                    let bad_sub = s.depends_on.iter().any(|d| matches!(snap.get(d), Some(SubtaskStatus::Failed | SubtaskStatus::Blocked | SubtaskStatus::Cancelled)));
                    let bad_task = task_deps.get(*tid).is_some_and(|deps| {
                        deps.iter().any(|dt| task_sub_ids.get(dt).is_some_and(|subs| subs.iter().any(|ds| matches!(snap.get(ds), Some(SubtaskStatus::Failed | SubtaskStatus::Blocked | SubtaskStatus::Cancelled)))))
                    });
                    if bad_sub || bad_task {
                        if let Some(rec) = records.get_mut(sid) {
                            rec.status = SubtaskStatus::Blocked;
                            rec.error = Some("Dépendance non satisfaite".into());
                            blocked_any = true;
                        }
                    }
                }
            }

            let mut ready: Vec<String> = Vec::new();
            let mut skipped_now: Vec<String> = Vec::new();
            for (sid, (tid, s)) in &all_subtasks {
                if records[sid].status != SubtaskStatus::Pending { continue; }
                let subs_ok = s.depends_on.iter().all(|d| records.get(d).is_some_and(|r| r.status == SubtaskStatus::Success));
                let tasks_ok = task_deps.get(*tid).map_or(true, |deps| {
                    deps.iter().all(|dt| task_sub_ids.get(dt).map_or(true, |subs| subs.iter().all(|ds| records.get(ds).is_some_and(|r| matches!(r.status, SubtaskStatus::Success | SubtaskStatus::Skipped)))))
                });
                if subs_ok && tasks_ok {
                    if let Some(cond) = s.condition.as_deref() {
                        if !evaluate_condition(cond, ctx) { skipped_now.push(sid.clone()); continue; }
                    }
                    ready.push(sid.clone());
                }
            }

            for sid in skipped_now {
                if let Some(rec) = records.get_mut(&sid) {
                    rec.status = SubtaskStatus::Skipped;
                    rec.error = Some("Condition non satisfaite".into());
                }
            }
            if ready.is_empty() { break; }

            ready.sort();
            let batch: Vec<(&Subtask, Value)> = ready.into_iter().take(self.max_concurrent)
                .map(|sid| { let (_, s) = all_subtasks[&sid]; (s, ctx.resolve_value(&s.input)) }).collect();

            let batch_results = thread::scope(|scope| {
                let handles: Vec<_> = batch.iter()
                    .map(|(s, resolved_input)| scope.spawn(move || run_one_subtask(*s, resolved_input, executor, guard, confirm_cb, ctx)))
                    .collect();
                handles.into_iter()
                    .map(|h| h.join().unwrap_or_else(|_| ("unknown".into(), SubtaskStatus::Failed, false, 1, Value::Null, Some("panic thread".into()))))
                    .collect::<Vec<_>>()
            });

            for (sid, status, verified, attempts, data, err) in batch_results {
                if status == SubtaskStatus::Success {
                    ctx.set(sid.clone(), data.clone());
                    if let Some((_, s)) = all_subtasks.get(&sid) {
                        if let Some(out_key) = s.output.as_deref() {
                            if !out_key.trim().is_empty() { ctx.set(out_key.to_string(), data.clone()); }
                        }
                    }
                }
                if let Some(rec) = records.get_mut(&sid) {
                    rec.status = status; rec.verified = verified; rec.attempts = attempts; rec.data = data; rec.error = err;
                }
            }
        }

        let mut task_reports = Vec::new();
        let (mut any_ok, mut any_fail, mut any_cancel) = (false, false, false);
        let mut seen_ids = HashSet::new();
        for t in &plan.tasks {
            let mut sub_recs = Vec::new();
            let (mut t_fail, mut t_ok, mut t_cancel) = (false, false, false);
            let mut t_err: Option<String> = None;
            let mut t_retries = 0u32;
            let mut t_last_data = json!({});
            for s in &t.subtasks {
                if seen_ids.insert(s.id.clone()) {
                    let r = records.get(&s.id).cloned().unwrap();
                    if r.attempts > 1 { t_retries += r.attempts - 1; }
                    match r.status {
                        SubtaskStatus::Success => { t_ok = true; t_last_data = r.data.clone(); }
                        SubtaskStatus::Failed | SubtaskStatus::Blocked => { t_fail = true; if t_err.is_none() { t_err = r.error.clone(); } }
                        SubtaskStatus::Cancelled => { t_cancel = true; }
                        _ => {}
                    }
                    sub_recs.push(r);
                }
            }
            let t_status = if t_cancel { any_cancel = true; "cancelled" }
                else if t_fail && t_ok { any_fail = true; any_ok = true; "partially_completed" }
                else if t_fail { any_fail = true; "failed" }
                else { any_ok = true; "success" };
            task_reports.push(TaskReport {
                id: t.id.clone(), objective: t.objective.clone(), status: t_status.to_string(),
                verified: t_status == "success", result: t_last_data, error: t_err, recovery_attempts: t_retries, subtasks: sub_recs,
            });
        }
        let overall = if any_cancel { "cancelled" } else if any_ok && any_fail { "partially_completed" } else if any_fail { "failed" } else { "success" };
        Ok(AggregatedReport { request_id: plan.request_id.clone(), status: overall.to_string(), tasks: task_reports, summary: String::new() })
    }
}

fn run_one_subtask(
    s: &Subtask, resolved_input: &Value, executor: &dyn ToolExecutor, guard: &PermissionGuard,
    confirm_cb: &(dyn Fn(&str, &str) -> bool + Sync), ctx: &ExecutionContext,
) -> (String, SubtaskStatus, bool, u32, Value, Option<String>) {
    match guard.check(&s.action, resolved_input) {
        PermissionOutcome::Block(reason) => return (s.id.clone(), SubtaskStatus::Blocked, false, 1, Value::Null, Some(reason)),
        PermissionOutcome::Confirm(reason) => {
            if !confirm_cb(&s.action, &reason) {
                return (s.id.clone(), SubtaskStatus::Cancelled, false, 1, Value::Null, Some(format!("Confirmation refusée ({reason})")));
            }
        }
        PermissionOutcome::Allow => {}
    }

    let write_key = if matches!(s.action.as_str(), "system.write_file" | "system.move_file" | "system.delete_file") {
        resolved_input.get("path").and_then(Value::as_str).map(|p| p.to_string())
    } else { None };
    if let Some(ref wk) = write_key {
        let mut waited = 0u32;
        while !ctx.try_lock_write(wk) {
            if waited >= 20 { return (s.id.clone(), SubtaskStatus::Blocked, false, 1, Value::Null, Some(format!("Ressource verrouillée: {wk}"))); }
            thread::sleep(Duration::from_millis(50));
            waited += 1;
        }
    }

    // Autorité du Garde : pour une commande libre, on exécute SON argv résolu, pas la chaîne du modèle.
    let mut exec_input = resolved_input.clone();
    if s.action == "system.run_command" {
        match guard.resolve_command(resolved_input) {
            Some((program, args, detached)) => {
                if let Some(obj) = exec_input.as_object_mut() {
                    obj.insert("_resolved".into(), serde_json::json!({"program": program, "args": args, "detached": detached}));
                }
            }
            None => {
                if let Some(ref wk) = write_key { ctx.release_write(wk); }
                return (s.id.clone(), SubtaskStatus::Blocked, false, 1, Value::Null, Some("Commande non résolue par le Garde".into()));
            }
        }
    }
    let mut attempts = 0u32;
    let max_retries = s.retry_policy.max_retries.min(5);
    let out = loop {
        attempts += 1;
        let mut res = executor.execute(&s.action, &s.instruction, &exec_input);
        verify_result(&s.action, s.verification.as_deref(), &mut res);
        if res.ok { break (s.id.clone(), SubtaskStatus::Success, res.verified, attempts, res.data, None); }
        if should_retry(attempts - 1, max_retries, &res) { thread::sleep(Duration::from_millis(s.retry_policy.backoff_ms)); continue; }
        break (s.id.clone(), SubtaskStatus::Failed, false, attempts, res.data, res.error);
    };
    if let Some(ref wk) = write_key { ctx.release_write(wk); }
    out
}
