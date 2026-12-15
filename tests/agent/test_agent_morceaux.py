import pytest

from app.agent.morceaux import morceaux, ordre, question

NOMS = {"lampe", "porte", "salon", "cuisine", "temperature"}

QUESTIONS = ["la lampe 1 est allumée ?", "est-ce que la porte est fermée", "quelle est la température du salon",
             "la porte est-elle verrouillée", "dis-moi si la lampe est allumée", "combien fait-il dans la cuisine",
             "Lampe 1 allumée ?", "Est-ce que la lampe peut être allumée ?", "regarde si la porte est fermée"]
PAS_QUESTIONS = ["allume la lampe 1", "tu peux allumer la lampe ?", "peux-tu éteindre la lampe du salon ?",
                 "Pourriez-vous fermer la porte ?", "allume la lampe si la porte est fermée", "éteins-la",
                 "est-ce que tu peux allumer la lampe ?", "je mate un film", "regarde la temp de la cuisine"]
ORDRES = ["ouvre la fenêtre", "fais du café", "éteins-la", "s'il te plaît ouvre la fenêtre", "fermer le portail",
          "Allumez la lampe", "et aussi baisse le store", "mets-moi de la musique"]
PAS_ORDRES = ["je mate un film", "le livreur arrive", "il fait froid", "la lampe est allumée ?",
              "dis-moi si la porte est fermée", "lampe du salon", "merci", "c'est la fête"]


@pytest.mark.parametrize("texte", QUESTIONS)
def test_morceau_qui_pose_une_question(texte):
    assert question(texte, texte, NOMS)


@pytest.mark.parametrize("texte", PAS_QUESTIONS)
def test_morceau_qui_n_est_pas_une_question(texte):
    assert not question(texte, texte, NOMS)


@pytest.mark.parametrize("texte", ORDRES)
def test_morceau_qui_donne_un_ordre(texte):
    assert ordre(texte, NOMS)


@pytest.mark.parametrize("texte", PAS_ORDRES)
def test_morceau_qui_ne_donne_pas_d_ordre(texte):
    assert not ordre(texte, NOMS)


def test_le_point_d_interrogation_vaut_pour_sa_phrase_et_pas_pour_l_ordre_d_a_cote():
    nature = [(m, question(m, p, NOMS)) for m, p in morceaux("La porte est fermée ? Et allume la lampe 1.")]
    assert nature == [("la porte est fermée ?", True), ("allume la lampe 1.", False)]
    nature = [(m, question(m, p, NOMS)) for m, p in morceaux("Allume la lampe 1 et la porte est fermée ?")]
    assert nature == [("allume la lampe 1", False), ("la porte est fermée ?", True)]
