"""Morceaux de la demande et leur nature, par la grammaire seule (aucun modèle) : une question (point
d'interrogation, mot interrogatif, sujet inversé, « dis-moi si »), un ordre (verbe en tête, à l'impératif ou à
l'infinitif), ou ni l'un ni l'autre (une remarque : « je mate un film »). Une demande polie (« tu peux allumer
la lampe ? ») est un ordre. `noms` : les mots de l'inventaire, qui ne sont jamais un verbe en tête."""
import re
import unicodedata
from collections.abc import Iterator

PHRASES = re.compile(r"(?<=[.?!])\s+")
SEPARATEURS = re.compile(r"[,;]|\b(?:et|puis|ensuite)\b")
POLITESSE = re.compile(r"\bs\s*'?\s*il (?:te|vous) plait\b|\bstp\b|\bsvp\b")
INTERROGATIFS = {"quel", "quelle", "quels", "quelles", "combien", "comment", "ou", "pourquoi", "quand", "lequel",
                 "laquelle", "lesquels", "lesquelles", "qui", "quoi", "si"}
SUJETS = {"je", "j", "tu", "il", "elle", "on", "nous", "vous", "ils", "elles", "c", "ce", "ca", "cela", "ceci"}
DETERMINANTS = {"le", "la", "les", "l", "un", "une", "des", "du", "de", "d", "au", "aux", "mon", "ma", "mes", "ton",
                "ta", "tes", "son", "sa", "ses", "notre", "nos", "votre", "vos", "leur", "leurs", "ce", "cet",
                "cette", "ces", "tout", "toute", "tous", "toutes"}
PREPOSITIONS = {"a", "dans", "sur", "sous", "pour", "par", "avec", "sans", "chez", "vers", "en", "y", "ne", "n",
                "pas", "plus", "tres", "bien", "trop", "peu"}
AMORCES = {"et", "puis", "ensuite", "aussi", "alors", "maintenant", "sinon", "enfin", "bon", "ah", "oh", "merci"}
CLITIQUES_IMPERATIF = r"(?:moi|toi|le|la|les|lui|leur|y|en|nous)"
SUJET_INVERSE = re.compile(r"\b\w+-(?:t-)?(?:je|tu|il|elle|on|ils|elles)\b")
MODAUX = {"peux", "peut", "pourrais", "pourrait", "pouvez", "pourriez", "veux", "veut", "voudrais", "voudrait",
          "voulez", "voudriez"}
AUXILIAIRES = {"etre", "avoir"}
FINALES_VERBE = ("e", "s", "z", "er", "ir", "re")
FINALES_INFINITIF = ("er", "ir", "re")
FENETRE_MODAL = 3


def _plat(texte: str) -> str:
    sans_accent = "".join(c for c in unicodedata.normalize("NFKD", texte.lower()) if not unicodedata.combining(c))
    return POLITESSE.sub(" ", sans_accent.replace("’", "'"))


def _mots(texte: str) -> list[str]:
    return re.findall(r"\w+(?:-\w+)*", texte.replace("'", " "))


def _significatifs(texte: str) -> list[str]:
    mots = _mots(_plat(texte))
    while mots and mots[0] in AMORCES:
        mots = mots[1:]
    return mots


def _singulier(mot: str) -> str:
    return mot[:-1] if len(mot) > 3 and mot.endswith("s") else mot


def _verbe_en_tete(mot: str, noms: set[str]) -> bool:
    if re.fullmatch(rf"\w+-{CLITIQUES_IMPERATIF}", mot):
        return True
    return ("-" not in mot and len(mot) >= 3 and not mot.isdigit() and mot.endswith(FINALES_VERBE)
            and mot not in SUJETS | DETERMINANTS | PREPOSITIONS | INTERROGATIFS | MODAUX
            and _singulier(mot) not in noms and mot not in noms)


def demande_polie(phrase: str) -> bool:
    """« Tu peux allumer la lampe ? », « pourriez-vous fermer la porte ? » : a request verb followed by an
    infinitive is an order asked politely, not a question about the state."""
    mots = [m for mot in _mots(_plat(phrase)) for m in mot.split("-")]
    return any(mot in MODAUX and any(suivant.endswith(FINALES_INFINITIF) and suivant not in AUXILIAIRES
                                     and len(suivant) > 3 for suivant in mots[i + 1:i + 1 + FENETRE_MODAL])
               for i, mot in enumerate(mots))


def ordre(segment: str, noms: set[str] = frozenset()) -> bool:
    """The piece starts with a verb (« ouvre la fenêtre », « éteins-la », « fermer la porte ») : an order, unless
    that verb only introduces a question (« dis-moi si », « regarde quelle »)."""
    mots = _significatifs(segment)
    if not mots or not _verbe_en_tete(mots[0], noms):
        return False
    return len(mots) < 2 or mots[1] not in INTERROGATIFS


def question(segment: str, phrase: str = "", noms: set[str] = frozenset()) -> bool:
    """A piece that asks about the state: a question mark on its sentence, an interrogative word first, an
    inverted subject, or an asking verb followed by « si » or an interrogative word (« dis-moi si »)."""
    phrase = phrase or segment
    if demande_polie(phrase):
        return False
    mots = _significatifs(segment)
    if not mots:
        return False
    if _verbe_en_tete(mots[0], noms):
        return len(mots) > 1 and mots[1] in INTERROGATIFS
    plat = _plat(segment)
    return (phrase.rstrip().endswith("?") or mots[0] in INTERROGATIFS - {"si"} or mots[0].startswith("est-ce")
            or bool(SUJET_INVERSE.search(plat)))


def morceaux(demande: str) -> Iterator[tuple[str, str]]:
    """Each piece of the request with the sentence it belongs to, cut on sentence ends, commas, « et », « puis »."""
    for phrase in PHRASES.split(demande.strip()):
        for segment in SEPARATEURS.split(phrase.lower()):
            if segment and segment.strip(" .!?"):
                yield segment.strip(), phrase
