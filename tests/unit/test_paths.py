import os

from pilote.agents import paths
from pilote.agents.repair import shorten


def test_tilde_home_et_alias_de_dossier(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "Téléchargements").mkdir()
    monkeypatch.setattr(paths, "_cache", {"DOWNLOAD": str(tmp_path / "Téléchargements")})
    assert paths.normalize("ls ~/Téléchargements") == f"ls {tmp_path}/Téléchargements"
    assert paths.normalize("ls $HOME/Downloads") == f"ls {tmp_path}/Téléchargements"
    assert paths.normalize("ls ~/downloads") == f"ls {tmp_path}/Téléchargements"
    assert paths.normalize("ls ~/Inconnu") == f"ls {tmp_path}/Inconnu"


def test_glob_developpe_localement_mais_pas_pour_find(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "a.mp4").write_text("x")
    (tmp_path / "b.mp4").write_text("x")
    out = paths.normalize(f"ls {tmp_path}/*.mp4")
    assert out == f"ls {tmp_path}/a.mp4 {tmp_path}/b.mp4"
    assert paths.normalize(f"ls {tmp_path}/*.avi") == f"ls '{tmp_path}/*.avi'"           # aucun résultat : inchangé
    cmd = f'find {tmp_path} -type f ( -iname "*.mp4" -o -iname "*.avi" ) -size +1M'
    assert paths.normalize(cmd).count("*.mp4") == 1 and "a.mp4" not in paths.normalize(cmd)


def test_commande_illisible_ou_vide_inchangee():
    assert paths.normalize("echo 'abc") == "echo 'abc"
    assert paths.normalize("") == ""


def test_shorten():
    t = "\n".join("x" * 300 for _ in range(50))
    out = shorten(t)
    assert out.count("\n") == 30 and out.endswith("(+20 lignes)") and len(out.splitlines()[0]) == 160


def test_les_enchainements_sont_conserves(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert paths.normalize("ps aux --sort=-%cpu | head -n 5") == "ps aux --sort=-%cpu | head -n 5"
    assert paths.normalize("ls ~/x 2>/dev/null | wc -l") == f"ls {tmp_path}/x 2>/dev/null | wc -l"
    assert paths.normalize("echo a > ~/f.txt") == f"echo a > {tmp_path}/f.txt"
    assert paths.normalize("ls a&&ls b") == "ls a&&ls b"            # forme non réécrivable : inchangée
    assert paths.normalize('grep "a|b" f') == 'grep "a|b" f'
