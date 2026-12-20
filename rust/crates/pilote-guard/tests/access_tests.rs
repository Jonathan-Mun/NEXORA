use pilote_guard::{evaluate, Catalog, Decision};
use serde_json::json;

fn catalog() -> Catalog {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../config/commands.toml");
    Catalog::from_toml_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}
fn run(cmd: &str) -> Decision {
    evaluate(&catalog(), "run_command", &json!({"command": cmd}))
}
fn allow(d: &Decision) -> bool { matches!(d, Decision::Allow(_)) }
fn confirm(d: &Decision) -> bool { matches!(d, Decision::Confirm(..)) }
fn block(d: &Decision) -> bool { matches!(d, Decision::Block(_)) }
fn home() -> String { std::env::var("HOME").unwrap() }

#[test] fn lecture_seule_est_libre() {
    for c in ["ls", "ls -la rust", "ls /tmp", "cat README.md", "head -n 5 README.md", "tail -n 3 README.md",
              "grep -rn guard .", "find . -name goku*", "df -h", "du -sh .", "free -h", "uptime", "whoami",
              "uname -a", "ps aux", "wc -l README.md", "stat README.md", "file README.md", "echo bonjour"] {
        assert!(allow(&run(c)), "{c} devrait être libre");
    }
}
#[test] fn find_destructif_demande_confirmation() {
    for c in ["find . -delete", "find . -name x -exec ls", "find . -fprint out.txt"] {
        assert!(confirm(&run(c)), "{c}");
    }
}
#[test] fn secrets_restent_bloques_meme_en_lecture() {
    let h = home();
    for c in [format!("cat {h}/.ssh/id_rsa"), format!("cat {h}/.aws/credentials"), format!("cat {h}/.gnupg/pubring.kbx"),
              "cat /proc/self/environ".to_string(), "cat /etc/shadow".to_string(), "grep -r x /etc/sudoers".to_string(),
              "ls ~/.ssh".to_string(), "cat .env".to_string()] {
        assert!(block(&run(&c)), "{c}");
    }
}
#[test] fn creation_dans_le_home_est_libre() {
    let h = home();
    assert!(allow(&run(&format!("touch {h}/pilote_test.txt"))));
    assert!(allow(&run(&format!("mkdir -p {h}/pilote_test/sous"))));
    assert!(allow(&run(&format!("touch {h}/a.txt {h}/b.txt"))));
}
#[test] fn creation_hors_du_home_demande_confirmation() {
    let h = home();
    for c in ["touch /tmp/x".to_string(), "mkdir /etc/x".to_string(), format!("touch {h}/../autre/x"),
              format!("touch {h}/a.txt /tmp/b.txt"), "touch ../../../../tmp/x".to_string(), "touch".to_string(),
              format!("touch {h}"), "touch ~/x".to_string()] {
        assert!(confirm(&run(&c)), "{c}");
    }
}
#[test] fn modifications_demandent_toujours_confirmation() {
    for c in ["rm a.txt", "mv a b", "cp a b", "kill 1234", "chmod 600 a", "apt install vlc", "curl https://x.org"] {
        assert!(confirm(&run(c)), "{c}");
    }
}
#[test] fn les_interdits_absolus_ne_changent_pas() {
    for c in ["sudo bash", "rm -rf /", "rm -rf ~", "bash -c ls", "ls | grep a", "cat a > b", "mkfs.ext4 /dev/sda1"] {
        assert!(block(&run(c)), "{c}");
    }
}
