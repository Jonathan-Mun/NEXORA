use crate::schema::ToolResult;
use serde_json::{json, Value};

pub fn verify_result(action: &str, verification: Option<&str>, res: &mut ToolResult) {
    if !res.ok { res.verified = false; return; }
    let hint = verification.unwrap_or("");
    if hint.contains("non_empty") && is_empty_value(&res.data) {
        res.ok = false;
        res.verified = false;
        res.error = Some(format!("Vérification échouée ({action}) : résultat vide"));
        res.recoverable = true;
        return;
    }
    if hint.contains("file_exists") {
        let exists = res.data.get("exists").and_then(Value::as_bool)
            .unwrap_or_else(|| res.data.get("path").and_then(Value::as_str).is_some_and(|p| std::path::Path::new(p).is_file()));
        if !exists {
            res.ok = false;
            res.verified = false;
            res.error = Some("Vérification échouée : fichier introuvable sur le disque".into());
            res.recoverable = true;
            return;
        }
    }
    if !res.verified && !is_empty_value(&res.data) { res.verified = true; }
}

pub fn should_retry(attempt: u32, max_retries: u32, res: &ToolResult) -> bool {
    attempt < max_retries && res.recoverable
}

pub fn build_diagnostic_payload(action: &str, error: &str, input: &Value) -> Value {
    json!({"action": action, "error": error, "input": input})
}

fn is_empty_value(v: &Value) -> bool {
    match v {
        Value::Null => true,
        Value::String(s) => s.trim().is_empty(),
        Value::Array(a) => a.is_empty(),
        Value::Object(m) => m.is_empty(),
        _ => false,
    }
}
