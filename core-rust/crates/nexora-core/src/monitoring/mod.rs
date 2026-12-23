use std::time::{SystemTime, UNIX_EPOCH};

pub fn log_event(enabled: bool, stage: &str, detail: &str) {
    if !enabled { return; }
    let ts = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    eprintln!("[{ts}] [{stage}] {detail}");
}
