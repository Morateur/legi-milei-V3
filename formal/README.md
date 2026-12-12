# Preuves formelles et discipline du témoin

- `DroitFrancaisPreuves.lean` (généré par `scripts/prove_french_law.py`) et `CodeTravailRupture.lean` (généré par `scripts/prove_code_travail.py`) contiennent les 21 théorèmes publiés dans `docs/proofs.html`.
- `Temoins.lean` est écrit à la main. Il applique la discipline du témoin aux huit théorèmes qui concluent `False` et au trou du tableau TPE.

## Discipline du témoin

Un théorème « hypothèses ⊢ False » prouve seulement que les hypothèses, telles qu'elles ont été écrites, ne peuvent pas être vraies ensemble. Une contradiction n'est affirmée que si trois conditions sont prouvées dans `Temoins.lean` :

1. un témoin : une situation concrète où chaque règle se déclenche ;
2. des issues incompatibles sur ce témoin ;
3. aucune règle de priorité déclarée qui départage les règles en cause : règle spéciale, dérogation, exclusion de champ, sanction prévue par le texte.

Le registre `data/temoins.json` donne le statut de chaque théorème et les théorèmes de `Temoins.lean` qui le fondent :

| Théorème | Statut | Raison |
|---|---|---|
| `l1235_3_cumul_unsat_2ans` | conflit avec témoin | 3 mois + 1 mois > 3,5 mois ; aucune priorité connue, à relire |
| `l1235_3_cumul_unsat_1an` | témoin irréalisable | L. 1235-14 écarte L. 1235-13 sous deux ans d'ancienneté |
| `l1221_25_prevenance_4mois_unsat` | issue prévue par le texte | indemnité compensatrice (L. 1221-25, dernier alinéa) |
| `l1242_10_clause_morte_cdd` | aucun témoin | les deux conditions ne se rencontrent jamais |
| `l1235_3_tpe_coverage_gap` | comblé par la règle générale | Cass. soc., 29 avril 2025, n° 23-23.494 |
| `l1234_12_vs_13_force_majeure_conflict` | résolu par une règle de priorité | L. 1234-13, règle spéciale (sinistre) |
| `r1234_2_overlap_at_10_years` | aucun témoin | barème lu par tranches : un seul taux par année |
| `conso_l221_20_vs_21_unsat`, `route_probatoire_stage_vs_invalidation` | témoin à établir | |

Les douze autres théorèmes (trous, falaises) ont un témoin chiffré, mais les règles générales, les dérogations et les priorités n'y sont pas encore vérifiées : statut « à relire ».

## Contrôle

```bash
python3 scripts/verifier_temoins.py          # cohérence formal/ ↔ registre ↔ Temoins.lean
python3 scripts/verifier_temoins.py --lean   # idem, avec compilation de Temoins.lean
python3 -m unittest tests.test_temoins
```

`Temoins.lean` se compile avec Lean 4 core (testé avec la version 4.36.0), sans import ni `sorry`. On peut aussi le coller dans https://live.lean-lang.org/.

La démarche s'inspire de [Semantica](https://github.com/richardsondx/semantica), où une réfutation porte son contre-exemple.
