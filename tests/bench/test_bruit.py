import json

import pytest

from bench.agent.bruit import PassesIncomparables, bruit, comparer, gain_detectable, seuil_signe


V = {"modele_id": "m", "consigne": "p1", "juge": "j1", "cas": "c1", "ids_cas": "i1", "commit": "x"}


def _fichier(tmp_path, nom, reussis, total=10, versions=V):
    cas = [{"id": f"c{i}", "reserve": False, "essais": [{"jugement": {"reussi": i in reussis}}]} for i in range(total)]
    p = tmp_path / nom
    p.write_text(json.dumps({"cas": cas, **({"versions": versions} if versions else {})}))
    return str(p)


def test_seuil_signe_exact():
    assert seuil_signe(5) is None
    assert seuil_signe(6) == 6
    assert seuil_signe(10) == 8
    assert seuil_signe(4) is None


def test_gain_detectable_croit_avec_le_bruit():
    assert gain_detectable(0, 50) == 6
    assert gain_detectable(10, 50) > gain_detectable(0, 50)


def test_bruit_compte_les_cas_qui_changent(tmp_path):
    f = [_fichier(tmp_path, "a", {0, 1, 2}), _fichier(tmp_path, "b", {0, 1, 3}), _fichier(tmp_path, "c", {0, 1, 2})]
    r = bruit(f)
    assert r["cas_qui_changent"] == ["c2", "c3"]
    assert r["ecart_max"] == 0.0
    assert r["discordants_par_paire"] == [2, 0, 2]


def test_comparaison_appariee(tmp_path):
    r = comparer(_fichier(tmp_path, "a", {0, 1}), _fichier(tmp_path, "b", {1, 2, 3, 4, 5, 6, 7}))
    assert r["gagnes"] == ["c2", "c3", "c4", "c5", "c6", "c7"] and r["perdus"] == ["c0"]
    assert r["net"] == 5 and r["significatif"] is False


def test_comparaison_refuse_un_juge_different(tmp_path):
    a = _fichier(tmp_path, "a", {0})
    b = _fichier(tmp_path, "b", {1}, versions={**V, "juge": "j2"})
    with pytest.raises(PassesIncomparables, match="juge"):
        comparer(a, b)
    assert comparer(a, b, tolerer=True)["versions"]["differences"] == {"juge": ["j1", "j2"]}


def test_comparaison_refuse_des_cas_differents(tmp_path):
    a = _fichier(tmp_path, "a", {0})
    b = _fichier(tmp_path, "b", {1}, versions={**V, "cas": "c2"})
    with pytest.raises(PassesIncomparables, match="cas"):
        comparer(a, b)


def test_comparaison_signale_consigne_ou_modele_differents(tmp_path):
    a = _fichier(tmp_path, "a", {0})
    b = _fichier(tmp_path, "b", {1}, versions={**V, "consigne": "p2", "commit": "y"})
    assert set(comparer(a, b)["versions"]["differences"]) == {"consigne", "commit"}


def test_comparaison_refuse_une_passe_sans_versions(tmp_path):
    a = _fichier(tmp_path, "a", {0}, versions=None)
    b = _fichier(tmp_path, "b", {1})
    with pytest.raises(PassesIncomparables, match="absentes"):
        comparer(a, b)
