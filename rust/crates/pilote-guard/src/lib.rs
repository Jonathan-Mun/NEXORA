//! Garde déterministe. Trois issues : Allow, Confirm, Block.
//! Aucun shell : le résultat est un programme + des arguments séparés.

use serde::Deserialize;
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::{Component, Path};

mod access;

#[derive(Debug, Deserialize)]
pub struct Catalog {
    #[serde(default)]
    pub folders: BTreeMap<String, String>,
    #[serde(default)]
    pub commands: BTreeMap<String, Command>,
    #[serde(default)]
    pub apps: BTreeMap<String, String>,
}

#[derive(Debug, Deserialize)]
pub struct Command {
    pub level: String,
    pub program: String,
    #[serde(default)]
    pub args: Vec<String>,
    #[serde(default)]
    pub params: BTreeMap<String, ParamSpec>,
    #[serde(default)]
    pub detached: bool,
}

#[derive(Debug, Deserialize)]
pub struct ParamSpec {
    #[serde(rename = "type")]
    pub kind: String,
    pub max_len: Option<usize>,
    pub min: Option<i64>,
    pub max: Option<i64>,
}

impl Catalog {
    pub fn from_toml_str(s: &str) -> Result<Catalog, toml::de::Error> {
        toml::from_str(s)
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Resolved {
    pub program: String,
    pub args: Vec<String>,
    pub detached: bool,
}

#[derive(Debug, PartialEq)]
pub enum Decision {
    Allow(Resolved),
    Confirm(Resolved, String),
    Block(String),
}

// ---------- Motifs absurdes : bloqués dans les actions et paramètres du catalogue ----------
const DENY: &[&str] = &[
    "sudo", "rm -rf", "mkfs", ".ssh", ".env", "| sh", "|sh", "| bash", "|bash",
    "/etc/shadow", "dd if=",
];

fn denied(s: &str) -> Option<&'static str> {
    let low = s.to_lowercase();
    DENY.iter().copied().find(|p| low.contains(p))
}

fn home() -> Option<String> {
    std::env::var("HOME").ok()
}

fn expand_home(path: &str) -> Option<String> {
    match path.strip_prefix("~/") {
        Some(rest) => home().map(|h| format!("{h}/{rest}")),
        None => Some(path.to_string()),
    }
}

fn render(template: &str, vals: &BTreeMap<String, String>) -> Result<String, String> {
    let mut out = String::new();
    let mut rest = template;
    while let Some(start) = rest.find('{') {
        out.push_str(&rest[..start]);
        let after = &rest[start + 1..];
        let end = after.find('}').ok_or("placeholder non fermé dans le catalogue")?;
        let key = &after[..end];
        let v = vals
            .get(key)
            .ok_or_else(|| format!("placeholder inconnu dans le catalogue: {key}"))?;
        out.push_str(v);
        rest = &after[end + 1..];
    }
    out.push_str(rest);
    Ok(out)
}

fn validate(
    cat: &Catalog,
    name: &str,
    spec: &ParamSpec,
    v: &Value,
) -> Result<Vec<(String, String)>, String> {
    match spec.kind.as_str() {
        "string" => {
            let s = v.as_str().ok_or(format!("{name}: texte attendu"))?;
            if s.chars().count() > spec.max_len.unwrap_or(200) {
                return Err(format!("{name}: texte trop long"));
            }
            if s.contains('\0') {
                return Err(format!("{name}: caractère nul interdit"));
            }
            if let Some(p) = denied(s) {
                return Err(format!("{name}: motif interdit: {p}"));
            }
            Ok(vec![(name.to_string(), s.to_string())])
        }
        "integer" => {
            let n = v.as_i64().ok_or(format!("{name}: entier attendu"))?;
            if spec.min.is_some_and(|m| n < m) || spec.max.is_some_and(|m| n > m) {
                return Err(format!("{name}: valeur hors bornes"));
            }
            Ok(vec![(name.to_string(), n.to_string())])
        }
        "enum_folder" => {
            let key = v.as_str().ok_or(format!("{name}: alias de dossier attendu"))?;
            let raw = cat
                .folders
                .get(key)
                .ok_or(format!("{name}: dossier inconnu: {key}"))?;
            let path = expand_home(raw).ok_or("HOME introuvable".to_string())?;
            Ok(vec![
                (name.to_string(), key.to_string()),
                (format!("{name}_path"), path),
            ])
        }
        // Chemin absolu ou ~/ strictement à l'intérieur du dossier personnel.
        "home_path" => {
            let s = v.as_str().ok_or(format!("{name}: chemin attendu"))?;
            if s.contains('\0') {
                return Err(format!("{name}: caractère nul interdit"));
            }
            if let Some(p) = denied(s) {
                return Err(format!("{name}: motif interdit: {p}"));
            }
            let h = home().ok_or("HOME introuvable".to_string())?;
            let full = expand_home(s).ok_or("HOME introuvable".to_string())?;
            let p = Path::new(&full);
            if !p.is_absolute() {
                return Err(format!("{name}: chemin absolu ou ~/ requis"));
            }
            if p.components().any(|c| matches!(c, Component::ParentDir)) {
                return Err(format!("{name}: '..' interdit"));
            }
            let p = std::fs::canonicalize(p).unwrap_or_else(|_| p.to_path_buf());
            let home_c = std::fs::canonicalize(&h).unwrap_or_else(|_| Path::new(&h).to_path_buf());
            let inside = p.starts_with(&home_c) || p.starts_with(Path::new(&h));
            if !inside || p == home_c || p == Path::new(&h) {
                return Err(format!("{name}: chemin hors du dossier personnel"));
            }
            Ok(vec![(name.to_string(), p.to_string_lossy().into_owned())])
        }
        "enum_app" => {
            let key = v.as_str().ok_or(format!("{name}: nom d'application attendu"))?;
            let program = cat
                .apps
                .get(key)
                .ok_or(format!("{name}: application inconnue: {key}"))?;
            Ok(vec![
                (name.to_string(), key.to_string()),
                (format!("{name}_program"), program.clone()),
            ])
        }
        other => Err(format!("type de paramètre inconnu dans le catalogue: {other}")),
    }
}

// ---------- Commandes libres (action "run_command") ----------
#[allow(dead_code)]
const SHELL_META: &[char] = &[';', '&', '|', '>', '<', '`', '\n', '\r'];
const SECRETS: &[&str] = &[
    ".ssh", ".env", "/etc/shadow", "id_rsa", "id_ed25519", ".gnupg", ".aws", ".kube", ".netrc",
    "/proc/self", "/environ", "/etc/sudoers", "/etc/passwd", "logins.json", "cookies.sqlite",
];
const BLOCKED_PROGRAMS: &[&str] = &[
    "sudo", "su", "doas", "pkexec", "fdisk", "cfdisk", "parted", "wipefs",
    "sh", "bash", "zsh", "fish", "dash",
];
#[allow(dead_code)]
const DANGEROUS: &[&str] = &[
    "rm", "mv", "cp", "kill", "killall", "pkill", "apt", "apt-get", "dpkg", "snap",
    "flatpak", "pip", "pip3", "npm", "cargo", "curl", "wget", "ssh", "scp", "rsync",
    "systemctl", "shutdown", "reboot", "poweroff", "chmod", "chown", "chgrp", "shred",
    "truncate", "crontab", "mount", "umount",
];
const SYSTEM_DIRS: &[&str] = &[
    "/", "/*", "/bin", "/boot", "/dev", "/etc", "/home", "/lib", "/lib64", "/opt",
    "/root", "/sbin", "/usr", "/var", "/sys", "/proc",
];

fn base(prog: &str) -> &str {
    prog.rsplit('/').next().unwrap_or(prog)
}

fn recursive(args: &[String]) -> bool {
    args.iter().any(|a| {
        a == "--recursive"
            || (a.starts_with('-') && !a.starts_with("--") && (a.contains('r') || a.contains('R')))
    })
}

fn is_critical_target(t: &str) -> bool {
    let t = if t.len() > 1 { t.trim_end_matches('/') } else { t };
    if t.is_empty() || SYSTEM_DIRS.contains(&t) || matches!(t, "~" | "~/*" | "$HOME" | "." | "..") {
        return true;
    }
    if let Some(h) = home() {
        let h = h.trim_end_matches('/');
        if t == h || t == format!("{h}/*") {
            return true;
        }
    }
    false
}

// Lecture seule : exécutées sans confirmation (les secrets restent bloqués plus haut).
const READ_ONLY: &[&str] = &[
    "ls", "cat", "head", "tail", "wc", "grep", "find", "df", "du", "free", "uptime", "whoami",
    "id", "uname", "hostname", "date", "pwd", "ps", "stat", "file", "which", "whereis", "lsblk",
    "lscpu", "nproc", "basename", "dirname", "realpath", "readlink", "lsusb", "lspci", "echo",
];
const FIND_WRITES: &[&str] = &[
    "-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls",
];

fn is_read_only(prog: &str, args: &[String]) -> bool {
    (READ_ONLY.contains(&prog)
        && (prog != "find" || !args.iter().any(|a| FIND_WRITES.contains(&a.as_str()))))
        || access::extra_read_only(prog, args)
}

/// Chemin strictement à l'intérieur du dossier personnel (vérification textuelle, sans '..').
fn inside_home(arg: &str) -> bool {
    if arg.starts_with('~') {
        return false;
    }
    let Some(h) = home() else { return false };
    let h = h.trim_end_matches('/').to_string();
    let p = Path::new(arg);
    if p.components().any(|c| matches!(c, Component::ParentDir)) {
        return false;
    }
    let full = if p.is_absolute() {
        p.to_path_buf()
    } else {
        match std::env::current_dir() {
            Ok(c) => c.join(p),
            Err(_) => return false,
        }
    };
    full.starts_with(&h) && full != Path::new(&h)
}

fn creation_in_home(args: &[String]) -> bool {
    let paths: Vec<&String> = args.iter().filter(|a| !a.starts_with('-')).collect();
    !paths.is_empty() && paths.iter().all(|p| inside_home(p))
}

// Sous sudo : programmes qui donnent un shell root ou touchent aux comptes.
const SUDO_BLOCKED: &[&str] = &[
    "sudo", "su", "doas", "pkexec", "visudo", "sudoedit", "passwd", "chpasswd", "usermod",
    "useradd", "userdel", "adduser", "deluser", "env", "nice", "nohup", "timeout", "xargs",
    "watch", "setsid", "stdbuf", "ionice", "chroot", "unshare", "nsenter", "busybox", "python",
    "python3", "perl", "ruby", "node", "php", "lua", "awk", "gawk", "vi", "vim", "nano", "less",
    "more", "man",
];
const ROOT_PROTECTED: &[&str] = &["rm", "mv", "chmod", "chown", "chgrp", "shred", "truncate"];

/// sudo : toujours une confirmation. Le mot de passe est saisi par l'utilisateur dans une fenêtre
/// du système, jamais par Pilote.
fn evaluate_sudo(args: &[String]) -> Decision {
    let Some(first) = args.first() else {
        return Decision::Block("sudo sans commande".into());
    };
    if first.starts_with('-') {
        return Decision::Block("options de sudo interdites (-i, -s, -S, -u...)".into());
    }
    let inner = base(first).to_lowercase();
    if SUDO_BLOCKED.contains(&inner.as_str()) {
        return Decision::Block(format!("programme interdit sous sudo: {inner}"));
    }
    if ROOT_PROTECTED.contains(&inner.as_str())
        && args[1..].iter().filter(|a| !a.starts_with('-')).any(|a| is_critical_target(a))
    {
        return Decision::Block("cible critique interdite sous sudo".into());
    }
    let mut parts = Vec::new();
    for a in args {
        match shlex::try_quote(a) {
            Ok(q) => parts.push(q.into_owned()),
            Err(_) => return Decision::Block("argument invalide".into()),
        }
    }
    match evaluate_free(&parts.join(" ")) {
        Decision::Block(why) => Decision::Block(why),
        Decision::Allow(r) | Decision::Confirm(r, _) => {
            let mut a = vec![r.program];
            a.extend(r.args);
            Decision::Confirm(
                Resolved { program: "sudo".into(), args: a, detached: false },
                "droits administrateur : confirmation, puis mot de passe saisi dans une fenêtre du système".into(),
            )
        }
    }
}

/// Commande libre : bloquée si absurde, sinon confirmation obligatoire.
fn free_command_entry(command: &str) -> Decision {
    access::free_command(command)
}

pub fn evaluate_free(command: &str) -> Decision {
    if command.trim().is_empty() || command.chars().count() > 500 {
        return Decision::Block("commande vide ou trop longue".into());
    }
    free_command_entry(command)
}

pub(crate) fn evaluate_argv(argv: Vec<String>) -> Decision {
    for t in &argv {
        let low = t.to_lowercase();
        if let Some(s) = SECRETS.iter().find(|s| low.contains(**s)) {
            return Decision::Block(format!("accès interdit: {s}"));
        }
    }
    let prog = base(&argv[0]).to_lowercase();
    let args = &argv[1..];
    if let Some(why) = access::absolute_block(&prog, args) {
        return Decision::Block(why);
    }
    if prog == "sudo" {
        return evaluate_sudo(args);
    }
    if BLOCKED_PROGRAMS.contains(&prog.as_str()) || prog.starts_with("mkfs") {
        return Decision::Block(format!("programme interdit: {prog}"));
    }
    if prog == "dd" && args.iter().any(|a| a.starts_with("of=/dev/")) {
        return Decision::Block("écriture directe sur un périphérique interdite".into());
    }
    if matches!(prog.as_str(), "rm" | "chmod" | "chown" | "chgrp") {
        if args.iter().any(|a| a == "--no-preserve-root") {
            return Decision::Block("--no-preserve-root interdit".into());
        }
        if recursive(args)
            && args.iter().filter(|a| !a.starts_with('-')).any(|a| is_critical_target(a))
        {
            return Decision::Block("opération récursive sur une cible critique".into());
        }
    }
    if is_read_only(&prog, args)
        || (matches!(prog.as_str(), "touch" | "mkdir") && creation_in_home(args))
    {
        return Decision::Allow(Resolved { program: argv[0].clone(), args: args.to_vec(), detached: false });
    }
    let resolved = Resolved { program: argv[0].clone(), args: args.to_vec(), detached: access::is_gui(&prog) };
    match access::needs_confirmation(&prog, args) {
        Some(why) => Decision::Confirm(resolved, why.into()),
        None => Decision::Allow(resolved),
    }
}

pub fn evaluate(cat: &Catalog, action: &str, params: &Value) -> Decision {
    if let Some(p) = denied(action) {
        return Decision::Block(format!("motif interdit dans l'action: {p}"));
    }
    if action == "write_file" {
        return access::write_file(params);
    }
    if action == "launch_program" {
        return access::launch_program(params);
    }
    if action == "open_url" {
        return access::open_url(params);
    }
    if action == "run_command" {
        let only_command = params.as_object().is_some_and(|o| o.len() == 1);
        return match params.get("command").and_then(Value::as_str) {
            Some(c) if only_command => evaluate_free(c),
            _ => Decision::Block("run_command: seul le paramètre texte 'command' est accepté".into()),
        };
    }
    let cmd = match cat.commands.get(action) {
        Some(c) => c,
        None => return Decision::Block(format!("action hors catalogue: {action}")),
    };
    let empty = serde_json::Map::new();
    let obj = match params {
        Value::Object(m) => m,
        Value::Null => &empty,
        _ => return Decision::Block("params doit être un objet".into()),
    };
    for k in obj.keys() {
        if !cmd.params.contains_key(k) {
            return Decision::Block(format!("paramètre non déclaré: {k}"));
        }
    }
    let mut vals: BTreeMap<String, String> = BTreeMap::new();
    for (name, spec) in &cmd.params {
        let v = match obj.get(name) {
            Some(v) => v,
            None => return Decision::Block(format!("paramètre manquant: {name}")),
        };
        match validate(cat, name, spec, v) {
            Ok(pairs) => vals.extend(pairs),
            Err(e) => return Decision::Block(e),
        }
    }
    let mut args = Vec::new();
    for t in &cmd.args {
        match render(t, &vals) {
            Ok(a) => args.push(a),
            Err(e) => return Decision::Block(e),
        }
    }
    let program = match render(&cmd.program, &vals) {
        Ok(p) => p,
        Err(e) => return Decision::Block(e),
    };
    let resolved = Resolved { program, args, detached: cmd.detached };
    match cmd.level.as_str() {
        "autorise" => Decision::Allow(resolved),
        "confirmation" => Decision::Confirm(resolved, "confirmation explicite requise".into()),
        other => Decision::Block(format!("niveau inconnu dans le catalogue: {other}")),
    }
}
