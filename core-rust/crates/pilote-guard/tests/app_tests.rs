use pilote_guard::{evaluate, Catalog, Decision};
use serde_json::json;

fn catalog() -> Catalog {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../config/commands.toml");
    Catalog::from_toml_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}

#[test]
fn application_connue_est_lancee_en_arriere_plan() {
    match evaluate(&catalog(), "open_app", &json!({"app": "firefox"})) {
        Decision::Allow(r) => {
            assert!(r.detached);
            assert_eq!(r.program, "firefox");
            assert!(r.args.is_empty());
        }
        d => panic!("attendu Allow, obtenu {d:?}"),
    }
}

#[test]
fn application_inconnue_est_bloquee() {
    for app in ["rm", "inconnue", "/usr/bin/firefox", "firefox --evil"] {
        assert!(matches!(evaluate(&catalog(), "open_app", &json!({"app": app})), Decision::Block(_)), "{app}");
    }
}

#[test]
fn commande_normale_n_est_pas_detachee() {
    match evaluate(&catalog(), "date", &json!({})) {
        Decision::Allow(r) => assert!(!r.detached),
        d => panic!("attendu Allow, obtenu {d:?}"),
    }
}
