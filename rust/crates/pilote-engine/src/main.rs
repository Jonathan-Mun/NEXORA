//! Moteur Pilote : socket Unix -> Garde -> confirmation -> exécution, avec journal SQLite.
//! Dry-run par défaut. Multi-clients. Annulation, arrêt d'urgence, progression en direct (sudo).

use pilote_guard::{evaluate, Catalog, Decision, Resolved};
use rusqlite::Connection;
use serde_json::{json, Value};
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::{UnixListener, UnixStream};
use std::os::unix::process::CommandExt;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const TIMEOUT: Duration = Duration::from_secs(5);
const SUDO_TIMEOUT: Duration = Duration::from_secs(1800);
const CONFIRM_TTL: Duration = Duration::from_secs(60);
const MAX_OUT: usize = 4000;
const MAX_CAPTURE: usize = 1_000_000;
const MAX_TAIL: usize = 1500;
const MAX_STREAM_LINES: usize = 5000;
const NOW: &str = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"; // horodatage UTC

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

struct Pending {
    r: Resolved,
    task_id: String,
    at: Instant,
}

struct Engine {
    cat: Catalog,
    execute: bool,
    db: Mutex<Connection>,
    pending: Mutex<HashMap<String, Pending>>,
    running: Mutex<HashSet<String>>,
    cancelled: Mutex<HashSet<String>>,
    counter: AtomicU64,
    estop: AtomicBool,
}

fn askpass_path() -> PathBuf {
    PathBuf::from(std::env::var("HOME").unwrap_or_default()).join(".pilote").join("askpass.sh")
}

// Fenêtre de saisie du mot de passe administrateur : le mot de passe ne passe jamais par Pilote.
const ASKPASS: &str = r#"#!/bin/sh
T="Pilote : mot de passe administrateur"
if command -v zenity >/dev/null 2>&1; then exec zenity --password --title="$T" 2>/dev/null; fi
if command -v kdialog >/dev/null 2>&1; then exec kdialog --password "$T"; fi
if [ -x /usr/bin/ssh-askpass ]; then exec /usr/bin/ssh-askpass "$T"; fi
exit 1
"#;

fn socket_path() -> PathBuf {
    let base = std::env::var("XDG_RUNTIME_DIR").unwrap_or_else(|_| "/tmp".into());
    PathBuf::from(base).join("pilote.sock")
}

// ---------- Progression en direct ----------
thread_local! {
    static EMIT: RefCell<Option<Box<dyn Fn(Value)>>> = RefCell::new(None);
}

/// Envoie un message de progression au client de la connexion en cours (sans effet sinon).
fn emit(v: Value) {
    EMIT.with(|e| {
        if let Some(f) = e.borrow().as_ref() {
            f(v)
        }
    });
}

struct Capture {
    buf: Arc<Mutex<Vec<u8>>>,
    fresh: Arc<Mutex<Vec<u8>>>,
    handle: std::thread::JoinHandle<()>,
}

impl Capture {
    /// Attend la fin de la lecture (2 s au plus : un processus fils peut garder le tube ouvert).
    fn finish(&self) -> Vec<u8> {
        let t = Instant::now();
        while !self.handle.is_finished() && t.elapsed() < Duration::from_secs(2) {
            std::thread::sleep(Duration::from_millis(10));
        }
        lock(&self.buf).clone()
    }

    /// Octets reçus depuis le dernier appel (pour la progression en direct).
    fn take_fresh(&self) -> Vec<u8> {
        std::mem::take(&mut *lock(&self.fresh))
    }
}

/// Lit un tube en continu pour que la commande ne se bloque jamais sur un tampon plein.
fn drain<R: std::io::Read + Send + 'static>(r: Option<R>, keep_fresh: bool) -> Capture {
    let buf = Arc::new(Mutex::new(Vec::new()));
    let fresh = Arc::new(Mutex::new(Vec::new()));
    let (b2, f2) = (Arc::clone(&buf), Arc::clone(&fresh));
    let handle = std::thread::spawn(move || {
        let Some(mut r) = r else { return };
        let mut chunk = [0u8; 8192];
        loop {
            match std::io::Read::read(&mut r, &mut chunk) {
                Ok(0) | Err(_) => break,
                Ok(n) => {
                    {
                        let mut b = lock(&b2);
                        if b.len() < MAX_CAPTURE {
                            b.extend_from_slice(&chunk[..n]);
                        }
                    }
                    if keep_fresh {
                        let mut f = lock(&f2);
                        if f.len() < MAX_CAPTURE {
                            f.extend_from_slice(&chunk[..n]);
                        }
                    }
                }
            }
        }
    });
    Capture { buf, fresh, handle }
}

