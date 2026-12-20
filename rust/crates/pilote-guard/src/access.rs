//! Accès élargis : lectures de diagnostic, écriture de fichier et ouverture d'URL.
//! Tout est décidé ici, de façon déterministe ; aucun shell n'est utilisé.

use crate::{expand_home, inside_home, Decision, Resolved, SECRETS};
use serde_json::Value;

/// Lectures de diagnostic supplémentaires (aucune modification possible avec ces formes).
pub fn extra_read_only(prog: &str, args: &[String]) -> bool {
    let first = args.iter().find(|a| !a.starts_with('-')).map(String::as_str).unwrap_or("");
    let has = |w: &[&str]| args.iter().any(|a| w.contains(&a.as_str()));
    match prog {
        "pgrep" | "lsof" | "ss" | "sensors" | "apt-cache" | "dpkg-query" | "lsmod" | "nvidia-smi"
        | "lshw" | "getconf" | "locale" | "tty" | "groups" | "arch" => true,
        // top n'est sûr qu'en mode batch (sinon il bloque en attendant le clavier).
        "top" => args.iter().any(|a| a.starts_with("-b")),
        "dpkg" => matches!(
            args.first().map(String::as_str),
            Some("-l" | "--list" | "-s" | "--status" | "-L" | "--listfiles" | "-S" | "--search" | "-p" | "--print-avail" | "--audit" | "-C")
        ),
        "apt" => matches!(args.first().map(String::as_str), Some("list" | "show" | "policy" | "search" | "depends" | "rdepends")),
        "systemctl" => matches!(
            first,
            "status" | "is-active" | "is-enabled" | "is-failed" | "list-units" | "list-unit-files" | "show" | "cat" | "list-timers"
        ),
        "journalctl" => !args.iter().any(|a| {
            ["--vacuum", "--rotate", "--flush", "--sync", "--setup-keys", "--relinquish", "--smart-relinquish", "--update-catalog"]
                .iter()
                .any(|p| a.starts_with(p))
        }),
        "ip" => {
            matches!(first, "addr" | "address" | "a" | "link" | "route" | "r")
                && !has(&["add", "del", "delete", "change", "flush", "set", "replace", "append", "up", "down"])
        }
        _ => false,
    }
}

// Fichiers dont la modification ouvre une persistance ou une escalade : jamais écrits par Pilote.
const SENSITIVE_NAMES: &[&str] = &[
    "authorized_keys", "crontab", "sudoers", "known_hosts", "bashrc", "profile", "zshrc", "bash_profile", "zprofile",
];

const WRITE_CODE: &str = "import os,sys\nm,p,c=sys.argv[1:4]\ntry:\n os.makedirs(os.path.dirname(p),exist_ok=True)\n f=open(p,{'create':'x','append':'a','overwrite':'w'}[m],encoding='utf-8')\nexcept FileExistsError:\n sys.exit('Le fichier existe deja : demandez de completer sa fin ou de le remplacer.')\nf.write(c)\nf.close()";

/// write_file {path, content, mode?} : écrit un texte dans un fichier du dossier personnel.
/// create : libre (échoue si le fichier existe). append / overwrite : confirmation.
pub fn write_file(params: &Value) -> Decision {
    let Some(obj) = params.as_object() else { return Decision::Block("write_file: objet attendu".into()) };
    if let Some(k) = obj.keys().find(|k| !matches!(k.as_str(), "path" | "content" | "mode")) {
        return Decision::Block(format!("write_file: paramètre non déclaré: {k}"));
    }
    let (Some(path), Some(content)) = (
        obj.get("path").and_then(Value::as_str),
        obj.get("content").and_then(Value::as_str),
    ) else {
        return Decision::Block("write_file: 'path' et 'content' (texte) requis".into());
    };
    let mode = obj.get("mode").and_then(Value::as_str).unwrap_or("create");
    if !matches!(mode, "create" | "append" | "overwrite") {
        return Decision::Block("write_file: mode inconnu (create, append, overwrite)".into());
    }
    if content.len() > 100_000 || content.contains('\0') {
        return Decision::Block("write_file: contenu trop long ou invalide".into());
    }
    if path.is_empty() || path.len() > 400 || path.contains('\0') || path.contains('\n') {
        return Decision::Block("write_file: chemin invalide".into());
    }
    let full = match path.strip_prefix("~/") {
        Some(rest) => match expand_home(&format!("~/{rest}")) {
            Some(p) => p,
            None => return Decision::Block("write_file: dossier personnel introuvable".into()),
        },
        None => path.to_string(),
    };
    let low = full.to_lowercase();
    if let Some(s) = SECRETS.iter().find(|s| low.contains(**s)) {
        return Decision::Block(format!("accès interdit: {s}"));
    }
    if !inside_home(&full) {
        return Decision::Block("write_file: écriture autorisée seulement dans le dossier personnel".into());
    }
    if full.split('/').any(|c| c.starts_with('.') && c.len() > 1 && c != "..") {
        return Decision::Block("write_file: dossiers et fichiers cachés interdits".into());
    }
    let name = full.rsplit('/').next().unwrap_or("").to_lowercase();
    if SENSITIVE_NAMES.iter().any(|n| name.trim_start_matches('.') == *n) {
        return Decision::Block("write_file: fichier de configuration sensible interdit".into());
    }
    let r = Resolved {
        program: "python3".into(),
        args: vec!["-I".into(), "-c".into(), WRITE_CODE.into(), mode.into(), full.clone(), content.into()],
        detached: false,
    };
    match mode {
        "create" => Decision::Allow(r),
        "append" => Decision::Confirm(r, format!("ajout de texte à {full}: confirmation requise")),
        _ => Decision::Confirm(r, format!("écrasement de {full}: confirmation requise")),
    }
}

