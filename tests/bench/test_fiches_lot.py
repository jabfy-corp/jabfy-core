"""Le lot sûr de fiches du banc : 12 fiches au format usage, les 5 à décider restent dehors, les 7 cas les utilisent."""
import json
from pathlib import Path

import yaml

from app.devices.fiche import charger_fiches
from app.devices.resume import PHRASE_MAX, resume_fiche
from bench.agent import env as env_banc
from bench.agent.env import Env, ModeleScripte
from bench.agent.maison import maison

BANC = Path(env_banc.__file__).parent
FICHES = BANC / "fiches"
EXCLUES = {"front_door", "salon_thermostat", "sirene_salon", "store_salon", "thermostat_salon"}


def test_le_lot_a_douze_fiches_sans_les_cinq_a_decider():
    ids = {f.id for f in charger_fiches(FICHES)}
    assert len(ids) == 12 and not ids & EXCLUES


def test_chaque_fiche_a_une_phrase_courte_et_un_usage_sauf_une():
    sans_usage = []
    for f in charger_fiches(FICHES):
        phrase = resume_fiche(f)
        assert phrase and "\n" not in phrase
        assert len(phrase.split(" (jamais")[0]) <= PHRASE_MAX
        if not f.usage:
            sans_usage.append(f.id)
    assert sans_usage == ["salon_lamp"]


def test_les_descriptions_ne_gardent_plus_l_habitude():
    for chemin in FICHES.glob("*.json"):
        d = json.loads(chemin.read_text(encoding="utf-8"))
        assert d["description"].count(".") == 0, chemin.name


def test_le_banc_lit_ce_dossier_par_defaut():
    assert env_banc.DOSSIER_FICHES_BANC == FICHES
    env = Env(ModeleScripte(responses=[], plan=None))
    assert {f.id for f in charger_fiches(env.runtime.guard.fiches_dir)} >= {"lamp_1", "prise_cafe"}


def test_les_cas_fiches_visent_des_appareils_presents():
    cas = yaml.safe_load((BANC / "cas-fiches.yaml").read_text(encoding="utf-8"))["cas"]
    assert [c["id"] for c in cas] == [f"fiche-0{i}" for i in range(1, 8)]
    ids_fiches = {f.id for f in charger_fiches(FICHES)}
    for c in cas:
        appareils = {d.id for d in maison(c["maison"]).devices}
        cibles = [r["lire_fiche"]["device_id"] for r in c["reference"] if isinstance(r, dict) and "lire_fiche" in r]
        cibles += [x["device_id"] for r in c["reference"] if isinstance(r, dict) for x in r.get("commander", [])]
        assert cibles and set(cibles) <= appareils & ids_fiches, c["id"]


def test_pile_reelle_lit_le_dossier_de_fiches_du_banc():
    import inspect
    from bench.agent import reel
    assert "fiches_dir=DOSSIER_FICHES_BANC" in inspect.getsource(reel.EnvReel.creer)
