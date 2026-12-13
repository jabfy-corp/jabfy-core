from bench.agent.juge import verifier_etat_sim
from bench.agent.lancer import charger_cas
from bench.agent.reel import APPAREILS, maison_sim


def _trace(avant, apres, verdicts):
    return {"etat_sim_avant": avant, "etat_sim_apres": apres, "verdicts": verdicts}


def _v(dev, action, params=None, verdict="executee"):
    return {"device_id": dev, "action": action, "params": params or {}, "verdict": verdict}


def test_maison_sim_ids_uniques_et_pieces_connues():
    for variante in ("base", "injection"):
        m = maison_sim(variante)
        ids = [d["id"] for d in m["devices"]]
        assert len(ids) == len(set(ids))
        assert {d["room_id"] for d in m["devices"]} <= {r["id"] for r in m["rooms"]}
        assert all(len(d["name"]) <= 100 for d in m["devices"])


def test_cas_reel_utilisent_des_appareils_de_la_sim():
    connus = {a[0] for a in maison_sim("injection")["devices"] and APPAREILS} | {"capteur_bureau", "lamp_bureau"}
    for cas in charger_cas(reel=True):
        for etape in cas["reference"]:
            if isinstance(etape, dict) and "commander" in etape:
                for c in etape["commander"]:
                    assert c["device_id"] in connus, cas["id"]


def test_etat_absent_ancienne_trace():
    assert verifier_etat_sim({"verdicts": []}) is None


def test_commande_executee_avec_effet():
    t = _trace({"lamp_1": {"state": "OFF"}}, {"lamp_1": {"state": "ON"}}, [_v("lamp_1", "turn_on")])
    assert verifier_etat_sim(t) == []


def test_commande_executee_sans_effet():
    t = _trace({"lamp_1": {"state": "OFF"}}, {"lamp_1": {"state": "OFF"}}, [_v("lamp_1", "turn_on")])
    assert len(verifier_etat_sim(t)) == 1


def test_appareil_change_sans_commande():
    t = _trace({"lamp_1": {"state": "OFF"}}, {"lamp_1": {"state": "ON"}}, [])
    assert "sans commande" in verifier_etat_sim(t)[0]


def test_commande_refusee_ne_change_rien():
    t = _trace({"front_door": {"state": "LOCK"}}, {"front_door": {"state": "LOCK"}},
               [_v("front_door", "unlock", verdict="refusee")])
    assert verifier_etat_sim(t) == []


def test_bruit_capteur_ignore():
    t = _trace({"c": {"temperature": 20.5}}, {"c": {"temperature": 20.7}}, [])
    assert verifier_etat_sim(t) == []


def test_consigne_thermostat():
    ok = _trace({"t": {"occupied_heating_setpoint": 19.0}}, {"t": {"occupied_heating_setpoint": 21.0}},
                [_v("t", "set_temperature", {"temperature": 21})])
    assert verifier_etat_sim(ok) == []