/// Découpe le flux en lignes complètes (séparateurs \n et \r) ; le reste est gardé dans `carry`.
fn split_lines(carry: &mut String, bytes: &[u8]) -> Vec<String> {
    carry.push_str(&String::from_utf8_lossy(bytes));
    let mut out = Vec::new();
    while let Some(i) = carry.find(|c: char| c == '\n' || c == '\r') {
        let line: String = carry.drain(..=i).collect();
        let line = line.trim().to_string();
        if !line.is_empty() {
            out.push(line);
        }
    }
    out
}

fn stream_out(id: &str, stream: &str, carry: &mut String, bytes: &[u8], sent: &mut usize) -> bool {
    let mut any = false;
    for line in split_lines(carry, bytes) {
        if *sent >= MAX_STREAM_LINES {
            break;
        }
        *sent += 1;
        any = true;
        let l: String = line.chars().take(300).collect();
        emit(json!({"progress": true, "task_id": id, "stream": stream, "line": l}));
    }
    any
}

fn trunc(b: &[u8]) -> String {
    String::from_utf8_lossy(b).chars().take(MAX_OUT).collect()
}

fn trunc_tail(b: &[u8]) -> String {
    let s = String::from_utf8_lossy(b);
    let n = s.chars().count();
    s.chars().skip(n.saturating_sub(MAX_TAIL)).collect()
}

fn merge(mut base: Value, extra: Value) -> Value {
    if let (Some(b), Some(e)) = (base.as_object_mut(), extra.as_object()) {
        for (k, v) in e {
            b.insert(k.clone(), v.clone());
        }
    }
    base
}

fn ex(db: &Connection, sql: &str, p: &[&dyn rusqlite::ToSql]) {
    if let Err(e) = db.execute(sql, p) {
        eprintln!("journal: {e}");
    }
}

fn db_init(c: &Connection) -> rusqlite::Result<()> {
    c.execute_batch(&format!(
        "PRAGMA journal_mode=WAL;
         CREATE TABLE IF NOT EXISTS tasks(
            task_id TEXT PRIMARY KEY, action TEXT NOT NULL, params TEXT NOT NULL,
            status TEXT NOT NULL, decision TEXT, reason TEXT, program TEXT, args TEXT, result TEXT,
            created_at TEXT NOT NULL DEFAULT ({NOW}), updated_at TEXT NOT NULL DEFAULT ({NOW}));
         CREATE TABLE IF NOT EXISTS transitions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, status TEXT NOT NULL,
            detail TEXT, at TEXT NOT NULL DEFAULT ({NOW}));
         UPDATE tasks SET status='annulee', updated_at={NOW}
            WHERE status IN ('en_attente','en_cours','a_confirmer');"
    ))
}

impl Engine {
    // ---------- Journal ----------
    fn new_task(&self, id: &str, action: &str, p: &Value) {
        let db = lock(&self.db);
        ex(&db, "INSERT OR REPLACE INTO tasks(task_id,action,params,status) VALUES(?1,?2,?3,'en_attente')",
           rusqlite::params![id, action, p.to_string()]);
        ex(&db, "INSERT INTO transitions(task_id,status) VALUES(?1,'en_attente')", rusqlite::params![id]);
    }

    fn set_status(&self, id: &str, status: &str, detail: Option<&str>) {
        let db = lock(&self.db);
        ex(&db, &format!("UPDATE tasks SET status=?2, updated_at={NOW} WHERE task_id=?1"),
           rusqlite::params![id, status]);
        ex(&db, "INSERT INTO transitions(task_id,status,detail) VALUES(?1,?2,?3)",
           rusqlite::params![id, status, detail]);
    }

    fn set_decision(&self, id: &str, decision: &str, reason: Option<&str>, r: Option<&Resolved>) {
        let program = r.map(|r| r.program.clone());
        let args = r.map(|r| serde_json::to_string(&r.args).unwrap_or_default());
        let db = lock(&self.db);
        ex(&db, "UPDATE tasks SET decision=?2, reason=?3, program=?4, args=?5 WHERE task_id=?1",
           rusqlite::params![id, decision, reason, program, args]);
    }

