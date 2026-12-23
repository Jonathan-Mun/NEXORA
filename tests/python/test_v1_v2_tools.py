"""Tests unitaires du patch additif V1.2 (reader, cpu_usage, list_installed_apps, clean_reply)."""
from __future__ import annotations

import tempfile
from pathlib import Path
from unittest import mock

from nexora_intelligence.runtime.worker import NexoraWorker
from nexora_intelligence.synthesis.response_generator import clean_reply, synthesize_report
from nexora_intelligence.tools.browser import reader
from nexora_intelligence.tools.system import inspect_pc


def test_article_extractor_reads_score_and_strips_noise() -> None:
    html_doc = """
    <html><head><title>Real Madrid - Osasuna : 5-0</title>
    <meta property="og:description" content="Le Real Madrid a écrasé Osasuna 5-0 en Liga avec un doublé de Mbappé."></head>
    <body>
      <nav>Accueil Menu Connexion Abonnez-vous</nav>
      <script>var secret = 'ignore me';</script>
      <article>
        <p>Accepter les cookies pour continuer la navigation sur le site.</p>
        <p>Le Real Madrid s'est imposé largement sur le score de 5-0 face à Osasuna samedi soir au Bernabéu.</p>
        <p>Kylian Mbappé a inscrit deux buts et délivré une passe décisive durant cette rencontre.</p>
      </article>
      <footer>Copyright 2026 Tous droits réservés</footer>
    </body></html>
    """
    ext = reader.extract_article_text(html_doc)
    joined = " ".join(ext["paragraphs"])
    assert "5-0" in joined
    assert "Mbappé" in joined
    assert "ignore me" not in joined
    assert "Accepter les cookies" not in joined
    assert "Tous droits réservés" not in joined


def test_research_reads_page_and_compacts_results() -> None:
    fake_search = {
        "ok": True,
        "data": {
            "mode": "news",
            "results": [
                {"title": "Real Madrid - Osasuna", "url": "https://www.ouest-france.fr/sport/real-osasuna", "snippet": "En direct"},
            ],
        },
    }
    fake_article = {
        "source_name": "Ouest-France",
        "title": "Real Madrid - Osasuna : 5-0",
        "excerpt": "Le Real Madrid s'est imposé 5-0 face à Osasuna avec un triplé de Mbappé.",
        "url": "https://www.ouest-france.fr/sport/real-osasuna",
    }
    fake_httpx = mock.MagicMock()
    fake_httpx.Client.return_value.__enter__.return_value = mock.MagicMock()
    with (
        mock.patch.object(reader, "httpx", fake_httpx),
        mock.patch.object(reader.bsearch, "smart_search", return_value=fake_search),
        mock.patch.object(reader, "_fetch_one_article", return_value=fake_article),
    ):
        res = reader.research({"query": "score real madrid osasuna", "max_pages": 2})
    assert res["ok"] is True
    assert res["data"]["readable_count"] == 1
    assert "5-0" in res["data"]["answer_sources"][0]["excerpt"]
    assert res["data"]["answer_sources"][0]["source_name"] == "Ouest-France"
    # Vérifie que les URLs brutes ne polluent pas results envoyé au LLM de synthèse
    assert "url" not in res["data"]["results"][0]


def test_cpu_usage_parses_proc_stat() -> None:
    a = inspect_pc._parse_proc_stat_cpu("cpu  1000 0 200 8800 0 0 0 0 0 0\n")
    b = inspect_pc._parse_proc_stat_cpu("cpu  1250 0 250 9500 0 0 0 0 0 0\n")
    assert a == (10000, 8800) and b == (11000, 9500)
    res = inspect_pc.cpu_usage({})
    assert res["ok"] is True
    assert res["data"]["cpu_percent"] is not None
    assert 0.0 <= res["data"]["cpu_percent"] <= 100.0


def test_list_installed_apps_dedups_and_filters() -> None:
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "brave.desktop").write_text("[Desktop Entry]\nType=Application\nName=Brave\n", encoding="utf-8")
        (d / "vlc.desktop").write_text("[Desktop Entry]\nType=Application\nName=VLC\n", encoding="utf-8")
        (d / "hidden.desktop").write_text("[Desktop Entry]\nType=Application\nName=Secret\nNoDisplay=true\n", encoding="utf-8")
        with (
            mock.patch.object(inspect_pc, "_DESKTOP_DIRS", (d,)),
            mock.patch("shutil.which", return_value=None),
            mock.patch.dict("os.environ", {"NEXORA_ROOT": str(d)}, clear=False),
        ):
            all_res = inspect_pc.list_installed_apps({})
            assert all_res["ok"] is True
            assert "Brave" in all_res["data"]["app_names"]
            assert "VLC" in all_res["data"]["app_names"]
            assert "Secret" not in all_res["data"]["app_names"]

            flt_res = inspect_pc.list_installed_apps({"filter": "brave"})
            assert flt_res["data"]["app_names"] == ["Brave"]


def test_clean_reply_strips_rss_urls_and_boilerplate() -> None:
    raw = (
        "La recherche web effectuée via l'action browser.smart_search a réussi avec le statut success. "
        "Le Real Madrid a battu Osasuna 5-0 (https://news.google.com/rss/articles/CBMiqAJBVV95cUxPbkxLa2R2aC?oc=5) "
        "d'après Ouest-France. "
        "Aucun autre fichier, volume ou état PC n'a été manipulé dans ce rapport."
    )
    cleaned = clean_reply(raw)
    assert "news.google.com/rss" not in cleaned
    assert "Aucun autre fichier" not in cleaned
    assert "5-0" in cleaned and "Ouest-France" in cleaned


def test_synthesis_formats_cpu_and_apps() -> None:
    r_cpu = {
        "request_id": "c1",
        "status": "success",
        "tasks": [{
            "id": "t1",
            "objective": "CPU",
            "status": "success",
            "result": {
                "cpu_percent": 31.4,
                "cpu_cores": 4,
                "load_avg_1m": 1.25,
                "top_cpu_processes": [{"name": "brave", "cpu_pct": 22.1, "mem_pct": 9.8}],
            },
        }],
    }
    txt = synthesize_report("cpu ?", r_cpu, llm=None)
    assert "31,4 %" in txt or "31.4 %" in txt
    assert "brave" in txt

    r_apps = {
        "request_id": "a1",
        "status": "success",
        "tasks": [{
            "id": "t1",
            "objective": "Apps",
            "status": "success",
            "result": {
                "total_count": 3,
                "app_names": ["Blender", "Brave", "LocalSend"],
            },
        }],
    }
    txt2 = synthesize_report("liste les apps", r_apps, llm=None)
    assert "3 application" in txt2 and "Blender" in txt2 and "LocalSend" in txt2


def test_worker_has_v1_2_tools_and_keeps_all_previous() -> None:
    w = NexoraWorker()
    listed = set(w.handle("list_tools", {})["tools"])
    for expected in (
        "system.find_files",
        "system.run_command",
        "system.check_app",
        "system.launch_app",
        "system.list_files_filtered",
        "system.select_files_by_name",
        "browser.youtube_search",
        "browser.smart_search",
        "browser.research",
        "system.cpu_usage",
        "system.list_installed_apps",
    ):
        assert expected in listed, f"Outil manquant : {expected}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"[OK] {name}")
    print("=== TOUS LES TESTS V1.2 PASSENT ===")
