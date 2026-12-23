"""Tests unitaires des outils additifs NEXORA V1 (apps, file_filter, smart_search/youtube)."""
from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from unittest import mock

from nexora_intelligence.runtime.worker import NexoraWorker
from nexora_intelligence.synthesis.response_generator import synthesize_report
from nexora_intelligence.tools.browser import search as bsearch
from nexora_intelligence.tools.system import apps, file_filter


def test_app_check_detects_path_and_suggests_install_when_missing() -> None:
    with tempfile.TemporaryDirectory() as td:
        fake_bin = Path(td) / "mytestapp"
        fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_bin.chmod(0o755)
        with mock.patch("shutil.which", side_effect=lambda name: str(fake_bin) if name == "mytestapp" else None):
            res_ok = apps.check_app({"app": "mytestapp"})
            assert res_ok["ok"] is True
            assert res_ok["data"]["installed"] is True
            assert res_ok["data"]["source"] == "path"

    res_miss = apps.check_app({"app": "application_inexistante_xyz_999"})
    assert res_miss["ok"] is True
    assert res_miss["data"]["installed"] is False
    assert res_miss["data"]["needs_install_confirmation"] is True
    assert isinstance(res_miss["data"]["install_suggestions"], list) and res_miss["data"]["install_suggestions"]


def test_app_check_detects_desktop_and_snap_alias() -> None:
    with tempfile.TemporaryDirectory() as td:
        dfile = Path(td) / "org.localsend.localsend_app.desktop"
        dfile.write_text(
            "[Desktop Entry]\nType=Application\nName=LocalSend\nExec=/bin/true %U\n",
            encoding="utf-8",
        )
        with mock.patch.object(apps, "_DESKTOP_DIRS", (Path(td),)):
            with mock.patch.object(apps, "_find_in_local_toml", return_value=None), mock.patch.object(apps, "_find_in_path_and_snap", return_value=None):
                hit = apps.resolve_app("localsend")
                assert hit is not None
                assert hit["source"] == "desktop"
                assert hit["command"][0] == "/bin/true"


def test_launch_app_is_detached_and_non_blocking() -> None:
    fake_proc = mock.MagicMock()
    fake_proc.pid = 4242
    fake_proc.poll.return_value = None
    t0 = time.perf_counter()
    with mock.patch.object(apps, "resolve_app", return_value={"source": "snap", "command": ["/snap/bin/brave"], "binary": "/snap/bin/brave", "desktop_name": "Brave"}):
        with mock.patch("subprocess.Popen", return_value=fake_proc) as popen_mock:
            res = apps.launch_app({"app": "brave"})
    elapsed = time.perf_counter() - t0
    assert res["ok"] is True
    assert res["data"]["launched"] is True
    assert res["data"]["detached"] is True
    assert res["data"]["source"] == "snap"
    assert res["data"]["pid"] == 4242
    assert elapsed < 0.5
    kwargs = popen_mock.call_args.kwargs
    assert kwargs["start_new_session"] is True
    assert kwargs["close_fds"] is True
    assert kwargs["stdin"] is apps.subprocess.DEVNULL
    assert kwargs["stdout"] is apps.subprocess.DEVNULL
    assert kwargs["stderr"] is apps.subprocess.DEVNULL


def test_launch_app_missing_proposes_install() -> None:
    with mock.patch.object(apps, "resolve_app", return_value=None):
        res = apps.launch_app({"app": "localsend"})
    assert res["ok"] is True
    assert res["data"]["installed"] is False
    assert res["data"]["launched"] is False
    assert res["data"]["needs_install_confirmation"] is True
    assert any("localsend" in cmd for cmd in res["data"]["install_suggestions"])


def test_list_files_filtered_strict_non_recursive_and_multi_ext() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        dl = root / "Téléchargements"
        dl.mkdir()
        (dl / "a.zip").write_bytes(b"123")
        (dl / "roman.epub").write_bytes(b"epub")
        (dl / "rapport.pdf").write_bytes(b"pdf")
        (dl / "photo.png").write_bytes(b"png")
        sub = dl / "Datasets"
        sub.mkdir()
        (sub / "nested.zip").write_bytes(b"nested")
        (sub / "nested.pdf").write_bytes(b"nestedpdf")

        with mock.patch("pathlib.Path.home", return_value=root):
            r_zip = file_filter.list_files_filtered({"directory": "Téléchargements", "recursive": False, "extensions": [".zip"]})
            assert r_zip["ok"] is True
            names_zip = [x["name"] for x in r_zip["data"]["items"]]
            assert names_zip == ["a.zip"], f"Ne doit pas inclure les sous-dossiers : {names_zip}"

            r_zip_rec = file_filter.list_files_filtered({"directory": "Téléchargements", "recursive": True, "extensions": [".zip"]})
            assert sorted(x["name"] for x in r_zip_rec["data"]["items"]) == ["a.zip", "nested.zip"]

            r_books = file_filter.list_files_filtered({"directory": "Téléchargements", "recursive": False, "extensions": ["epub", ".pdf"]})
            assert sorted(x["name"] for x in r_books["data"]["items"]) == ["rapport.pdf", "roman.epub"]