    fn set_result(&self, id: &str, res: &Value) {
        let db = lock(&self.db);
        ex(&db, "UPDATE tasks SET result=?2 WHERE task_id=?1", rusqlite::params![id, res.to_string()]);
    }

    fn status(&self, id: &str) -> Value {
        let db = lock(&self.db);
        let row = db.query_row(
            "SELECT status,decision,reason,program,args,result,created_at,updated_at FROM tasks WHERE task_id=?1",
            rusqlite::params![id],
            |r| -> rusqlite::Result<Value> {
                Ok(json!({
                    "task_id": id,
                    "status": r.get::<_, String>(0)?,
                    "decision": r.get::<_, Option<String>>(1)?,
                    "reason": r.get::<_, Option<String>>(2)?,
                    "program": r.get::<_, Option<String>>(3)?,
                    "args": r.get::<_, Option<String>>(4)?,
                    "result": r.get::<_, Option<String>>(5)?,
                    "created_at": r.get::<_, String>(6)?,
                    "updated_at": r.get::<_, String>(7)?
                }))
            },
        );
        row.unwrap_or_else(|_| json!({"task_id": id, "status": "inconnue"}))
    }

    // ---------- Exécution ----------
    /// Programme + arguments séparés. Pas de shell, environnement minimal.
    /// sudo : délai de 30 min, mot de passe saisi dans une fenêtre du système, sortie diffusée en direct.
    fn kill_group(child: &mut std::process::Child) {
        let pid = child.id();
        let _ = Command::new("kill").args(["-9", "--", &format!("-{pid}")]).status();
        let _ = child.kill();
        let _ = child.wait();
    }

