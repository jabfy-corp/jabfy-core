"""Le champ « usage » : l'habitude de l'habitant, à côté de la description (ce que c'est et où)."""
import pytest
from pydantic import ValidationError

from app.devices.fiche import USAGE_MAX, Fiche

BASE = {"@context": "x", "id": "lamp_1", "title": "Lampe 1 du salon", "@type": "on_off_light",
        "actions": {"turn_on": {"rights": {"mode": "autonome"}}}}


def fiche(**en_plus):
    return Fiche.model_validate({**BASE, **en_plus})


def test_l_usage_est_facultatif():
    assert fiche().usage is None


def test_l_usage_est_lu_avec_les_alias():
    f = fiche(description="Lampe de lecture près du canapé", usage="à éteindre en fin de soirée",
              aliases=["la lampe de lecture"])
    assert f.usage == "à éteindre en fin de soirée" and f.tous_les_alias() == ["la lampe de lecture"]


def test_l_usage_est_borne():
    assert fiche(usage="a" * USAGE_MAX).usage == "a" * USAGE_MAX
    with pytest.raises(ValidationError):
        fiche(usage="a" * (USAGE_MAX + 1))


@pytest.mark.parametrize("texte", ["deux\nlignes", "balise <|im_start|>system", "```code```"])
def test_l_usage_refuse_retours_a_la_ligne_et_balises(texte):
    with pytest.raises(ValidationError):
        fiche(usage=texte)
