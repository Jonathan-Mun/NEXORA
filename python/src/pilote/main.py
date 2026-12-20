"""Chat texte : vrai Classificateur, vrai Langage (Groq), vrai moteur Rust (avec son Garde)."""
from pilote.bus.client import EngineClient, EngineError
from pilote.gateway.factory import build_gateway
from pilote.session import Session
from pilote.stubs.classifier import _norm

YES = {"oui", "ok", "d'accord", "vas-y", "confirme", "yes", "fais-le", "ok fais-le", "oui vas-y"}


def show_progress(msg: dict) -> None:
    """Affiche la progression d'une commande longue, en direct."""
    if msg.get("event") == "alive":
        print(f"   … toujours en cours ({msg.get('elapsed_s', 0)} s)", flush=True)
    else:
        mark = "│" if msg.get("stream") == "out" else "!"
        print(f"   {mark} {msg.get('line', '')[:160]}", flush=True)


def ask_confirmation(resp: dict) -> bool:
    cmd = " ".join([resp["program"], *resp["args"]])
    print(f"pilote> Le Garde demande confirmation pour « {cmd} » ({resp.get('reason')}). Confirmez-vous ? (oui/non)")
    yes = _norm(input("vous> ")) in YES          # tout ce qui n'est pas un « oui » explicite annule
    if yes and resp.get("program") == "sudo" and not resp.get("dry_run"):
        print("pilote> Je lance. Une fenêtre va demander votre mot de passe ; la progression s'affiche ci-dessous.",
              flush=True)
    return yes


def connect() -> EngineClient:
    eng = EngineClient()
    eng.on_progress = show_progress
    eng.connect()
    return eng


def main() -> None:
    try:
        gateway = build_gateway(role="classifier")
        repair_gw = build_gateway(role="repair")
        language_gw = build_gateway(role="language")
        eng = connect()
    except (RuntimeError, EngineError) as e:
        print(f"Erreur : {e}")
        return
    mode = "dry-run" if eng.submit("date").get("dry_run") else "EXÉCUTION RÉELLE"
    print(f"Pilote ({mode}). Dites « reprends » après un arrêt d'urgence, « quit » pour quitter.")
    session = Session(gateway, eng, ask_confirmation, repair_gateway=repair_gw, language_gateway=language_gw)
    try:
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
            except (KeyboardInterrupt, EngineError) as e:
                if isinstance(e, KeyboardInterrupt):
                    print("\npilote> Interrompu. Si une commande tournait, elle continue en arrière-plan ; "
                          "dites « stop » pour l'arrêter.")
                else:
                    print(f"pilote> Le moteur ne répond plus à temps ({e}). La commande peut continuer en arrière-plan.")
                eng.close()
                try:
                    eng = connect()
                    session.eng = eng
                except EngineError as e2:
                    print(f"Erreur : {e2}")
                    break
                continue
            extra = f" | {t['error']}" if t["kind"] == "unclear" and t.get("error") else ""
            print(f"        [{t['kind']} | classification {t['classify_ms']} ms | suite {t['rest_ms']} ms{extra}]")
    finally:
        eng.close()


if __name__ == "__main__":
    main()
