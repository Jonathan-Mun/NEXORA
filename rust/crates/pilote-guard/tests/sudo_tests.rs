use pilote_guard::{evaluate, Catalog, Decision};
use serde_json::json;

fn catalog() -> Catalog {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../config/commands.toml");
    Catalog::from_toml_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}
fn run(cmd: &str) -> Decision {
    evaluate(&catalog(), "run_command", &json!({"command": cmd}))
}

#[test] fn sudo_demande_toujours_confirmation() {
    for c in ["sudo apt update", "sudo apt install -y vlc", "sudo systemctl restart ssh", "sudo ls /root", "sudo rm /tmp/x"] {
        match run(c) {
            Decision::Confirm(r, why) => {
                assert_eq!(r.program, "sudo", "{c}");
                assert!(why.contains("mot de passe"), "{c}");
            }
            d => panic!("{c}: attendu Confirm, obtenu {d:?}"),
        }
    }
}
#[test] fn sudo_conserve_la_commande_exacte() {
    match run("sudo apt install -y vlc") {
        Decision::Confirm(r, _) => assert_eq!(r.args, vec!["apt", "install", "-y", "vlc"]),
        d => panic!("{d:?}"),
    }
}
#[test] fn sudo_dangereux_est_bloque() {
    for c in ["sudo", "sudo -i", "sudo -s", "sudo -S ls", "sudo -u root ls", "sudo bash", "sudo sh -c ls", "sudo su",
              "sudo sudo ls", "sudo visudo", "sudo passwd", "sudo usermod -aG sudo x", "sudo rm -rf /", "sudo rm -rf ~",
              "sudo chmod -R 777 /", "sudo mv /etc /tmp/x", "sudo python3 -c 1", "sudo env bash", "sudo vim /etc/hosts",
              "sudo cat /etc/shadow", "sudo cat ~/.ssh/id_rsa", "sudo ls | grep a", "sudo cp x /etc/passwd",
              "sudo dd if=/dev/zero of=/dev/sda",
              "sudo rm -rf / && sudo ls", "sudo bash && sudo ls", "sudo apt update > /tmp/log"] {
        assert!(matches!(run(c), Decision::Block(_)), "{c} devrait être bloqué");
    }
}

#[test] fn sudo_enchainement_multi_autorise_avec_confirmation() {
    match run("sudo apt update && sudo apt upgrade -y") {
        Decision::Confirm(r, why) => {
            assert_eq!(r.program, "/bin/sh");
            assert_eq!(r.args[0], "-c");
            assert!(r.args[1].contains("sudo -A -- apt update && sudo -A -- apt upgrade -y"), "{}", r.args[1]);
            assert!(why.contains("sudo") && why.contains("mot de passe"), "{why}");
        }
        d => panic!("attendu Confirm multi-sudo, obtenu {d:?}"),
    }
}
