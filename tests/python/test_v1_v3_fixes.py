"""Tests unitaires V1.3 : stdout bash, listes courtes <li>, filtre ps."""
from __future__ import annotations

from unittest import mock

from nexora_intelligence.synthesis.response_generator import report_needs_llm, synthesize_report
from nexora_intelligence.tools.browser import reader
from nexora_intelligence.tools.system import inspect_pc


def test_stdout_bash_is_shown_and_triggers_llm() -> None:
    long_df = "Filesystem      Size  Used Avail Use% Mounted on\n/dev/nvme0n1p2  116G   64G   52G  56% /\n" + ("tmpfs 1.6G 0 1.6G 0% /run/x\n" * 10)
    report = {
        "request_id": "bash1",
        "status": "success",
        "tasks": [{
            "id": "t1",
            "objective": "Disque",
            "status": "success",
            "result": {"command": "df -h", "returncode": 0, "stdout": long_df, "stderr": ""},
        }],
    }
    assert report_needs_llm(report) is True
    txt = synthesize_report("espace disque libre ?", report, llm=None)
    assert "52G" in txt and "/dev/nvme0n1p2" in txt


def test_reader_keeps_short_list_items() -> None:
    html_doc = """
    <html><body>
      <h2>Les 24 communes de Kinshasa</h2>
      <ul>
        <li>Gombe</li>
        <li>Limete</li>
        <li>Ngaliema</li>
        <li>Bandalungwa</li>
        <li>Kintambo</li>
      </ul>
    </body></html>
    """
    ext = reader.extract_article_text(html_doc)
    for commune in ("Gombe", "Limete", "Ngaliema", "Bandalungwa", "Kintambo"):
        assert commune in ext["paragraphs"], f"Commune perdue : {commune}"
    excerpt = reader._select_relevant_excerpt(ext["paragraphs"], "Liste moi les 24 communes de Kinshasa")
    assert "Gombe" in excerpt and "Ngaliema" in excerpt


def test_inspect_pc_excludes_ps_from_top_cpu() -> None:
    fake_ps = "COMMAND %CPU %MEM\nps 300.0 0.1\nbrave 45.2 9.4\ncode 12.1 5.3\n"
    with mock.patch("subprocess.check_output", return_value=fake_ps):
        res = inspect_pc.cpu_usage({})
    names = [p["name"] for p in res["data"]["top_cpu_processes"]]
    assert "ps" not in names
    assert "brave" in names and "code" in names


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"[OK] {name}")
    print("=== TOUS LES TESTS V1.3 PASSENT ===")
