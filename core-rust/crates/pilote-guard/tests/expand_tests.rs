use pilote_guard::{evaluate, Catalog, Decision};
use serde_json::json;

fn catalog() -> Catalog {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../config/commands.toml");
    Catalog::from_toml_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}
fn run(cmd: &str) -> Decision { evaluate(&catalog(), "run_command", &json!({"command": cmd})) }
fn act(a: &str, p: serde_json::Value) -> Decision { evaluate(&catalog(), a, &p) }
fn allow(d: &Decision) -> bool { matches!(d, Decision::Allow(_)) }
fn confirm(d: &Decision) -> bool { matches!(d, Decision::Confirm(..)) }
fn block(d: &Decision) -> bool { matches!(d, Decision::Block(_)) }
fn home() -> String { std::env::var("HOME").unwrap() }

#[test] fn diagnostic_en_lecture_est_libre() {
    for c in ["ps aux --sort=-%cpu", "ps -eo pid,comm,%cpu,%mem --sort=-%cpu", "top -bn1", "pgrep firefox", "ss -tulpn",
              "lsof -i", "dpkg -l", "dpkg -s vlc", "dpkg -L vlc", "apt list --installed", "apt policy vlc", "apt-cache policy vlc",
              "systemctl status ssh", "systemctl is-active ssh", "systemctl list-units --failed", "journalctl -n 50 --no-pager",
              "journalctl -u ssh --no-pager", "ip addr", "ip -br link", "ip route", "sensors", "dpkg-query -W vlc"] {
        assert!(allow(&run(c)), "{c} devrait être libre");
    }
}
#[test] fn reparations_sous_sudo_demandent_confirmation() {
    for c in ["sudo dpkg --configure -a", "sudo apt -f install", "sudo apt update", "sudo apt install --fix-broken -y", "sudo apt autoremove -y"] {
        match run(c) {
            Decision::Confirm(r, _) => assert_eq!(r.program, "sudo", "{c}"),
            d => panic!("{c}: {d:?}"),
        }
    }
}
#[test] fn ecriture_de_fichier_creation_libre() {
    let p = format!("{}/philosophes.txt", home());
    match act("write_file", json!({"path": p, "content": "Platon\nAristote\nKant\n"})) {
        Decision::Allow(r) => {
            assert_eq!(r.program, "python3");
            assert_eq!(r.args[3], "create");
            assert_eq!(r.args[5], "Platon\nAristote\nKant\n");
        }
        d => panic!("{d:?}"),
    }
    assert!(allow(&act("write_file", json!({"path": "~/Documents/liste.md", "content": "x", "mode": "create"}))));
}
#[test] fn ecriture_de_fichier_existant_demande_confirmation() {
    let p = format!("{}/a.txt", home());
    assert!(confirm(&act("write_file", json!({"path": p, "content": "x", "mode": "append"}))));
    assert!(confirm(&act("write_file", json!({"path": p, "content": "x", "mode": "overwrite"}))));
}
#[test] fn ecriture_de_fichier_interdits() {
    let h = home();
    for p in [json!({"path": "/etc/hosts", "content": "x"}), json!({"path": "/tmp/x", "content": "x"}),
              json!({"path": format!("{h}/../x"), "content": "x"}), json!({"path": h.clone(), "content": "x"}),
              json!({"path": format!("{h}/.bashrc"), "content": "x"}), json!({"path": format!("{h}/.config/autostart/a.desktop"), "content": "x"}),
              json!({"path": format!("{h}/.ssh/authorized_keys"), "content": "x"}), json!({"path": format!("{h}/crontab"), "content": "x"}),
              json!({"path": format!("{h}/x.txt"), "content": "x", "mode": "rm"}), json!({"path": format!("{h}/x.txt")}),
              json!({"path": format!("{h}/x.txt"), "content": 5}), json!({"path": format!("{h}/x.txt"), "content": "x", "extra": 1}),
              json!({"path": format!("{h}/.env"), "content": "x"})] {
        assert!(block(&act("write_file", p.clone())), "{p}");
    }
}
#[test] fn open_url_navigateurs_connus() {
    match act("open_url", json!({"url": "https://youtube.com", "browser": "brave"})) {
        Decision::Allow(r) => { assert_eq!(r.program, "brave"); assert_eq!(r.args, vec!["https://youtube.com"]); assert!(r.detached); }
        d => panic!("{d:?}"),
    }
    match act("open_url", json!({"url": "https://chess.com"})) {
        Decision::Allow(r) => assert_eq!(r.program, "xdg-open"),
        d => panic!("{d:?}"),
    }
}
#[test] fn open_url_refuse_le_reste() {
    for p in [json!({"url": "file:///etc/passwd"}), json!({"url": "javascript:alert(1)"}), json!({"url": "ftp://x.org"}),
              json!({"url": "https://a.org x"}), json!({"url": "https://user:pw@a.org"}), json!({"url": "https://"}),
              json!({"url": "https://a.org", "browser": "bash"}), json!({"url": "https://a.org", "browser": "firefox", "x": 1}), json!({})] {
        assert!(block(&act("open_url", p.clone())), "{p}");
    }
}
