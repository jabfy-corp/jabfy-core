from app.agent import outils


def test_sans_reglage_pas_de_limite(monkeypatch):
    monkeypatch.delenv("JABFY_REFLEXION", raising=False)
    assert outils.creer_modele("qwen4").extra_body is None


def test_faible_limite_la_reflexion_a_64_jetons(monkeypatch):
    monkeypatch.setenv("JABFY_REFLEXION", "faible")
    assert outils.creer_modele("qwen4").extra_body == {"thinking_budget_tokens": 64}


def test_zero_coupe_la_reflexion(monkeypatch):
    monkeypatch.setenv("JABFY_REFLEXION", "0")
    assert outils.creer_modele("qwen4").extra_body == {"reasoning_effort": "none"}