    fn run(&self, id: &str, program: &str, args: &[String]) -> Value {
        let start = Instant::now();
        let direct_sudo = program == "sudo";
        let chained_sudo = program == "/bin/sh"
            && args.first().map(String::as_str) == Some("-c")
            && args.get(1).is_some_and(|s| s.contains("sudo -A --") || s.contains("sudo '-A'"));
        let sudo = direct_sudo || chained_sudo;
        let mut real_args: Vec<String> = Vec::new();
        if direct_sudo {
            real_args.push("-A".to_string());
            real_args.push("--".to_string());
        }
        real_args.extend(args.iter().cloned());
        let limit = if sudo { SUDO_TIMEOUT } else { TIMEOUT };
        let mut cmd = Command::new(program);
        cmd.args(&real_args)
            .env_clear()
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .process_group(0);
        for key in ["PATH", "HOME", "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR",
                    "DBUS_SESSION_BUS_ADDRESS", "LANG"] {
            if let Ok(v) = std::env::var(key) {
                cmd.env(key, v);
            }
        }
        if sudo {
            for key in ["XAUTHORITY", "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP"] {
                if let Ok(v) = std::env::var(key) {
                    cmd.env(key, v);
                }
            }
            cmd.env("SUDO_ASKPASS", askpass_path());
        }
        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => return json!({"executed": false, "error": format!("lancement impossible: {e}")}),
        };
        let out_cap = drain(child.stdout.take(), sudo);
        let err_cap = drain(child.stderr.take(), sudo);
        let (mut co, mut ce) = (String::new(), String::new());
        let mut sent = 0usize;
        let mut last_emit = Instant::now();
        let code;
        loop {
            match child.try_wait() {
                Ok(Some(status)) => {
                    code = status.code();
                    break;
                }
                Ok(None) => {
                    if self.estop.load(Ordering::SeqCst) || lock(&self.cancelled).contains(id) {
                        Self::kill_group(&mut child);
                        return json!({"executed": true, "cancelled": true,
                                      "duration_ms": start.elapsed().as_millis() as u64});
                    }
                    if start.elapsed() > limit {
                        Self::kill_group(&mut child);
                        return json!({"executed": true, "timeout": true,
                                      "duration_ms": start.elapsed().as_millis() as u64});
                    }
                    if sudo {
                        let mut any = stream_out(id, "out", &mut co, &out_cap.take_fresh(), &mut sent);
                        any |= stream_out(id, "err", &mut ce, &err_cap.take_fresh(), &mut sent);
                        if any {
                            last_emit = Instant::now();
                        } else if last_emit.elapsed() >= Duration::from_secs(5) {
                            emit(json!({"progress": true, "task_id": id, "event": "alive",
                                        "elapsed_s": start.elapsed().as_secs()}));
                            last_emit = Instant::now();
                        }
                    }
                    std::thread::sleep(Duration::from_millis(20));
                }
                Err(e) => return json!({"executed": false, "error": format!("attente impossible: {e}")}),
            }
        }
        let out = out_cap.finish();
        let err = err_cap.finish();
        if sudo {
            stream_out(id, "out", &mut co, &out_cap.take_fresh(), &mut sent);
            stream_out(id, "err", &mut ce, &err_cap.take_fresh(), &mut sent);
            for (st, carry) in [("out", &co), ("err", &ce)] {
                let t = carry.trim();
                if !t.is_empty() && sent < MAX_STREAM_LINES {
                    let l: String = t.chars().take(300).collect();
                    emit(json!({"progress": true, "task_id": id, "stream": st, "line": l}));
                }
            }
        }
        let (so, se) = if sudo { (trunc_tail(&out), trunc_tail(&err)) } else { (trunc(&out), trunc(&err)) };
        json!({
            "executed": true, "timeout": false, "exit_code": code,
            "stdout": so, "stderr": se,
            "duration_ms": start.elapsed().as_millis() as u64
        })
    }

    /// Lance une application en arrière-plan : pas de délai, elle survit au moteur.
    fn launch(&self, program: &str, args: &[String]) -> Value {
        let mut cmd = Command::new(program);
        cmd.args(args)
            .env_clear()
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .process_group(0);
        for key in ["PATH", "HOME", "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR",
                    "DBUS_SESSION_BUS_ADDRESS", "LANG", "XAUTHORITY", "XDG_SESSION_TYPE",
                    "XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION", "XDG_DATA_DIRS",
                    "XDG_CONFIG_DIRS", "XDG_DATA_HOME", "XDG_CONFIG_HOME"] {
            if let Ok(v) = std::env::var(key) {
                cmd.env(key, v);
            }
        }
        match cmd.spawn() {
            Ok(mut child) => {
                let pid = child.id();
                std::thread::spawn(move || {
                    let _ = child.wait();
                });
                json!({"executed": true, "detached": true, "pid": pid})
            }
            Err(e) => json!({"executed": false, "error": format!("lancement impossible: {e}")}),
        }
    }

    fn execute_task(&self, id: &str, r: &Resolved) -> Value {
        if !self.execute {
            let res = json!({"executed": false});
            self.set_result(id, &res);
            self.set_status(id, "terminee", Some("dry-run: rien exécuté"));
            return res;
        }
        if r.detached {
            let res = self.launch(&r.program, &r.args);
            self.set_result(id, &res);
            if res["executed"] == true {
                self.set_status(id, "terminee", Some("lancée en arrière-plan"));
            } else {
                self.set_status(id, "echouee", Some("lancement impossible"));
            }
            return res;
        }
        self.set_status(id, "en_cours", None);
        lock(&self.running).insert(id.to_string());
        let res = self.run(id, &r.program, &r.args);
        lock(&self.running).remove(id);
        lock(&self.cancelled).remove(id);
        self.set_result(id, &res);
        let (status, detail) = if res["cancelled"] == true {
            ("annulee", Some("interrompue"))
        } else if res["executed"] == false {
            ("echouee", Some("lancement impossible"))
        } else if res["timeout"] == true {
            ("echouee", Some("délai dépassé"))
        } else if res["exit_code"].as_i64() == Some(0) {
            ("terminee", None)
        } else {
            ("echouee", Some("code de sortie non nul"))
        };
        self.set_status(id, status, detail);
        res
    }

    // ---------- Requêtes ----------
    fn handle(&self, line: &str) -> Value {
        let req: Value = match serde_json::from_str(line) {
            Ok(v) => v,
            Err(e) => return json!({"decision": "block", "reason": format!("JSON invalide: {e}")}),
        };
        self.purge_expired();
        if req.get("emergency_stop").is_some() {
            return self.emergency_stop();
        }
        if req.get("resume").is_some() {
            self.estop.store(false, Ordering::SeqCst);
            return json!({"decision": "resumed"});
        }
        if let Some(id) = req.get("confirm").and_then(Value::as_str) {
            return self.confirm(id, &req);
        }
        if let Some(id) = req.get("cancel_task").and_then(Value::as_str) {
            return self.cancel(id);
        }
        if let Some(id) = req.get("status").and_then(Value::as_str) {
            return self.status(id);
        }
        self.submit(&req)
    }

    fn purge_expired(&self) {
        let expired: Vec<String> = {
            let mut p = lock(&self.pending);
            let keys: Vec<String> = p.iter()
                .filter(|(_, v)| v.at.elapsed() >= CONFIRM_TTL)
                .map(|(k, _)| k.clone())
                .collect();
            keys.into_iter().filter_map(|k| p.remove(&k).map(|v| v.task_id)).collect()
        };
        for t in expired {
            self.set_status(&t, "annulee", Some("confirmation expirée"));
        }
    }

    fn submit(&self, req: &Value) -> Value {
        let n = self.counter.fetch_add(1, Ordering::SeqCst) + 1;
        let task_id = match req.get("task_id") {
            Some(Value::String(s)) if !s.is_empty() => s.clone(),
            _ => format!("auto-{n}"),
        };
        let action = match req.get("action").and_then(Value::as_str) {
            Some(a) => a,
            None => return json!({"task_id": task_id, "decision": "block", "reason": "action manquante"}),
        };
        let p = req.get("params").cloned().unwrap_or(Value::Null);
        self.new_task(&task_id, action, &p);

        if self.estop.load(Ordering::SeqCst) {
            let why = "arrêt d'urgence actif (envoyer {\"resume\": true})";
            self.set_decision(&task_id, "block", Some(why), None);
            self.set_status(&task_id, "echouee", Some(why));
            return json!({"task_id": task_id, "decision": "block", "reason": why});
        }

        match evaluate(&self.cat, action, &p) {
            Decision::Allow(r) => {
                self.set_decision(&task_id, "allow", None, Some(&r));
                let res = self.execute_task(&task_id, &r);
                merge(json!({"task_id": task_id, "decision": "allow", "dry_run": !self.execute,
                             "program": r.program, "args": r.args}), res)
            }
            Decision::Confirm(r, why) => {
                let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
                let cid = format!("c{n}-{nanos}");
                self.set_decision(&task_id, "confirm", Some(&why), Some(&r));
                self.set_status(&task_id, "a_confirmer", Some(&why));
                let resp = json!({"task_id": task_id, "decision": "confirm", "dry_run": !self.execute,
                                  "confirmation_id": cid, "program": r.program, "args": r.args,
                                  "reason": why});
                lock(&self.pending).insert(cid, Pending { r, task_id, at: Instant::now() });
                resp
            }
            Decision::Block(why) => {
                self.set_decision(&task_id, "block", Some(&why), None);
                self.set_status(&task_id, "echouee", Some(&why));
                json!({"task_id": task_id, "decision": "block", "reason": why})
            }
        }
    }

    fn confirm(&self, cid: &str, req: &Value) -> Value {
        let yes = matches!(req.get("answer").and_then(Value::as_str), Some("yes") | Some("oui"));
        let p = lock(&self.pending).remove(cid);
        match p {
            None => json!({"decision": "block", "reason": "confirmation inconnue ou expirée"}),
            Some(p) if yes => {
                let res = self.execute_task(&p.task_id, &p.r);
                merge(json!({"task_id": p.task_id, "decision": "confirmed", "dry_run": !self.execute,
                             "program": p.r.program, "args": p.r.args}), res)
            }
            Some(p) => {
                self.set_status(&p.task_id, "annulee", Some("refusée par l'utilisateur"));
                json!({"task_id": p.task_id, "decision": "cancelled"})
            }
        }
    }

    fn cancel(&self, id: &str) -> Value {
        let found = {
            let mut p = lock(&self.pending);
            let key = p.iter().find(|(_, v)| v.task_id == id).map(|(k, _)| k.clone());
            key.and_then(|k| p.remove(&k))
        };
        if let Some(p) = found {
            self.set_status(&p.task_id, "annulee", Some("annulée avant confirmation"));
            return json!({"task_id": id, "decision": "cancelled"});
        }
        if lock(&self.running).contains(id) {
            lock(&self.cancelled).insert(id.to_string());
            return json!({"task_id": id, "decision": "cancelling"});
        }
        json!({"task_id": id, "decision": "error", "reason": "tâche inconnue, terminée ou non annulable"})
    }

    fn emergency_stop(&self) -> Value {
        self.estop.store(true, Ordering::SeqCst);
        let drained: Vec<Pending> = lock(&self.pending).drain().map(|(_, v)| v).collect();
        for p in &drained {
            self.set_status(&p.task_id, "annulee", Some("arrêt d'urgence"));
        }
        let running = lock(&self.running).len();
        json!({"decision": "emergency_stop", "pending_cancelled": drained.len(), "running_killed": running})
    }
}