def test_select_files_by_name_novels_vs_reports() -> None:
    items = [
        {"path": "/home/u/Téléchargements/50 nuances de gris.epub", "name": "50 nuances de gris.epub", "ext": ".epub"},
        {"path": "/home/u/Téléchargements/Manuel dEpictete.pdf", "name": "Manuel dEpictete.pdf", "ext": ".pdf"},
        {"path": "/home/u/Téléchargements/Rapport_TP2_MRI.pdf", "name": "Rapport_TP2_MRI.pdf", "ext": ".pdf"},
        {"path": "/home/u/Téléchargements/TP2 model Rapport.pdf", "name": "TP2 model Rapport.pdf", "ext": ".pdf"},
        {"path": "/home/u/Téléchargements/Facture_EDF.pdf", "name": "Facture_EDF.pdf", "ext": ".pdf"},
    ]
    res = file_filter.select_files_by_name({"items": items, "criteria": "ceux qui sont des romans", "use_llm": False})
    assert res["ok"] is True
    picked = [x["name"] for x in res["data"]["items"]]
    assert "50 nuances de gris.epub" in picked
    assert "Manuel dEpictete.pdf" in picked
    assert "Rapport_TP2_MRI.pdf" not in picked
    assert "TP2 model Rapport.pdf" not in picked
    assert "Facture_EDF.pdf" not in picked
    assert len(res["data"]["paths"]) == 2


def test_youtube_html_parser_relevance_filter() -> None:
    yt_data = {
        "contents": {
            "twoColumnSearchResultsRenderer": {
                "primaryContents": {
                    "sectionListRenderer": {
                        "contents": [
                            {
                                "itemSectionRenderer": {
                                    "contents": [
                                        {
                                            "videoRenderer": {
                                                "videoId": "abcDEF12345",
                                                "title": {"runs": [{"text": "Kaaris - Tchoin"}]},
                                                "ownerText": {"runs": [{"text": "Kaaris"}]},
                                                "lengthText": {"simpleText": "3:45"},
                                                "shortViewCountText": {"simpleText": "100 M vues"},
                                            }
                                        },
                                        {
                                            "videoRenderer": {
                                                "videoId": "dQw4w9WgXcQ",
                                                "title": {"runs": [{"text": "Damso - Θ. Macarena (Clip officiel)"}]},
                                                "ownerText": {"runs": [{"text": "Damso"}]},
                                                "lengthText": {"simpleText": "3:36"},
                                                "shortViewCountText": {"simpleText": "85 M vues"},
                                            }
                                        },
                                    ]
                                }
                            }
                        ]
                    }
                }
            }
        }
    }
    fake_html = f"<html><script>var ytInitialData = {json.dumps(yt_data)};</script></html>"
    res = bsearch.parse_youtube_html(fake_html, "trouve moi un bon son de Damso", max_results=5)
    assert len(res) == 1
    assert res[0]["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert "Damso" in res[0]["title"]
    assert res[0]["duration"] == "3:36"


def test_ddg_html_parser_and_url_unwrap() -> None:
    fake_ddg = (
        '<div class="result">'
        '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.lequipe.fr%2FFootball%2Freal-madrid">Real Madrid 3-1 Betis : score final</a>'
        '<a class="result__snippet">Le Real Madrid s&apos;est imposé 3-1 dimanche soir au Bernabéu.</a>'
        '</div>'
    )
    res = bsearch.parse_ddg_html(fake_ddg, max_results=5)
    assert len(res) == 1
    assert res[0]["url"] == "https://www.lequipe.fr/Football/real-madrid"
    assert "3-1" in res[0]["snippet"]


def test_synthesis_formats_new_tool_shapes() -> None:
    report_missing = {
        "request_id": "t1",
        "status": "success",
        "tasks": [{
            "id": "t1",
            "objective": "Ouvrir localsend",
            "status": "success",
            "result": {
                "app": "localsend",
                "installed": False,
                "needs_install_confirmation": True,
                "install_suggestions": ["sudo snap install localsend"],
            },
        }],
    }
    txt = synthesize_report("ouvre localsend", report_missing, llm=None)
    assert "n'est pas installée" in txt and "sudo snap install localsend" in txt

    report_sel = {
        "request_id": "t2",
        "status": "success",
        "tasks": [{
            "id": "t2",
            "objective": "Sélectionner les romans",
            "status": "success",
            "result": {
                "criteria": "romans",
                "candidate_count": 5,
                "selected_count": 2,
                "items": [
                    {"name": "50 nuances.epub", "reason": "Format livre"},
                    {"name": "Manuel dEpictete.pdf", "reason": "Titre livre"},
                ],
            },
        }],
    }
    txt2 = synthesize_report("sélectionne les romans", report_sel, llm=None)
    assert "2/5" in txt2 and "50 nuances.epub" in txt2


def test_worker_exposes_all_new_tools_and_keeps_existing() -> None:
    w = NexoraWorker()
    listed = set(w.handle("list_tools", {})["tools"])
    for expected in (
        "system.find_files",
        "system.info",
        "system.check_app",
        "system.launch_app",
        "system.list_files_filtered",
        "system.select_files_by_name",
        "browser.youtube_search",
        "browser.smart_search",
    ):
        assert expected in listed, f"Outil manquant : {expected}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"[OK] {name}")
    print("=== TOUS LES TESTS OUTILS ADDITIFS V1 PASSENT ===")
