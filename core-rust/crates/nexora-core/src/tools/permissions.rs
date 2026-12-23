use pilote_guard::{evaluate, evaluate_free, Catalog, Decision};
use serde_json::{json, Value};

#[derive(Debug, PartialEq, Eq)]
pub enum PermissionOutcome {
    Allow,
    Confirm(String),
    Block(String),
}

pub struct PermissionGuard {
    catalog: Catalog,
}

impl PermissionGuard {
    pub fn from_toml(toml_str: &str) -> Result<Self, String> {
        let catalog = Catalog::from_toml_str(toml_str)
            .map_err(|e| format!("Catalogue pilote-guard invalide: {e}"))?;
        Ok(Self { catalog })
    }

    pub fn check(&self, action: &str, params: &Value) -> PermissionOutcome {
        match action {
            "system.run_command" => {
                let cmd = params.get("command").and_then(Value::as_str).unwrap_or("");
                return map_decision(evaluate_free(cmd));
            }
            "system.write_file" => {
                let mapped = json!({
                    "path": params.get("path").and_then(Value::as_str).unwrap_or(""),
                    "content": params.get("content").and_then(Value::as_str).unwrap_or(""),
                    "mode": params.get("mode").and_then(Value::as_str).unwrap_or("overwrite")
                });
                return map_decision(evaluate(&self.catalog, "write_file", &mapped));
            }
            "browser.open_url" => {
                let url = params.get("url").and_then(Value::as_str).unwrap_or("");
                return map_decision(evaluate(&self.catalog, "open_url", &json!({"url": url})));
            }
            "system.trash_files" => {
                let summary = summarize_batch_items(params);
                return PermissionOutcome::Confirm(format!("mise à la corbeille de {summary}"));
            }
            "system.move_files" => {
                let summary = summarize_batch_items(params);
                let dst = params
                    .get("dst_dir")
                    .or_else(|| params.get("destination"))
                    .and_then(Value::as_str)
                    .unwrap_or("dossier cible");
                return PermissionOutcome::Confirm(format!("déplacement de {summary} → {dst}"));
            }
            "system.restore_trash" => {
                let pat = params.get("pattern").and_then(Value::as_str).unwrap_or("");
                let desc = if pat.trim().is_empty() {
                    "tous les éléments de la corbeille".to_string()
                } else {
                    format!("les éléments de la corbeille contenant '{pat}'")
                };
                return PermissionOutcome::Confirm(format!("restauration de {desc}"));
            }
            "system.delete_file" | "system.install_package" | "system.run_sudo" => {
                return PermissionOutcome::Confirm(format!("Action sensible : {action}"));
            }
            "development.git_commit" => {
                return PermissionOutcome::Confirm("Création d'un commit Git".to_string());
            }
            _ => {
                if action.contains("sudo") || action.contains("rm -rf") || action.contains(".ssh") {
                    return PermissionOutcome::Block(format!("Motif interdit dans l'action : {action}"));
                }
                PermissionOutcome::Allow
            }
        }
    }
}

fn summarize_batch_items(params: &Value) -> String {
    let mut names: Vec<String> = Vec::new();
    for key in ["items", "paths"] {
        if let Some(arr) = params.get(key).and_then(Value::as_array) {
            for entry in arr {
                let path = entry
                    .get("path")
                    .and_then(Value::as_str)
                    .or_else(|| entry.as_str());
                if let Some(p) = path {
                    let fname = p.rsplit('/').next().unwrap_or(p);
                    names.push(fname.to_string());
                }
            }
        }
    }
    if let Some(p) = params
        .get("path")
        .or_else(|| params.get("src"))
        .and_then(Value::as_str)
    {
        if !p.trim().is_empty() {
            names.push(p.rsplit('/').next().unwrap_or(p).to_string());
        }
    }
    let total = names.len();
    if total == 0 {
        return "0 fichier".to_string();
    }
    let sample = names.iter().take(5).cloned().collect::<Vec<_>>().join(", ");
    if total > 5 {
        format!("{total} fichier(s) : {sample}, …")
    } else {
        format!("{total} fichier(s) : {sample}")
    }
}

fn map_decision(d: Decision) -> PermissionOutcome {
    match d {
        Decision::Allow(_) => PermissionOutcome::Allow,
        Decision::Confirm(_, reason) => PermissionOutcome::Confirm(reason),
        Decision::Block(reason) => PermissionOutcome::Block(reason),
    }
}
