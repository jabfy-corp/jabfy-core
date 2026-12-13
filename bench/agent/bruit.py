"""Bruit du banc : passes identiques, IC bootstrap par cas, gain détectable, comparaison appariée.

  bruit.py passe1.json passe2.json passe3.json          # bruit entre passes d'un même modèle
  bruit.py --compare avant.json apres.json              # comparaison appariée par cas
"""
import argparse
import json
import random
from itertools import combinations
from math import comb


def reussites(chemin):
    d = json.loads(open(chemin, encoding="utf-8").read())
    return {r["id"]: [bool(e["jugement"]["reussi"]) for e in r["essais"]] for r in d["cas"] if not r["reserve"]}


def score(v):
    return sum(sum(x) / len(x) for x in v.values()) / len(v)


def bootstrap(par_cas, n=10000, graine=0):
    rng = random.Random(graine)
    moy = [sum(x) / len(x) for x in par_cas]
    m = len(moy)
    tirages = sorted(sum(moy[rng.randrange(m)] for _ in range(m)) / m for _ in range(n))
    return tirages[int(0.025 * n)], tirages[int(0.975 * n)]


def seuil_signe(discordants, alpha=0.05):
    """Plus petit écart net (b - c) significatif au test des signes exact bilatéral, pour b + c = discordants."""
    for b in range(discordants // 2 + 1, discordants + 1):
        queue = sum(comb(discordants, i) for i in range(b, discordants + 1)) / 2 ** discordants
        if 2 * queue <= alpha:
            return b - (discordants - b)
    return None


def gain_detectable(discordants_bruit, cas):
    for g in range(1, cas + 1):
        d = discordants_bruit + g
        s = seuil_signe(d)
        if s is not None and s <= g:
            return g
    return None


def un_essai_par_cas(v):
    return {c: x[0] for c, x in v.items()}


def bruit(chemins):
    passes = [un_essai_par_cas(reussites(c)) for c in chemins]
    ids = sorted(passes[0])
    scores = [sum(p[c] for c in ids) / len(ids) for p in passes]
    changent = [c for c in ids if len({p[c] for p in passes}) > 1]
    paires = [sum(p[c] != q[c] for c in ids) for p, q in combinations(passes, 2)]
    discordants = sum(paires) / len(paires)
    moyens = [[p[c] for p in passes] for c in ids]
    bas, haut = bootstrap(moyens)
    return {"cas": len(ids), "passes": len(passes), "scores": [round(s, 3) for s in scores],
            "ecart_max": round(max(scores) - min(scores), 3), "cas_qui_changent": changent,
            "nb_cas_qui_changent": len(changent), "discordants_par_paire": paires,
            "ic95_score_moyen": [round(bas, 3), round(haut, 3)],
            "gain_detectable_cas": gain_detectable(round(discordants), len(ids))}


def comparer(avant, apres):
    a, b = un_essai_par_cas(reussites(avant)), un_essai_par_cas(reussites(apres))
    ids = sorted(a)
    mieux = [c for c in ids if b[c] and not a[c]]
    moins = [c for c in ids if a[c] and not b[c]]
    net = len(mieux) - len(moins)
    sig = seuil_signe(len(mieux) + len(moins))
    return {"cas": len(ids), "gagnes": mieux, "perdus": moins, "net": net,
            "significatif": sig is not None and net >= sig}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("fichiers", nargs="+")
    p.add_argument("--compare", action="store_true")
    a = p.parse_args()
    print(json.dumps(comparer(*a.fichiers) if a.compare else bruit(a.fichiers), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