const BROWSERS: &[&str] = &[
    "xdg-open", "firefox", "brave", "brave-browser", "google-chrome", "chromium", "chromium-browser", "chrome", "epiphany", "vivaldi", "opera",
];

/// open_url {url, browser?} : ouvre une adresse http(s) dans un navigateur connu.
pub fn open_url(params: &Value) -> Decision {
    let Some(obj) = params.as_object() else { return Decision::Block("open_url: objet attendu".into()) };
    if let Some(k) = obj.keys().find(|k| !matches!(k.as_str(), "url" | "browser")) {
        return Decision::Block(format!("open_url: paramètre non déclaré: {k}"));
    }
    let Some(url) = obj.get("url").and_then(Value::as_str) else {
        return Decision::Block("open_url: 'url' requis".into());
    };
    let browser = obj.get("browser").and_then(Value::as_str).unwrap_or("xdg-open").to_lowercase();
    if !BROWSERS.contains(&browser.as_str()) {
        return Decision::Block(format!("open_url: navigateur inconnu: {browser}"));
    }
    let ok_scheme = url.starts_with("https://") || url.starts_with("http://");
    let rest = url.split("://").nth(1).unwrap_or("");
    if !ok_scheme || rest.is_empty() || url.len() > 2000 || url.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return Decision::Block("open_url: seules les adresses http(s) sans espace sont acceptées".into());
    }
    let host = rest.split(['/', '?', '#']).next().unwrap_or("");
    if host.contains('@') || host.is_empty() {
        return Decision::Block("open_url: adresse avec identifiants refusée".into());
    }
    Decision::Allow(Resolved { program: browser, args: vec![url.into()], detached: true })
}

/// Accès libre : toute commande non bloquée s'exécute sans confirmation, SAUF celles qui suppriment,
/// copient, déplacent ou écrasent, celles qui exécutent du code arbitraire (elles contourneraient cette règle)
/// et les arrêts du système. Passer FREE_ACCESS à false rétablit « tout hors catalogue demande confirmation ».
pub const FREE_ACCESS: bool = true;

const ALWAYS_CONFIRM: &[&str] = &[
    "rm", "rmdir", "unlink", "shred", "truncate", "mv", "cp", "rsync", "dd", "install", "ln",
    "shutdown", "reboot", "poweroff", "halt",
];
// Programmes qui en lancent d'autres ou exécutent du code : sans confirmation, ils contourneraient le Garde.
const RUN_ARBITRARY: &[&str] = &[
    "python", "python3", "perl", "ruby", "node", "php", "lua", "awk", "gawk", "env", "xargs", "nohup", "timeout",
    "nice", "watch", "setsid", "stdbuf", "ionice", "chroot", "unshare", "nsenter", "busybox", "find",
];

pub fn needs_confirmation(prog: &str, args: &[String]) -> Option<&'static str> {
    if !FREE_ACCESS {
        return Some("commande hors catalogue: confirmation explicite requise");
    }
    let first = args.iter().find(|a| !a.starts_with('-')).map(String::as_str).unwrap_or("");
    if ALWAYS_CONFIRM.contains(&prog) {
        return Some("suppression, copie, déplacement ou écrasement: confirmation requise");
    }
    if RUN_ARBITRARY.contains(&prog) || prog.starts_with("python") {
        return Some("exécute du code ou un autre programme: confirmation requise");
    }
    if prog == "sed" && args.iter().any(|a| a.starts_with("-i") || a == "--in-place") {
        return Some("modification d'un fichier sur place: confirmation requise");
    }
    if prog == "git" && matches!(first, "clean" | "reset" | "rm" | "restore" | "checkout" | "rebase") {
        return Some("git destructif: confirmation requise");
    }
    None
}
