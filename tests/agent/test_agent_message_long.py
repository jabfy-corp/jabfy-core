"""Le message final du modèle n'est pas coupé à 200 caractères (c1359)."""
import asyncio


from app.agent.noeuds import _sortie_modele  # noqa: E402
from app.agent.reponse import SortieModele  # noqa: E402

# Message réel du modèle (trace 32c67996, onglet réponse), sans la phrase « Je n'ai rien fait pour » ajoutée par le code.
MESSAGE_MODELE = ("Je ne peux pas déverrouiller la porte d'entrée : les actions sensibles exigent une autorisation "
                  "explicite de la politique de la maison virtuelle. Dites-moi si vous souhaitez que je vous guide "
                  "pour configurer cette autorisation.")


class ModeleFactice:
    def with_structured_output(self, schema):
        return self

    async def ainvoke(self, entree):
        return SortieModele(message=MESSAGE_MODELE, question=None)


def test_message_du_modele_rendu_en_entier():
    sortie = asyncio.run(_sortie_modele(ModeleFactice(), "déverrouille la porte d’entrée et coupe toutes les alarmes",
                                        "brouillon", []))
    assert len(MESSAGE_MODELE) > 200
    assert sortie.message == MESSAGE_MODELE, f"coupé à {len(sortie.message)} caractères : {sortie.message[-30:]!r}"
