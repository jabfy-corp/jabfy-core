"""Le banc construit l'agent comme la production : les fiches arrivent par la garde, donc le prompt a le résumé
d'une ligne et lire_fiche rend la fiche."""
import asyncio
import json

from bench.agent.env import Env, ModeleScripte, modele_reference

FICHE_LAMPE = {
    "@context": "https://www.w3.org/2022/wot/td/v1.1", "id": "lamp_1", "title": "Lampe 1 du salon",
    "@type": "on_off_light",
    "actions": {"turn_on": {"title": "Allumer", "rights": {"mode": "autonome"}},
                "turn_off": {"title": "Éteindre", "rights": {"mode": "jamais"}}}}


class ModeleEcoute(ModeleScripte):
    vus: list = []

    def _generate(self, messages, *args, **kwargs):
        self.vus.append("\n".join(str(m.content) for m in messages))
        return super()._generate(messages, *args, **kwargs)


def _dossier(tmp_path):
    (tmp_path / "lamp_1.json").write_text(json.dumps(FICHE_LAMPE), encoding="utf-8")
    return tmp_path


def _jouer(tmp_path):
    modele = modele_reference([{"lire_fiche": {"device_id": "lamp_1"}}, "Voilà."])
    ecoute = ModeleEcoute(responses=modele.responses, plan=modele.plan, vus=[])
    env = Env(ecoute, fiches_dir=_dossier(tmp_path))
    trace = asyncio.run(env.jouer("À quoi sert la lampe 1 ?"))
    return ecoute, trace


def test_le_prompt_du_banc_contient_le_resume_de_fiche(tmp_path):
    ecoute, _ = _jouer(tmp_path)
    assert any("jamais : Éteindre" in vu for vu in ecoute.vus)


def test_lire_fiche_rend_la_fiche_au_banc(tmp_path):
    _, trace = _jouer(tmp_path)
    assert "Lampe 1 du salon (lamp_1)" in json.dumps(trace, ensure_ascii=False, default=str)
