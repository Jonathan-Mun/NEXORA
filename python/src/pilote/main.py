"""Chat texte : vrai Classificateur, vrai Langage (Groq), vrai moteur Rust (avec son Garde)."""
from pilote.bus.client import EngineClient, EngineError
from pilote.gateway.factory import build_gateway
from pilote.session import Session
from pilote.stubs.classifier import _norm

YES = {"oui", "ok", "d'accord", "vas-y", "confirme", "yes", "fais-le", "ok fais-le", "oui vas-y"}


def ask_confirmation(resp: dict) -> bool:
    cmd = " ".join([resp["program"], *resp["args"]])
    print(f"pilote> Le Garde demande confirmation pour « {cmd} » ({resp.get('reason')}). Confirmez-vous ? (oui/non)")
    return _norm(input("vous> ")) in YES          # tout ce qui n'est pas un « oui » explicite annule


def main() -> None:
    try:
        gateway = build_gateway()
        eng = EngineClient()
        eng.connect()
    except (RuntimeError, EngineError) as e:
        print(f"Erreur : {e}")
        return
    mode = "dry-run" if eng.submit("date").get("dry_run") else "EXÉCUTION RÉELLE"
    print(f"Pilote ({mode}). Dites « reprends » après un arrêt d'urgence, « quit » pour quitter.")
    session = Session(gateway, eng, ask_confirmation)
    with eng:
        while True:
            try:
                text = input("vous> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not text:
                continue
            if text in ("quit", "exit"):
                break
            try:
                if text == "reprends":
                    session.say("Reprise." if eng.resume().get("decision") == "resumed" else "Rien à reprendre.")
                    continue
                t = session.handle(text)
            except EngineError as e:
                print(f"Erreur moteur : {e}")
                break
            extra = f" | {t['error']}" if t["kind"] == "unclear" and t.get("error") else ""
            print(f"        [{t['kind']} | classification {t['classify_ms']} ms | suite {t['rest_ms']} ms{extra}]")


if __name__ == "__main__":
    main()