fn serve(eng: Arc<Engine>, stream: UnixStream) {
    let mut writer = match stream.try_clone() {
        Ok(w) => w,
        Err(_) => return,
    };
    // Canal des messages de progression : même connexion, écrits avant la réponse finale.
    if let Ok(ew) = stream.try_clone() {
        let cell = RefCell::new(ew);
        EMIT.with(|e| {
            *e.borrow_mut() = Some(Box::new(move |v: Value| {
                let _ = writeln!(cell.borrow_mut(), "{v}");
            }));
        });
    }
    for line in BufReader::new(stream).lines() {
        let Ok(line) = line else { break };
        if line.trim().is_empty() {
            continue;
        }
        let resp = eng.handle(&line);
        if writeln!(writer, "{resp}").is_err() {
            break;
        }
    }
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let execute = args.iter().any(|a| a == "--execute");
    let catalog_path = args.iter().find(|a| !a.starts_with("--")).cloned()
        .unwrap_or_else(|| "config/commands.toml".into());
    let text = std::fs::read_to_string(&catalog_path)
        .unwrap_or_else(|e| panic!("catalogue illisible ({catalog_path}): {e}"));
    let mut cat = Catalog::from_toml_str(&text).expect("catalogue invalide");
    let local = std::path::Path::new(&catalog_path).with_file_name("apps.local.toml");
    if let Ok(t) = std::fs::read_to_string(&local) {
        match Catalog::from_toml_str(&t) {
            Ok(l) => {
                let n = l.apps.len();
                for (k, v) in l.apps {
                    cat.apps.entry(k).or_insert(v);
                }
                eprintln!("pilote-engine: {n} applications locales chargées");
            }
            Err(e) => eprintln!("pilote-engine: apps.local.toml ignoré ({e})"),
        }
    }

    let home = std::env::var("HOME").expect("HOME introuvable");
    let dir = PathBuf::from(home).join(".pilote");
    std::fs::create_dir_all(&dir).expect("impossible de créer ~/.pilote");
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).ok();
    let askpass = dir.join("askpass.sh");
    if std::fs::write(&askpass, ASKPASS).is_ok() {
        std::fs::set_permissions(&askpass, std::fs::Permissions::from_mode(0o700)).ok();
    }
    let db_path = dir.join("journal.db");
    let conn = Connection::open(&db_path).expect("journal illisible");
    db_init(&conn).expect("journal: création des tables impossible");

    let eng = Arc::new(Engine {
        cat, execute,
        db: Mutex::new(conn),
        pending: Mutex::new(HashMap::new()),
        running: Mutex::new(HashSet::new()),
        cancelled: Mutex::new(HashSet::new()),
        counter: AtomicU64::new(0),
        estop: AtomicBool::new(false),
    });

    let path = socket_path();
    let _ = std::fs::remove_file(&path);
    let listener = UnixListener::bind(&path).expect("impossible de créer le socket");
    std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).ok();
    eprintln!("pilote-engine: {}, socket {}, journal {}",
        if execute { "EXÉCUTION RÉELLE" } else { "DRY-RUN" }, path.display(), db_path.display());

    for stream in listener.incoming().flatten() {
        let eng = Arc::clone(&eng);
        std::thread::spawn(move || serve(eng, stream));
    }
}

#[cfg(test)]
mod tests {
    use super::split_lines;

    #[test]
    fn decoupe_en_lignes_completes() {
        let mut carry = String::new();
        assert_eq!(split_lines(&mut carry, b"ab\ncd\re"), vec!["ab", "cd"]);
        assert_eq!(carry, "e");
        assert_eq!(split_lines(&mut carry, b"f\n\n  \ng"), vec!["ef"]);
        assert_eq!(carry, "g");
    }
}
