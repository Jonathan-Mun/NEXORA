use crate::execution::execution_context::ExecutionContext;
use serde_json::Value;

pub fn evaluate_condition(cond: &str, ctx: &ExecutionContext) -> bool {
    let c = cond.trim();
    if c.is_empty() { return true; }
    if let Some(expr) = c.strip_prefix("count_gt_zero:") {
        return match ctx.resolve_expr(expr.trim()) {
            Some(Value::Array(a)) => !a.is_empty(),
            Some(Value::Number(n)) => n.as_f64().unwrap_or(0.0) > 0.0,
            _ => false,
        };
    }
    if let Some(expr) = c.strip_prefix("exists:") {
        return matches!(ctx.resolve_expr(expr.trim()), Some(v) if !v.is_null());
    }
    if let Some(expr) = c.strip_prefix("not_empty:") {
        return match ctx.resolve_expr(expr.trim()) {
            Some(Value::String(s)) => !s.trim().is_empty(),
            Some(Value::Array(a)) => !a.is_empty(),
            Some(Value::Object(m)) => !m.is_empty(),
            _ => false,
        };
    }
    if let Some(idx) = c.find("> 0") {
        let lhs = c[..idx].trim();
        let lhs_clean = lhs.strip_suffix(".count").unwrap_or(lhs);
        return match ctx.resolve_expr(lhs_clean) {
            Some(Value::Array(a)) => !a.is_empty(),
            Some(Value::Number(n)) => n.as_f64().unwrap_or(0.0) > 0.0,
            _ => false,
        };
    }
    true
}
