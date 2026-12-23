use crate::schema::ExecutionPlan;
use std::collections::{HashMap, HashSet};

pub fn validate_plan(plan: &ExecutionPlan) -> Result<(), String> {
    if plan.request_id.trim().is_empty() { return Err("request_id vide".into()); }
    let mut sub_ids: HashSet<String> = HashSet::new();
    let mut task_ids: HashSet<String> = HashSet::new();
    for t in &plan.tasks {
        if !task_ids.insert(t.id.clone()) { return Err(format!("ID de tâche dupliqué: {}", t.id)); }
        for s in &t.subtasks {
            if !sub_ids.insert(s.id.clone()) { return Err(format!("ID de sous-tâche dupliqué: {}", s.id)); }
        }
    }
    let mut adj: HashMap<String, Vec<String>> = HashMap::new();
    for t in &plan.tasks {
        for dep in &t.depends_on {
            if !task_ids.contains(dep) { return Err(format!("Dépendance de tâche inconnue: {} -> {}", t.id, dep)); }
        }
        for s in &t.subtasks {
            for dep in &s.depends_on {
                if !sub_ids.contains(dep) { return Err(format!("Dépendance de sous-tâche inconnue: {} -> {}", s.id, dep)); }
            }
            adj.insert(s.id.clone(), s.depends_on.clone());
        }
    }
    let mut visiting = HashSet::new();
    let mut visited = HashSet::new();
    for id in adj.keys() {
        if has_cycle(id, &adj, &mut visiting, &mut visited) {
            return Err(format!("Cycle de dépendances détecté autour de {id}"));
        }
    }
    Ok(())
}

fn has_cycle(node: &str, adj: &HashMap<String, Vec<String>>, visiting: &mut HashSet<String>, visited: &mut HashSet<String>) -> bool {
    if visited.contains(node) { return false; }
    if !visiting.insert(node.to_string()) { return true; }
    if let Some(deps) = adj.get(node) {
        for d in deps {
            if has_cycle(d, adj, visiting, visited) { return true; }
        }
    }
    visiting.remove(node);
    visited.insert(node.to_string());
    false
}
