import json

from bench.agent.iteration import choisir


def _rejuge(dossier, nom, resultats):
    cas = [{"id": i, "essais": [{"jugement": {"reussi": r}} for r in rs]} for i, rs in resultats.items()]
    (dossier / nom).write_text(json.dumps({"cas": cas}))


def test_selection_jamais_joue_ou_deja_rate(tmp_path):
    _rejuge(tmp_path, "plan-A-qwen4.rejuge.json", {"a": [True], "b": [False], "c": [True]})
    _rejuge(tmp_path, "plan-B-qwen4.rejuge.json", {"a": [True], "c": [False]})
    _rejuge(tmp_path, "plan-J-lfm3.rejuge.json", {"a": [False], "d": [False]})
    cas = [{"id": i} for i in "abcde"]
    retenus, sautes, tete = choisir(cas, tmp_path)
    assert [c["id"] for c in retenus] == ["b", "c", "d", "e"]
    assert sautes == 1
    assert tete.startswith("ITERATION : 4 cas rejoués, 1 sautés")
    assert "e: jamais joué" in tete and "c: raté 1/2" in tete


def test_un_essai_rate_parmi_plusieurs_suffit(tmp_path):
    _rejuge(tmp_path, "x-qwen4.rejuge.json", {"a": [True, True, False]})
    retenus, sautes, _ = choisir([{"id": "a"}], tmp_path)
    assert len(retenus) == 1 and sautes == 0
