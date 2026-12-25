use pilote_guard::{evaluate, evaluate_free, Catalog, Decision};
use serde_json::{json, Value};

#[derive(Debug, PartialEq, Eq)]
pub enum PermissionOutcome {
    Allow,
    Confirm(String),
    Block(String),
}

/// Actions du registre sans effet destructeur : lecture, recherche, ouverture, réglages réversibles.
/// Toute action absente de cette liste (et non traitée explicitement plus bas) est REFUSÉE.
pub const SAFE_ACTIONS: &[&str] = &[
    "system.find_files", "system.info", "system.verify_file", "system.read_file",
    "system.set_volume", "system.open_application", "system.open_local_file",
    "system.set_wallpaper", "system.check_app", "system.launch_app",
    "system.list_files_filtered", "system.select_files_by_name", "system.cpu_usage",
    "system.list_installed_apps", "browser.web_search", "browser.youtube_search",
    "browser.smart_search", "browser.research", "browser.download",
    "documents.read_csv_summary", "development.git_status",
    // Phase 2-4 : lecture seule
    "documents.read", "documents.search_content", "files.duplicate_search",
    "system.battery", "system.storage", "system.process_list", "system.service_list",
    "system.service_status", "system.log_search", "system.window_list",
    "network.status", "bluetooth.status", "audio.status",
    "python.environment_list", "python.package_check",
];

pub struct PermissionGuard {
    catalog: Catalog,
    extra_allowed: Vec<String>,
}

impl PermissionGuard {
    pub fn from_toml(toml_str: &str) -> Result<Self, String> {
        let catalog = Catalog::from_toml_str(toml_str)
            .map_err(|e| format!("Catalogue pilote-guard invalide: {e}"))?;
        Ok(Self { catalog, extra_allowed: Vec::new() })
    }

    /// Commande exactement approuvée par le Garde (programme, arguments, détaché).
    /// C'est ce qui sera exécuté : jamais la chaîne brute du modèle.
    pub fn resolve_command(&self, params: &Value) -> Option<(String, Vec<String>, bool)> {
        let cmd = params.get("command").and_then(Value::as_str).unwrap_or("");
        match evaluate_free(cmd) {
            Decision::Allow(r) | Decision::Confirm(r, _) => Some((r.program, r.args, r.detached)),
            Decision::Block(_) => None,
        }
    }

    /// Autorise explicitement des actions supplémentaires (tests, extensions).
    pub fn with_extra_allowed(mut self, actions: &[&str]) -> Self {
        self.extra_allowed.extend(actions.iter().map(|a| a.to_string()));
        self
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
            "system.move_files" | "system.move_file" => {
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
            "system.run_script" => {
                let interp = params.get("interpreter").and_then(Value::as_str).unwrap_or("bash");
                if !matches!(interp, "bash" | "sh" | "python3") {
                    return PermissionOutcome::Block(format!("interpréteur non autorisé : {interp}"));
                }
                let body = params.get("script").and_then(Value::as_str).unwrap_or("");
                let low = body.to_lowercase();
                for bad in ["rm -rf /", "mkfs", ".ssh", "/etc/shadow", "dd if=", ":(){"] {
                    if low.contains(bad) {
                        return PermissionOutcome::Block(format!("motif interdit dans le script : {bad}"));
                    }
                }
                return PermissionOutcome::Confirm(format!("exécution d'un script {interp} ({} lignes)", body.lines().count()));
            }
            "system.process_action" => {
                let pid = params.get("pid").map(|v| v.to_string()).unwrap_or_default();
                let sig = params.get("signal").and_then(Value::as_str).unwrap_or("TERM");
                return PermissionOutcome::Confirm(format!("signal {sig} au processus {pid}"));
            }
            "app.close" => {
                let app = params.get("app").and_then(Value::as_str).unwrap_or("?");
                return PermissionOutcome::Confirm(format!("fermeture de l'application {app}"));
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
                if SAFE_ACTIONS.contains(&action) || self.extra_allowed.iter().any(|a| a == action) {
                    return PermissionOutcome::Allow;
                }
                PermissionOutcome::Block(format!("Action inconnue ou non autorisée : {action}"))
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
