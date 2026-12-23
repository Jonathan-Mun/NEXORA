use crate::communication::{RpcRequest, RpcResponse};
use serde_json::Value;
use std::io::{BufRead, BufReader, Write};
use std::path::Path;
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;

pub struct PythonWorkerClient {
    python_bin: String,
    python_src: String,
    repo_root: String,
    inner: Mutex<Option<WorkerProc>>,
    counter: AtomicU64,
}

struct WorkerProc {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
}

impl PythonWorkerClient {
    pub fn new(python_bin: impl Into<String>, python_src: impl Into<String>, repo_root: impl Into<String>) -> Self {
        Self {
            python_bin: python_bin.into(),
            python_src: python_src.into(),
            repo_root: repo_root.into(),
            inner: Mutex::new(None),
            counter: AtomicU64::new(1),
        }
    }

    fn spawn(&self) -> Result<WorkerProc, String> {
        let mut cmd = Command::new(&self.python_bin);
        cmd.arg("-m")
            .arg("nexora_intelligence.runtime.worker")
            .current_dir(&self.repo_root)
            .env("PYTHONPATH", &self.python_src)
            .env("PYTHONUNBUFFERED", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit());
        if Path::new(&self.repo_root).join(".env").exists() {
            cmd.env("NEXORA_ENV_FILE", Path::new(&self.repo_root).join(".env"));
        }
        let mut child = cmd.spawn().map_err(|e| format!("Impossible de démarrer le worker Python ({}) : {e}", self.python_bin))?;
        let stdin = child.stdin.take().ok_or("stdin worker Python indisponible")?;
        let stdout = BufReader::new(child.stdout.take().ok_or("stdout worker Python indisponible")?);
        Ok(WorkerProc { child, stdin, stdout })
    }

    pub fn call(&self, method: &str, params: Value) -> Result<Value, String> {
        let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        for attempt in 0..2 {
            if guard.is_none() {
                *guard = Some(self.spawn()?);
            }
            let id = self.counter.fetch_add(1, Ordering::Relaxed);
            let req = RpcRequest { id, method: method.to_string(), params: params.clone() };
            let line = serde_json::to_string(&req).map_err(|e| format!("Erreur sérialisation JSON: {e}"))?;
            let proc = guard.as_mut().unwrap();
            if writeln!(proc.stdin, "{line}").and_then(|_| proc.stdin.flush()).is_err() {
                let _ = proc.child.kill();
                *guard = None;
                if attempt == 0 { continue; }
                return Err("Communication interrompue avec le worker Python".to_string());
            }
            let mut resp_line = String::new();
            match proc.stdout.read_line(&mut resp_line) {
                Ok(0) | Err(_) => {
                    let _ = proc.child.kill();
                    *guard = None;
                    if attempt == 0 { continue; }
                    return Err("Le worker Python s'est arrêté de manière inattendue".to_string());
                }
                Ok(_) => {
                    let resp: RpcResponse = serde_json::from_str(resp_line.trim())
                        .map_err(|e| format!("Réponse JSON invalide du worker Python: {e} | reçu={}", resp_line.trim()))?;
                    if resp.ok { return Ok(resp.result); }
                    return Err(resp.error.unwrap_or_else(|| "erreur worker Python".to_string()));
                }
            }
        }
        Err("Échec de communication avec le worker Python".to_string())
    }
}

impl Drop for PythonWorkerClient {
    fn drop(&mut self) {
        if let Ok(mut guard) = self.inner.lock() {
            if let Some(mut proc) = guard.take() {
                let _ = proc.child.kill();
                let _ = proc.child.wait();
            }
        }
    }
}
