use pilote_guard::{evaluate, Catalog, Decision};
use serde_json::json;

fn catalog() -> Catalog {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../config/commands.toml");
    Catalog::from_toml_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}
fn run(cmd: &str) -> Decision {
    evaluate(&catalog(), "run_command", &json!({"command": cmd}))
}
fn confirm(d: &Decision) -> bool { matches!(d, Decision::Confirm(..)) }
fn block(d: &Decision) -> bool { matches!(d, Decision::Block(_)) }

#[test] fn dangereux_demande_confirmation() {
    for c in ["rm fichier.txt", "mv a.txt b.txt", "cp a b", "rsync -a a b", "shutdown now", "python3 x.py", "sed -i s/a/b/ f"] {
        assert!(confirm(&run(c)), "{c} devrait demander confirmation");
    }
}
#[test] fn le_reste_est_libre() {
    for c in ["htop", "firefox", "kill 1234", "curl https://exemple.com", "apt install vlc", "chmod 600 a", "git status", "systemctl restart ssh"] {
        assert!(matches!(run(c), Decision::Allow(_)), "{c} devrait être libre");
    }
}
#[test] fn absurde_est_bloque() {
    for c in [
        "rm -rf /", "rm -rf /*", "rm -rf ~", "rm -rf ~/", "rm -fr /home", "rm -r /etc",
        "rm -rf --no-preserve-root /", "chmod -R 777 /", "chown -R x /usr",
        "mkfs.ext4 /dev/sda1", "dd if=/dev/zero of=/dev/sda", "sudo bash -c ls", "bash -c ls",
        "cat ~/.ssh/id_rsa", "ls | bash", "echo $(whoami)", "echo a > /etc/x", "echo `id`", "cat < a", "sleep 1 &",
    ] {
        assert!(block(&run(c)), "{c} devrait être bloqué");
    }
}
#[test] fn rm_simple_dans_un_sous_dossier_reste_confirmable() {
    assert!(confirm(&run("rm -rf ./build")));
}
#[test] fn run_command_refuse_les_parametres_en_trop() {
    let d = evaluate(&catalog(), "run_command", &json!({"command": "ls", "x": 1}));
    assert!(block(&d));
}
#[test] fn corbeille_demande_confirmation() {
    let d = evaluate(&catalog(), "move_to_trash", &json!({"path": "~/Documents/test.txt"}));
    assert!(confirm(&d), "{d:?}");
}
#[test] fn corbeille_hors_home_est_bloquee() {
    for p in ["/etc/passwd", "~/../etc/passwd", "~", "relatif.txt", "~/.ssh/config"] {
        assert!(block(&evaluate(&catalog(), "move_to_trash", &json!({"path": p}))), "{p}");
    }
}
