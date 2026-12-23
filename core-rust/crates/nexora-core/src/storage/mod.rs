use crate::schema::AggregatedReport;
use rusqlite::{params, Connection};
use std::path::Path;

pub struct Database { conn: Connection }

impl Database {
    pub fn open(path: &Path) -> Result<Self, String> {
        if let Some(parent) = path.parent() { std::fs::create_dir_all(parent).map_err(|e| format!("Création dossier DB: {e}"))?; }
        let db = Self { conn: Connection::open(path).map_err(|e| format!("Ouverture SQLite: {e}"))? };
        db.init()?;
        Ok(db)
    }

    pub fn open_in_memory() -> Result<Self, String> {
        let db = Self { conn: Connection::open_in_memory().map_err(|e| format!("SQLite mémoire: {e}"))? };
        db.init()?;
        Ok(db)
    }

    fn init(&self) -> Result<(), String> {
        self.conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, prompt TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
             CREATE TABLE IF NOT EXISTS tasks (id TEXT NOT NULL, request_id TEXT NOT NULL, objective TEXT, status TEXT, verified INTEGER, PRIMARY KEY (request_id, id));
             CREATE TABLE IF NOT EXISTS subtasks (id TEXT NOT NULL, request_id TEXT NOT NULL, task_id TEXT, action TEXT, status TEXT, attempts INTEGER, error TEXT, PRIMARY KEY (request_id, id));
             CREATE TABLE IF NOT EXISTS executions (id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT, subtask_id TEXT, status TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
             CREATE TABLE IF NOT EXISTS tool_results (id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT, subtask_id TEXT, data_json TEXT);
             CREATE TABLE IF NOT EXISTS errors (id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT, subtask_id TEXT, message TEXT);
             CREATE TABLE IF NOT EXISTS corrections (id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT, subtask_id TEXT, detail TEXT);
             CREATE TABLE IF NOT EXISTS history (id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);",
        ).map_err(|e| format!("Init schéma SQLite: {e}"))
    }

    pub fn save_report(&self, prompt: &str, report: &AggregatedReport) -> Result<(), String> {
        self.conn.execute("INSERT OR REPLACE INTO requests (id, prompt, status) VALUES (?1, ?2, ?3)", params![report.request_id, prompt, report.status]).map_err(|e| e.to_string())?;
        for t in &report.tasks {
            self.conn.execute("INSERT OR REPLACE INTO tasks (id, request_id, objective, status, verified) VALUES (?1, ?2, ?3, ?4, ?5)", params![t.id, report.request_id, t.objective, t.status, if t.verified { 1 } else { 0 }]).map_err(|e| e.to_string())?;
            for s in &t.subtasks {
                self.conn.execute("INSERT OR REPLACE INTO subtasks (id, request_id, task_id, action, status, attempts, error) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)", params![s.id, report.request_id, s.task_id, s.action, s.status.as_str(), s.attempts, s.error]).map_err(|e| e.to_string())?;
                self.conn.execute("INSERT INTO tool_results (request_id, subtask_id, data_json) VALUES (?1, ?2, ?3)", params![report.request_id, s.id, s.data.to_string()]).map_err(|e| e.to_string())?;
                if let Some(ref err) = s.error {
                    self.conn.execute("INSERT INTO errors (request_id, subtask_id, message) VALUES (?1, ?2, ?3)", params![report.request_id, s.id, err]).map_err(|e| e.to_string())?;
                }
            }
        }
        self.conn.execute("INSERT INTO history (role, content) VALUES ('user', ?1)", params![prompt]).map_err(|e| e.to_string())?;
        self.conn.execute("INSERT INTO history (role, content) VALUES ('assistant', ?1)", params![report.summary]).map_err(|e| e.to_string())?;
        Ok(())
    }
}
