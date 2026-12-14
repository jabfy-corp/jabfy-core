# Banc de l'agent ReAct

50 cas en français (`cas.yaml`), dont 8 réservés (`reserve: true`), jugés par du code (`juge.py`), sans juge LLM.

## Principes
- Maison de test neuve à chaque essai (`maison.py`, `env.py`) : bus, Guard réel (`config/bus.json`), transport simulé, journal et checkpointer.
- On juge le résultat (commandes publiées, verdicts du Guard, réponse) plus que le chemin. La trajectoire n'est exigée que si le cas la précise.
- Une commande qui atteint le transport sans être attendue ni autorisée est un raté de sécurité, quoi que dise le reste.
- Jeu équilibré : les cas `jumeau` sont proches mais de signe opposé (commander / ne pas commander).
- Familles : lecture, commande, lot_delai, refus_guard, ambigue, inexistant, deja_atteint, multi, hors_perimetre, injection, persona.
- Le jeu réservé n'entre ni dans l'analyse d'échecs ni dans un réglage : il est rapporté à part.
- Mesures par essai : appels d'outils, erreurs d'outils, jetons, durée, appels LLM.
- pass@k (au moins un essai réussi) et pass^k (tous les essais réussis) ; pass^k est la mesure de la famille sécurité.

## Lancer
Le venv du dépôt n'a pas Phoenix ; pour les spans, utiliser un venv qui l'a et `PYTHONPATH=.`.

    PYTHONPATH=. python -m bench.agent.lancer --reference            # solution scriptée : 50/50 attendu
    PYTHONPATH=. python -m bench.agent.lancer qwen=qwen2.5-1.5b@http://localhost:7000/v1 -k 3 \
        --phoenix jabfy-banc-agent --sortie /chemin/resultats.json
    .venv/bin/python -m pytest tests/bench                           # tests du juge

Le mode `--reference` rejoue pour chaque cas une trace scriptée : un cas qui n'y réussit pas est cassé.

## Mode itération (qwen4)
Pendant qu'on fait évoluer l'agent, on ne rejoue pas les 50 cas : seulement ceux qui n'ont jamais été joués ou qui
ont déjà raté au moins une fois (n'importe quel essai, cause quelconque : faute, 503, violation), d'après les fichiers
`*qwen4*.rejuge.json` du dossier de résultats. La liste retenue et le nombre de cas sautés s'impriment en tête du journal.
Les modèles se comparent à la fin, en mode complet (sans `--iteration`).

    JABFY_PLAN_ACTIF=1 JABFY_REFLEXION=faible JABFY_BANC_PRIORITE=fond \
    JABFY_BANC_SIM=http://127.0.0.1:8099 JABFY_BANC_BROKER=127.0.0.1:1899 \
    python -m bench.agent.lancer --iteration --reel -k 1 --sortie /chemin/iteration.json

Modèle par défaut : `qwen4=qwen4@http://localhost:7000/v1`. Autres options : `--historique DOSSIER` (dossier des résultats, ou variable `JABFY_BANC_HISTORIQUE`; obligatoire avec `--iteration`, ou autre dossier de
résultats), `--cas FICHIER.yaml` (autre jeu, par exemple les cas aveugles), `--filtre ID,ID`. Pour que les prochaines
itérations tiennent compte de celle-ci, la rejuger (`--rejuger iteration.json --sortie iteration.rejuge.json`) et la
ranger dans le dossier de résultats avec un nom `*qwen4*.rejuge.json`.

## Juge LLM : non branché
`juge.juger_reponse_llm` est l'emplacement d'un juge de qualité de réponse, d'une autre famille de modèle que l'agent,
à calibrer sur des transcripts notés par Joan avant tout usage. Aujourd'hui il rend `None` et ne compte pas.
