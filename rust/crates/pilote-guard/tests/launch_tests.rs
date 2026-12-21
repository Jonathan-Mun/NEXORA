use pilote_guard::{evaluate, Catalog, Decision};
use serde_json::json;

fn catalog() -> Catalog {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../config/commands.toml");
    Catalog::from_toml_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}
fn run(cmd: &str) -> Decision { evaluate(&catalog(), "run_command", &json!({"command": cmd})) }
fn launch(cmd: &str) -> Decision { evaluate(&catalog(), "launch_program", &json!({"command": cmd})) }

#[test] fn les_logiciels_graphiques_sont_lances_en_arriere_plan() {
    for c in ["vlc --fullscreen /tmp/a.mp4", "mpv /tmp/a.mp4", "firefox", "brave https://exemple.org", "gimp"] {
        match run(c) { Decision::Allow(r) => assert!(r.detached, "{c}"), d => panic!("{c}: {d:?}") }
    }
    match run("ls -l") { Decision::Allow(r) => assert!(!r.detached), d => panic!("{d:?}") }
}
#[test] fn launch_program_lance_n_importe_quel_programme_en_arriere_plan() {
    match launch("monlogiciel --option /tmp/x") {
        Decision::Allow(r) => { assert!(r.detached); assert_eq!(r.program, "monlogiciel"); assert_eq!(r.args, vec!["--option", "/tmp/x"]); }
        d => panic!("{d:?}"),
    }
    assert!(matches!(launch("rm /tmp/x"), Decision::Confirm(r, _) if r.detached));
}
#[test] fn launch_program_garde_les_interdits() {
    for c in ["bash", "rm -rf /", "cat ~/.ssh/id_rsa", "sudo vlc", "vlc | tee x", "vlc > /tmp/x", "vlc $(id)", "vlc &"] {
        assert!(matches!(launch(c), Decision::Block(_)), "{c}");
    }
    assert!(matches!(evaluate(&catalog(), "launch_program", &json!({"command": "vlc", "x": 1})), Decision::Block(_)));
}
