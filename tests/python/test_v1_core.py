"""Tests bout-en-bout de intelligence-python/ (schémas, planificateur, outils, worker NDJSON)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from nexora_intelligence.runtime.worker import NexoraWorker
from nexora_intelligence.synthesis.response_generator import strip_latex, synthesize_report
from nexora_intelligence.tools.registry import build_default_registry


class FakeLLM:
    def __init__(self, outputs: list[str]) -> None:
        self.outputs = list(outputs)
        self.calls = 0

    def complete(self, _req):
        txt = self.outputs[min(self.calls, len(self.outputs) - 1)]
        self.calls += 1
        return SimpleNamespace(text=txt, provider="fake", model="fake-1", latency_ms=1)


def test_find_files_no_regex_hijack() -> None:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        (p / "clip.mp4").write_bytes(b"video")
        (p / "photo.jpg").write_bytes(b"img")
        # Confiner sous $HOME pour le test
        home_sub = Path.home() / ".nexora_v1_test_tmp"
        home_sub.mkdir(exist_ok=True)
        try:
            vf = home_sub / "episode_01.mp4"
            imf = home_sub / "cover.jpg"
            vf.write_bytes(b"0123")
            imf.write_bytes(b"5678")
            w = NexoraWorker()
            res = w.handle("execute_tool", {"action": "system.find_files", "params": {"kind": "video", "directory": str(home_sub)}})
            assert res["ok"] is True
            assert res["data"]["count"] == 1
            assert res["data"]["items"][0]["name"] == "episode_01.mp4"
        finally:
            for f in home_sub.glob("*"):
                f.unlink(missing_ok=True)
            home_sub.rmdir()


def test_planner_validates_and_retries_invalid_json() -> None:
    bad = "pas du json"
    good = json.dumps({
        "mode": "plan",
        "tasks": [{
            "id": "task_001",
            "objective": "List videos in Downloads",
            "execution_mode": "sequential",
            "depends_on": [],
            "subtasks": [{
                "id": "s1",
                "action": "system.find_files",
                "instruction": "Find video files",
                "input": {"kind": "video", "directory": "Téléchargements"},
                "output": "videos",
                "depends_on": [],
            }],
        }],
    })
    llm = FakeLLM([bad, good])
    w = NexoraWorker(llm_factory=lambda _role: llm)
    plan = w.handle("plan", {"prompt": "Liste moi toutes les videos du dossier telechargements"})
    assert plan["mode"] == "plan"
    assert plan["tasks"][0]["subtasks"][0]["action"] == "system.find_files"
    assert llm.calls == 2


def test_deterministic_synthesis_skips_llm_and_strips_latex() -> None:
    llm = FakeLLM(["ne doit pas etre appele"])
    report = {
        "request_id": "r1",
        "status": "success",
        "tasks": [
            {"id": "t1", "objective": "Open URL", "status": "success", "result": {"url": "https://example.org", "browser": "brave"}},
            {"id": "t2", "objective": "Volume", "status": "success", "result": {"volume": 80}},
        ],
    }
    txt = synthesize_report("ouvre et règle volume", report, llm=llm)
    assert "https://example.org" in txt and "brave" in txt and "80 %" in txt
    assert llm.calls == 0
    assert "√(x)" in strip_latex(r"\sqrt{x}")


def test_csv_analysis_and_system_info() -> None:
    with tempfile.TemporaryDirectory() as td:
        csv_p = Path(td) / "data.csv"
        csv_p.write_text("a,b\n1,hello\n2,\n", encoding="utf-8")
        w = NexoraWorker()
        r_csv = w.handle("execute_tool", {"action": "documents.read_csv_summary", "params": {"path": str(csv_p)}})
        assert r_csv["ok"] and r_csv["data"]["rows"] == 2 and r_csv["data"]["missing_values"]["b"] == 1
        r_sys = w.handle("execute_tool", {"action": "system.info", "params": {}})
        assert r_sys["ok"] and r_sys["data"]["disk_total_gb"] > 0


def test_persistent_ndjson_worker_protocol() -> None:
    repo = Path(__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": str(repo / "intelligence-python/src")}
    proc = subprocess.Popen(
        [sys.executable, "-m", "nexora_intelligence.runtime.worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=str(repo),
        env=env,
    )
    assert proc.stdin and proc.stdout
    try:
        proc.stdin.write(json.dumps({"id": 1, "method": "ping", "params": {}}) + "\n")
        proc.stdin.flush()
        r1 = json.loads(proc.stdout.readline())
        assert r1["id"] == 1 and r1["ok"] is True and r1["result"]["pong"] is True

        proc.stdin.write(json.dumps({"id": 2, "method": "list_tools", "params": {}}) + "\n")
        proc.stdin.flush()
        r2 = json.loads(proc.stdout.readline())
        assert r2["id"] == 2 and "system.find_files" in r2["result"]["tools"]
    finally:
        proc.stdin.close()
        proc.wait(timeout=5)


def test_flat_task_normalizes_and_unknown_action_rejected() -> None:
    flat_good = json.dumps({
        "mode": "plan",
        "tasks": [
            {"id": "find_videos", "action": "system.find_files", "params": {"kind": "video", "directory": "Téléchargements"}},
            {"id": "vol", "action": "system.set_volume", "input": {"percent": 70}},
        ],
    })
    w = NexoraWorker(llm_factory=lambda _role: FakeLLM([flat_good]))
    plan = w.handle("plan", {"prompt": "liste videos et volume 70"})
    assert len(plan["tasks"]) == 2
    assert plan["tasks"][0]["subtasks"][0]["action"] == "system.find_files"
    assert plan["tasks"][0]["subtasks"][0]["input"]["kind"] == "video"
    assert plan["tasks"][1]["subtasks"][0]["input"]["percent"] == 70

    bad_action = json.dumps({
        "mode": "plan",
        "tasks": [{"id": "t1", "action": "system.nuke_everything", "input": {}}],
    })
    w_bad = NexoraWorker(llm_factory=lambda _role: FakeLLM([bad_action]))
    try:
        w_bad.handle("plan", {"prompt": "bad"})
        raise AssertionError("Action inconnue aurait dû être rejetée")
    except ValueError as exc:
        assert "Action inconnue" in str(exc)


def test_cross_task_dep_and_output_dep_resolution() -> None:
    plan_json = json.dumps({
        "mode": "plan",
        "tasks": [
            {
                "id": "task_001",
                "objective": "Find images",
                "subtasks": [
                    {"id": "t1_s1", "action": "system.find_files", "input": {"kind": "image", "directory": "Téléchargements"}, "output": "images"}
                ],
            },
            {
                "id": "task_002",
                "objective": "Open first image",
                "subtasks": [
                    {"id": "t2_s1", "action": "system.open_local_file", "depends_on": ["task_001"], "input": {"path": "$images.items[0].path"}},
                    {"id": "t2_s2", "action": "system.verify_file", "depends_on": ["t2_s1"], "input": {"path": "$images.items[0].path"}},
                ],
            },
        ],
    })
    w = NexoraWorker(llm_factory=lambda _role: FakeLLM([plan_json]))
    plan = w.handle("plan", {"prompt": "cherche image et ouvre la premiere"})
    assert plan["tasks"][1]["subtasks"][0]["depends_on"] == ["t1_s1"]


def test_git_status_expands_tilde_and_hides_stderr() -> None:
    w = NexoraWorker()
    res = w.handle("execute_tool", {"action": "development.git_status", "params": {"repo": "~/__nexora_does_not_exist__"}})
    assert res["ok"] is False
    assert "introuvable" in res["error"].lower()


def test_synthesis_reports_all_subtasks_bytes_and_news_urls() -> None:
    report = {
        "request_id": "r2",
        "status": "success",
        "tasks": [
            {
                "id": "t1",
                "objective": "News + Open + Write",
                "status": "success",
                "subtasks": [
                    {"id": "s1", "action": "browser.web_search", "status": "success", "data": {"results": [{"title": "Real Madrid gagne", "url": "https://example.com/rm"}]}},
                    {"id": "s2", "action": "browser.open_url", "status": "success", "data": {"browser": "brave", "url": "https://example.com/rm"}},
                    {"id": "s3", "action": "system.write_file", "status": "success", "data": {"path": "/tmp/note.txt", "size_bytes": 11}},
                ],
                "result": {"path": "/tmp/note.txt", "size_bytes": 11},
            },
            {
                "id": "t2",
                "objective": "Git",
                "status": "success",
                "result": {"repo": "/home/u/NEXORA", "git_status": "## arch/v1-nexora\n M a.py"},
            },
        ],
    }
    txt = synthesize_report("test", report, llm=None)
    assert "Real Madrid gagne" in txt and "https://example.com/rm" in txt
    assert "brave" in txt
    assert "11 octets" in txt
    assert "arch/v1-nexora" in txt


def test_sudo_chain_splits_safely_and_keeps_piped_sudo_blocked() -> None:
    chained = json.dumps({
        "mode": "plan",
        "tasks": [{
            "id": "t1",
            "objective": "Update PC",
            "subtasks": [
                {"id": "s1", "action": "system.run_command", "input": {"command": "sudo apt update && sudo apt upgrade -y"}},
                {"id": "s2", "action": "system.info", "depends_on": ["s1"], "input": {}},
            ],
        }],
    })
    w = NexoraWorker(llm_factory=lambda _role: FakeLLM([chained]))
    plan = w.handle("plan", {"prompt": "met le pc a jour"})
    subs = plan["tasks"][0]["subtasks"]
    assert [s["id"] for s in subs] == ["s1_1", "s1_2", "s2"]
    assert subs[0]["input"]["command"] == "sudo apt update"
    assert subs[1]["input"]["command"] == "sudo apt upgrade -y"
    assert subs[1]["depends_on"] == ["s1_1"]
    assert subs[2]["depends_on"] == ["s1_2"]

    piped = json.dumps({
        "mode": "plan",
        "tasks": [{
            "id": "t1",
            "objective": "Unsafe sudo",
            "subtasks": [
                {"id": "s1", "action": "system.run_command", "input": {"command": "sudo cat /etc/shadow | head && sudo apt update"}},
            ],
        }],
    })
    plan_p = NexoraWorker(llm_factory=lambda _role: FakeLLM([piped])).handle("plan", {"prompt": "unsafe"})
    assert len(plan_p["tasks"][0]["subtasks"]) == 1
    assert "|" in plan_p["tasks"][0]["subtasks"][0]["input"]["command"]


def test_volume_parsers_and_unwrap_bing_url() -> None:
    from nexora_intelligence.tools.browser.web import unwrap_result_url
    from nexora_intelligence.tools.system.volume import _parse_amixer_volume, _parse_wpctl_volume

    assert _parse_wpctl_volume("Volume: 0.70") == (70, False)
    assert _parse_wpctl_volume("Volume: 1.00 [MUTED]") == (100, True)
    assert _parse_amixer_volume("Mono: Playback 65536 [75%] [on]") == (75, False)
    assert _parse_amixer_volume("Mono: Playback 0 [0%] [off]") == (0, True)

    bing = "http://www.bing.com/news/apiclick.aspx?ref=FexRss&url=https%3a%2f%2fwww.phoronix.com%2fnews%2fLinux-7.3&mkt=en-ww"
    assert unwrap_result_url(bing) == "https://www.phoronix.com/news/Linux-7.3"
    assert unwrap_result_url("https://example.org/direct") == "https://example.org/direct"


def test_synthesis_shows_read_content_and_verified_volume() -> None:
    report = {
        "request_id": "r3",
        "status": "success",
        "tasks": [
            {"id": "t1", "objective": "Volume", "status": "success", "result": {"volume": 80, "actual_volume": 80, "muted": False, "tool": "wpctl"}},
            {"id": "t2", "objective": "Read", "status": "success", "result": {"path": "/tmp/a.txt", "content": "Bonjour NEXORA"}},
        ],
    }
    txt = synthesize_report("test", report, llm=None)
    assert "80 %" in txt and "wpctl" in txt and "vérifié" in txt
    assert "Bonjour NEXORA" in txt


def test_find_files_pattern_size_trash_and_reject_unresolved_ref() -> None:
    from nexora_intelligence.tools.system import filesystem, terminal

    home_sub = Path.home() / ".nexora_trash_test_tmp"
    home_sub.mkdir(exist_ok=True)
    small = home_sub / "nexora_note_test.txt"
    big = home_sub / "nexora_big_test.txt"
    try:
        small.write_bytes(b"hello")
        big.write_bytes(b"x" * 4096)

        found = terminal.find_files({"kind": "document", "directory": str(home_sub), "pattern": "nexora txt", "max_size_kb": 1})
        assert found["ok"] and found["data"]["count"] == 1
        assert found["data"]["items"][0]["name"] == "nexora_note_test.txt"

        bad_cmd = terminal.run_command({"command": "rm -f $files_to_delete.items[0].path"})
        assert bad_cmd["ok"] is False and "non résolue" in bad_cmd["error"]

        dry = filesystem.trash_files({"items": found["data"]["items"]}, dry_run=True)
        assert dry["ok"] and dry["data"]["count"] == 1 and small.exists()

        res = filesystem.trash_files({"items": found["data"]["items"]}, dry_run=False)
        assert res["ok"] and res["verified"] and not small.exists()
        assert "corbeille" in synthesize_report("trash", {"status": "success", "tasks": [{"id": "t1", "objective": "Trash", "status": "success", "result": res["data"]}]})
    finally:
        for f in home_sub.glob("*"):
            f.unlink(missing_ok=True)
        if home_sub.exists():
            home_sub.rmdir()
        for t in (Path.home() / ".local/share/Trash/files").glob("nexora_note_test*"):
            t.unlink(missing_ok=True)
        for t in (Path.home() / ".local/share/Trash/info").glob("nexora_note_test*"):
            t.unlink(missing_ok=True)


def test_move_files_creates_dir_handles_duplicates_and_skips_already_inside() -> None:
    import shutil
    from nexora_intelligence.tools.system import filesystem

    home_sub = Path.home() / ".nexora_move_test_tmp"
    sub_a = home_sub / "a"
    sub_b = home_sub / "b"
    dst = home_sub / "CSV"
    sub_a.mkdir(parents=True, exist_ok=True)
    sub_b.mkdir(parents=True, exist_ok=True)
    dst.mkdir(parents=True, exist_ok=True)
    try:
        f1 = sub_a / "data.csv"
        f2 = sub_b / "data.csv"
        f3 = dst / "already.csv"
        f1.write_text("x\n1\n", encoding="utf-8")
        f2.write_text("x\n2\n", encoding="utf-8")
        f3.write_text("x\n3\n", encoding="utf-8")

        res = filesystem.move_files({
            "items": [{"path": str(f1)}, {"path": str(f2)}, {"path": str(f3)}],
            "dst_dir": str(dst),
        })
        assert res["ok"] and res["verified"]
        assert res["data"]["count"] == 2
        assert res["data"]["skipped_already"] == 1
        assert (dst / "data.csv").is_file()
        assert (dst / "data_1.csv").is_file()
        assert (dst / "already.csv").is_file()
        assert not f1.exists() and not f2.exists()
        assert "déplacé(s)" in synthesize_report("move", {"status": "success", "tasks": [{"id": "t1", "objective": "Move", "status": "success", "result": res["data"]}]})
    finally:
        if home_sub.exists():
            shutil.rmtree(home_sub, ignore_errors=True)


def test_restore_trash_roundtrip() -> None:
    import shutil
    from nexora_intelligence.tools.system import filesystem

    home_sub = Path.home() / ".nexora_restore_test_tmp"
    home_sub.mkdir(exist_ok=True)
    f = home_sub / "restore_me_unique.txt"
    try:
        f.write_text("contenu sauve", encoding="utf-8")
        tr = filesystem.trash_files({"items": [{"path": str(f)}]})
        assert tr["ok"] and not f.exists()
        rs = filesystem.restore_trash({"pattern": "restore_me_unique"})
        assert rs["ok"] and rs["verified"] and f.is_file()
        assert f.read_text(encoding="utf-8") == "contenu sauve"
        assert "restauré(s)" in synthesize_report("restore", {"status": "success", "tasks": [{"id": "t1", "objective": "Restore", "status": "success", "result": rs["data"]}]})
    finally:
        if home_sub.exists():
            shutil.rmtree(home_sub, ignore_errors=True)
        for t in (Path.home() / ".local/share/Trash/files").glob("restore_me_unique*"):
            t.unlink(missing_ok=True)
        for t in (Path.home() / ".local/share/Trash/info").glob("restore_me_unique*"):
            t.unlink(missing_ok=True)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"[OK] {name}")
    print("=== TOUS LES TESTS PYTHON V1 PASSENT ===")
