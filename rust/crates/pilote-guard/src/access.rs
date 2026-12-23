//! Accès élargis : lectures de diagnostic, écriture de fichier et ouverture d'URL.
//! Tout est décidé ici, de façon déterministe ; aucun shell n'est utilisé.

use crate::{expand_home, inside_home, Decision, Resolved, SECRETS};
use serde_json::Value;
use std::path::{Component, Path, PathBuf};

/// Résout le chemin (ou son plus proche ancêtre existant) pour bloquer les évasions par lien symbolique.
fn canonical_inside_home(path: &str) -> bool {
    if !inside_home(path) {
        return false;
    }
    let Ok(home_raw) = std::env::var("HOME") else { return false };
    let home_c = std::fs::canonicalize(&home_raw).unwrap_or_else(|_| PathBuf::from(&home_raw));
    let p = Path::new(path);
    let full = if p.is_absolute() {
        p.to_path_buf()
    } else {
        match std::env::current_dir() {
            Ok(c) => c.join(p),
            Err(_) => return false,
        }
    };
    let mut cur = full.as_path();
    let mut tail: Vec<std::ffi::OsString> = Vec::new();
    while !cur.exists() {
        match (cur.file_name(), cur.parent()) {
            (Some(name), Some(parent)) => {
                tail.push(name.to_os_string());
                cur = parent;
            }
            _ => return false,
        }
    }
    let Ok(mut resolved) = std::fs::canonicalize(cur) else { return false };
    for name in tail.into_iter().rev() {
        resolved.push(name);
    }
    if resolved.components().any(|c| matches!(c, Component::ParentDir)) {
        return false;
    }
    resolved.starts_with(&home_c) && resolved != home_c
}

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
    if !canonical_inside_home(&full) {
        return Decision::Block("write_file: écriture autorisée seulement dans le dossier personnel (liens symboliques refusés)".into());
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
    "rm", "rmdir", "unlink", "shred", "truncate", "mv", "cp", "rsync", "dd", "install", "ln", "tee",
    "shutdown", "reboot", "poweroff", "halt", "ufw", "iptables", "nft", "chattr", "swapoff", "mkswap", "modprobe", "rmmod",
    "insmod", "sysctl", "update-grub", "grub-install",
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

// ---------------------------------------------------------------------------------------------
// Enchaînements : |  ||  &&  ;  et redirections > >> 2> (vers le dossier personnel).
// Chaque étape est contrôlée séparément par le Garde ; le texte exécuté est RECONSTRUIT ici avec des
// arguments entre guillemets : le shell ne voit que des littéraux et nos opérateurs, aucune injection possible.
// ---------------------------------------------------------------------------------------------

pub fn absolute_block(prog: &str, args: &[String]) -> Option<String> {
    if matches!(prog, "killall5" | "init" | "telinit") {
        return Some(format!("programme interdit: {prog}"));
    }
    if matches!(prog, "kill" | "pkill" | "killall") && matches!(args.last().map(String::as_str), Some("1" | "-1")) {
        return Some("signal envoyé à init ou à tous les processus: interdit".into());
    }
    None
}

#[derive(Debug)]
enum Tok {
    Word(String),
    Op(String),
}

#[allow(unused_assignments)]
fn tokenize(s: &str) -> Result<Vec<Tok>, String> {
    let c: Vec<char> = s.chars().collect();
    let (n, mut i) = (c.len(), 0);
    let mut toks = Vec::new();
    let (mut cur, mut has) = (String::new(), false);
    macro_rules! flush {
        () => {
            if has {
                toks.push(Tok::Word(std::mem::take(&mut cur)));
                has = false;
            }
        };
    }
    while i < n {
        match c[i] {
            '\'' => {
                has = true;
                i += 1;
                while i < n && c[i] != '\'' {
                    cur.push(c[i]);
                    i += 1;
                }
                if i >= n {
                    return Err("guillemet non fermé".into());
                }
                i += 1;
            }
            '"' => {
                has = true;
                i += 1;
                while i < n && c[i] != '"' {
                    if c[i] == '\\' && i + 1 < n && matches!(c[i + 1], '"' | '\\' | '$' | '`') {
                        cur.push(c[i + 1]);
                        i += 2;
                    } else {
                        cur.push(c[i]);
                        i += 1;
                    }
                }
                if i >= n {
                    return Err("guillemet non fermé".into());
                }
                i += 1;
            }
            '\\' => {
                if i + 1 >= n {
                    return Err("antislash final".into());
                }
                cur.push(c[i + 1]);
                has = true;
                i += 2;
            }
            ' ' | '\t' => {
                flush!();
                i += 1;
            }
            '|' => {
                flush!();
                if i + 1 < n && c[i + 1] == '|' {
                    toks.push(Tok::Op("||".into()));
                    i += 2;
                } else {
                    toks.push(Tok::Op("|".into()));
                    i += 1;
                }
            }
            '&' => {
                flush!();
                if i + 1 < n && c[i + 1] == '&' {
                    toks.push(Tok::Op("&&".into()));
                    i += 2;
                } else {
                    return Err("« & » seul (arrière-plan) interdit".into());
                }
            }
            ';' => {
                flush!();
                toks.push(Tok::Op(";".into()));
                i += 1;
            }
            '>' => {
                let mut op = String::new();
                if has && cur.len() == 1 && cur.chars().all(|d| d.is_ascii_digit()) {
                    op.push_str(&cur);
                    cur.clear();
                    has = false;
                } else {
                    flush!();
                }
                op.push('>');
                i += 1;
                if i < n && c[i] == '>' {
                    op.push('>');
                    i += 1;
                }
                if i < n && c[i] == '&' {
                    op.push('&');
                    i += 1;
                    while i < n && c[i].is_ascii_digit() {
                        op.push(c[i]);
                        i += 1;
                    }
                }
                toks.push(Tok::Op(op));
            }
            '<' | '`' | '\n' | '\r' | '\0' => return Err("caractère shell interdit (<, `, saut de ligne)".into()),
            '$' if i + 1 < n && c[i + 1] == '(' => return Err("substitution $(...) interdite".into()),
            ch => {
                cur.push(ch);
                has = true;
                i += 1;
            }
        }
    }
    flush!();
    Ok(toks)
}

/// Chemin d'écriture autorisé : dans le dossier personnel, ni caché, ni secret, ni fichier de configuration sensible.
fn writable_path(p: &str) -> Result<(), String> {
    let low = p.to_lowercase();
    if let Some(s) = SECRETS.iter().find(|s| low.contains(**s)) {
        return Err(format!("accès interdit: {s}"));
    }
    if !canonical_inside_home(p) {
        return Err(format!("écriture autorisée seulement dans le dossier personnel (liens symboliques refusés): {p}"));
    }
    if p.split('/').any(|c| c.starts_with('.') && c.len() > 1 && c != "..") {
        return Err("fichiers et dossiers cachés interdits en écriture".into());
    }
    let name = p.rsplit('/').next().unwrap_or("").to_lowercase();
    if SENSITIVE_NAMES.iter().any(|n| name.trim_start_matches('.') == *n) {
        return Err("fichier de configuration sensible interdit".into());
    }
    Ok(())
}

struct Stage {
    words: Vec<String>,
    redirs: Vec<(String, Option<String>)>,
}

pub fn free_command(command: &str) -> Decision {
    if command.contains("$(") || command.contains('`') || command.contains("${") {
        return Decision::Block("substitution de commande ou de variable interdite".into());
    }
    let toks = match tokenize(command) {
        Ok(t) => t,
        Err(e) => return Decision::Block(e),
    };
    let mut stages: Vec<Stage> = Vec::new();
    let mut seps: Vec<String> = Vec::new();
    let mut cur = Stage { words: vec![], redirs: vec![] };
    let mut pending: Option<String> = None;
    for t in toks {
        match t {
            Tok::Word(w) => match pending.take() {
                Some(op) => cur.redirs.push((op, Some(w))),
                None => cur.words.push(w),
            },
            Tok::Op(op) if op.contains('>') => {
                if pending.is_some() {
                    return Decision::Block("redirection sans fichier".into());
                }
                if op.contains('&') {
                    cur.redirs.push((op, None));
                } else {
                    pending = Some(op);
                }
            }
            Tok::Op(op) => {
                if pending.is_some() || cur.words.is_empty() {
                    return Decision::Block("commande vide autour d'un opérateur".into());
                }
                stages.push(std::mem::replace(&mut cur, Stage { words: vec![], redirs: vec![] }));
                seps.push(op);
            }
        }
    }
    if pending.is_some() {
        return Decision::Block("redirection sans fichier".into());
    }
    if cur.words.is_empty() {
        return Decision::Block("commande vide".into());
    }
    stages.push(cur);
    // Commande unique sans opérateur ni redirection : pas de shell.
    if stages.len() == 1 && stages[0].redirs.is_empty() {
        let mut words = stages.remove(0).words;
        let mut prog_idx = 0usize;
        let mut prog_name = words[0].rsplit('/').next().unwrap_or(&words[0]).to_lowercase();
        if prog_name == "sudo" && words.len() > 1 {
            prog_idx = 1;
            prog_name = words[1].rsplit('/').next().unwrap_or(&words[1]).to_lowercase();
        }
        // Empêche les faux succès silencieux type « rm -rf ~/.local/share/Trash/* » sans shell.
        if matches!(prog_name.as_str(), "rm" | "rmdir" | "unlink" | "shred")
            && words[prog_idx + 1..].iter().any(|w| w.starts_with("~/") || w.contains('*') || w.contains('?'))
        {
            return Decision::Block(
                "chemin avec ~ ou joker (*) non résolu sans shell : utilise empty_trash pour la corbeille ou un chemin complet sans joker".into(),
            );
        }
        // Vérifie les secrets avant expansion ~/.
        let raw_check = crate::evaluate_argv(words.clone());
        if let Decision::Block(why) = raw_check {
            return Decision::Block(why);
        }
        if let Ok(h) = std::env::var("HOME") {
            let h = h.trim_end_matches('/');
            for w in &mut words[1..] {
                if let Some(rest) = w.strip_prefix("~/") {
                    *w = format!("{h}/{rest}");
                }
            }
        }
        return crate::evaluate_argv(words);
    }
    if stages.len() > 6 {
        return Decision::Block("enchaînement trop long (6 étapes au plus)".into());
    }
    let mut confirm_why: Option<String> = None;
    let mut script: Vec<String> = Vec::new();
    let mut sudo_count: usize = 0;
    for (idx, st) in stages.iter().enumerate() {
        let prev_sep = if idx > 0 { seps.get(idx - 1).map(String::as_str) } else { None };
        let next_sep = seps.get(idx).map(String::as_str);
        let touches_pipe = matches!(prev_sep, Some("|")) || matches!(next_sep, Some("|"));
        let mut stage_words = st.words.clone();
        let mut stage_is_sudo = false;
        match crate::evaluate_argv(st.words.clone()) {
            Decision::Block(why) => return Decision::Block(why),
            Decision::Confirm(r, why) => {
                if r.program == "sudo" {
                    if touches_pipe || !st.redirs.is_empty() {
                        return Decision::Block("sudo ne peut pas être combiné avec un pipe (|) ou une redirection".into());
                    }
                    stage_is_sudo = true;
                    sudo_count += 1;
                    let mut rebuilt = vec!["sudo".to_string(), "-A".to_string(), "--".to_string()];
                    rebuilt.extend(r.args);
                    stage_words = rebuilt;
                    confirm_why.get_or_insert(why);
                } else {
                    confirm_why.get_or_insert(why);
                }
            }
            Decision::Allow(_) => {}
        }
        if stage_is_sudo && sudo_count >= 2 {
            confirm_why = Some(format!(
                "droits administrateur ({sudo_count} commandes sudo enchaînées) : confirmation, puis mot de passe saisi dans une fenêtre du système"
            ));
        }
        let mut part: Vec<String> = Vec::new();
        for w in &stage_words {
            match shlex::try_quote(w) {
                Ok(q) => part.push(q.into_owned()),
                Err(_) => return Decision::Block("argument invalide".into()),
            }
        }
        for (op, target) in &st.redirs {
            match target {
                None => part.push(op.clone()),
                Some(t) if t == "/dev/null" => part.push(format!("{op} /dev/null")),
                Some(t) => {
                    if let Err(e) = writable_path(t) {
                        return Decision::Block(e);
                    }
                    if std::path::Path::new(t).exists() {
                        confirm_why.get_or_insert(format!("écriture dans un fichier existant ({t}): confirmation requise"));
                    }
                    let q = match shlex::try_quote(t) {
                        Ok(q) => q.into_owned(),
                        Err(_) => return Decision::Block("chemin invalide".into()),
                    };
                    part.push(format!("{op} {q}"));
                }
            }
        }
        script.push(part.join(" "));
        if let Some(sep) = seps.get(idx) {
            script.push(sep.clone());
        }
    }
    let resolved = Resolved {
        program: "/bin/sh".into(),
        args: vec!["-c".into(), script.join(" ")],
        detached: false,
    };
    match confirm_why {
        Some(why) => Decision::Confirm(resolved, why),
        None => Decision::Allow(resolved),
    }
}

// ---------------------------------------------------------------------------------------------
// Programmes graphiques ou de longue durée : lancés en arrière-plan (indépendants du terminal),
// sans délai. Les autres commandes gardent leur délai de 5 s.
// ---------------------------------------------------------------------------------------------
const GUI: &[&str] = &[
    "vlc", "mpv", "totem", "celluloid", "smplayer", "firefox", "brave", "brave-browser", "chromium", "chromium-browser",
    "google-chrome", "chrome", "vivaldi", "epiphany", "code", "codium", "gedit", "gnome-text-editor", "kate", "nautilus",
    "nemo", "dolphin", "thunar", "gnome-calculator", "gnome-terminal", "libreoffice", "soffice", "telegram-desktop",
    "spotify", "discord", "zoom", "steam", "gimp", "inkscape", "blender", "obs", "eog", "evince", "okular", "thunderbird",
    "audacity", "kdenlive", "rhythmbox", "gnome-system-monitor", "gnome-disks", "cheese", "transmission-gtk",
];

pub fn is_gui(prog: &str) -> bool {
    GUI.contains(&prog)
}

/// launch_program {command} : lance n'importe quel programme en arrière-plan (indépendant du terminal).
/// La commande passe par le même Garde que run_command ; pas d'enchaînement ni de sudo en arrière-plan.
pub fn launch_program(params: &Value) -> Decision {
    let only = params.as_object().is_some_and(|o| o.len() == 1);
    let Some(cmd) = params.get("command").and_then(Value::as_str).filter(|_| only) else {
        return Decision::Block("launch_program: seul le paramètre texte 'command' est accepté".into());
    };
    match crate::evaluate_free(cmd) {
        Decision::Block(w) => Decision::Block(w),
        Decision::Allow(mut r) | Decision::Confirm(mut r, _) if r.program == "/bin/sh" || r.program == "sudo" => {
            r.detached = false;
            Decision::Block("launch_program: ni enchaînement, ni redirection, ni sudo en arrière-plan".into())
        }
        Decision::Allow(mut r) => {
            r.detached = true;
            Decision::Allow(r)
        }
        Decision::Confirm(mut r, why) => {
            r.detached = true;
            Decision::Confirm(r, why)
        }
    }
}
