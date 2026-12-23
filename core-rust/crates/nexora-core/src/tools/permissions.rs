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
        let catalog = Catalog::from_toml_str(toml_str).map_err(|e| format!("Catalogue pilote-guard invalide: {e}"))?;
        Ok(Self { catalog })
    }

    pub fn check(&self, action: &str, params: &Value) -> PermissionOutcome {
        match action {
            "system.run_command" => {
                let cmd = params.get("command").and_then(Value::as_str).unwrap_or("");
                map_decision(evaluate_free(cmd))
            }
            "system.write_file" => {
                let mapped = json!({
                    "path": params.get("path").and_then(Value::as_str).unwrap_or(""),
                    "content": params.get("content").and_then(Value::as_str).unwrap_or(""),
                    "mode": params.get("mode").and_then(Value::as_str).unwrap_or("overwrite")
                });
                map_decision(evaluate(&self.catalog, "write_file", &mapped))
            }
            "browser.open_url" => {
                let url = params.get("url").and_then(Value::as_str).unwrap_or("");
                map_decision(evaluate(&self.catalog, "open_url", &json!({"url": url})))
            }
            "system.delete_file" | "system.install_package" | "system.run_sudo" => {
                PermissionOutcome::Confirm(format!("Action sensible : {action}"))
            }
            "development.git_commit" => PermissionOutcome::Confirm("Création d'un commit Git".to_string()),
            _ => {
                if action.contains("sudo") || action.contains("rm -rf") || action.contains(".ssh") {
                    return PermissionOutcome::Block(format!("Motif interdit dans l'action : {action}"));
                }
                PermissionOutcome::Allow
            }
        }
    }
}

fn map_decision(d: Decision) -> PermissionOutcome {
    match d {
        Decision::Allow(_) => PermissionOutcome::Allow,
        Decision::Confirm(_, reason) => PermissionOutcome::Confirm(reason),
        Decision::Block(reason) => PermissionOutcome::Block(reason),
    }
}
