use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::sync::Mutex;

#[derive(Default)]
pub struct ExecutionContext {
    values: Mutex<HashMap<String, Value>>,
    write_locks: Mutex<HashSet<String>>,
}

impl ExecutionContext {
    pub fn new() -> Self { Self::default() }

    pub fn set(&self, key: impl Into<String>, value: Value) {
        self.values.lock().unwrap_or_else(|e| e.into_inner()).insert(key.into(), value);
    }

    pub fn get(&self, key: &str) -> Option<Value> {
        self.values.lock().unwrap_or_else(|e| e.into_inner()).get(key).cloned()
    }

    pub fn resolve_value(&self, val: &Value) -> Value {
        match val {
            Value::String(s) if s.starts_with('$') => self.resolve_expr(s).unwrap_or_else(|| val.clone()),
            Value::Object(map) => {
                let mut out = serde_json::Map::new();
                for (k, v) in map { out.insert(k.clone(), self.resolve_value(v)); }
                Value::Object(out)
            }
            Value::Array(arr) => Value::Array(arr.iter().map(|v| self.resolve_value(v)).collect()),
            _ => val.clone(),
        }
    }

    pub fn resolve_expr(&self, expr: &str) -> Option<Value> {
        let trimmed = expr.trim();
        let body = trimmed.strip_prefix('$')?;
        let mut parts = body.split('.');
        let root = parts.next()?;
        let mut cur = self.get(root)?;
        for seg in parts { cur = navigate_segment(cur, seg)?; }
        Some(cur)
    }

    pub fn try_lock_write(&self, resource: &str) -> bool {
        self.write_locks.lock().unwrap_or_else(|e| e.into_inner()).insert(resource.to_string())
    }

    pub fn release_write(&self, resource: &str) {
        self.write_locks.lock().unwrap_or_else(|e| e.into_inner()).remove(resource);
    }
}

fn navigate_segment(cur: Value, seg: &str) -> Option<Value> {
    if let Some(open) = seg.find('[') {
        let close = seg.find(']')?;
        let key = &seg[..open];
        let idx_str = &seg[open + 1..close];
        let target = if key.is_empty() { cur } else { cur.as_object()?.get(key)?.clone() };
        let arr = target.as_array()?;
        if let Some(after_colon) = idx_str.strip_prefix(':') {
            let n: usize = after_colon.parse().ok()?;
            return Some(Value::Array(arr.iter().take(n).cloned().collect()));
        }
        let idx: usize = idx_str.parse().ok()?;
        return arr.get(idx).cloned();
    }
    cur.as_object()?.get(seg).cloned()
}
