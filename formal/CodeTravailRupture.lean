/-!
  Preuves formelles de fond sur le Code du travail français (bloc Rupture du contrat)
  Projet Legi-Milei V4 — 100 % Lean 4 core (zéro dépendance Mathlib).
  Vérifiable instantanément en copiant ce fichier dans https://live.lean-lang.org/
-/

-- Preuve 1 : Contradiction arithmétique stricte (L. 1235-3 al. 5 vs L. 1235-15 / L. 1235-13)
-- Unité = demi-mois de salaire brut (1 mois = 2 ; 3,5 mois = 7)
theorem l1235_3_cumul_unsat_2ans (i_sans_cause i_cse : Nat)
    (h_min_macron : i_sans_cause ≥ 6)        -- L. 1235-3 (2 ans, ≥11 sal.) : ≥ 3 mois
    (h_min_cse : i_cse ≥ 2)                  -- L. 1235-15 (absence de CSE) : ≥ 1 mois
    (h_cap_cumul : i_sans_cause + i_cse ≤ 7) -- L. 1235-3 al. 5 (plafond)   : ≤ 3,5 mois
    : False := by omega

theorem l1235_3_cumul_unsat_1an (i_sans_cause i_cse i_reemb : Nat)
    (h_min_macron : i_sans_cause ≥ 2)                    -- L. 1235-3 (1 an)  : ≥ 1 mois
    (h_min_cse : i_cse ≥ 2)                              -- L. 1235-15        : ≥ 1 mois
    (h_min_reemb : i_reemb ≥ 2)                          -- L. 1235-13        : ≥ 1 mois
    (h_cap_cumul : i_sans_cause + i_cse + i_reemb ≤ 4)   -- L. 1235-3 al. 5   : ≤ 2 mois
    : False := by omega

-- Preuve 2 : Impossibilité d'exécution en nature du délai de prévenance d'1 mois sur un essai de 4 mois
-- Unité = jours (1 mois = 30 j, 3 mois = 90 j, 4 mois = 120 j)
theorem l1221_25_prevenance_4mois_unsat (p d : Nat)
    (h_apres_3m : p > 90)          -- L. 1221-25 4° : après 3 mois de présence
    (h_prev_1m : d ≥ 30)           -- L. 1221-25 4° : délai de prévenance ≥ 1 mois
    (h_non_prolong : p + d ≤ 120)  -- L. 1221-25 al. 2 : aucune prolongation au-delà de 4 mois
    : False := by omega

theorem l1242_10_clause_morte_cdd (p : Nat)
    (h_max_cdd : p ≤ 30)           -- L. 1242-10 : période d'essai CDD plafonnée à 1 mois
    (h_tranche3 : p > 30)          -- L. 1221-25 3° : "après un mois de présence"
    : False := by omega

-- Preuve 3 : Trou de couverture du tableau dérogatoire TPE (L. 1235-3 al. 3) au-delà de 10 ans
def plancherTPE (anciennete : Nat) : Option Nat := -- en demi-mois
  match anciennete with
  | 0 => none | 1 => some 1 | 2 => some 1 | 3 => some 2 | 4 => some 2
  | 5 => some 3 | 6 => some 3 | 7 => some 4 | 8 => some 4 | 9 => some 5 | 10 => some 5
  | _ => none  -- Le tableau légal s'arrête net à 10 ans sans clause "10 et au-delà"

theorem l1235_3_tpe_coverage_gap :
    ∃ a : Nat, a ≥ 11 ∧ plancherTPE a = none := ⟨11, by omega, rfl⟩

-- Preuve 4 : Contradiction normative directe entre L. 1234-12 et L. 1234-13 (sans clause de priorité)
theorem l1234_12_vs_13_force_majeure_conflict
    (cessation sinistre force_majeure doit_indemnite : Prop)
    (h_l1234_12 : cessation ∧ force_majeure → ¬ doit_indemnite) -- L. 1234-12 : libère l'employeur
    (h_l1234_13 : sinistre ∧ force_majeure → doit_indemnite)    -- L. 1234-13 : indemnité à la charge de l'employeur
    (h_cas : cessation ∧ sinistre ∧ force_majeure)              -- Ex. incendie/inondation détruisant l'entreprise
    : False :=
  h_l1234_12 ⟨h_cas.1, h_cas.2.2⟩ (h_l1234_13 ⟨h_cas.2.1, h_cas.2.2⟩)

-- Preuve 5 : Chevauchement exact de frontière à a = 10 ans dans R. 1234-2 (1/4 vs 1/3)
-- Taux en douzièmes de mois de salaire (1/4 = 3/12 ; 1/3 = 4/12)
theorem r1234_2_overlap_at_10_years (a taux : Nat)
    (h_exact_10 : a = 10)
    (h_1 : a ≤ 10 → taux = 3)   -- R. 1234-2 1° : "pour les années jusqu'à dix ans" (1/4)
    (h_2 : a ≥ 10 → taux = 4)   -- R. 1234-2 2° : "pour les années à partir de dix ans" (1/3)
    : False := by
  have t3 : taux = 3 := h_1 (by omega)
  have t4 : taux = 4 := h_2 (by omega)
  omega

-- Preuve 6 : Non-monotonicité du délai de carence CDD (L. 1244-3-1)
-- Unité = sixièmes de jour (D/2 = 3*D sixièmes ; D/3 = 2*D sixièmes)
def carenceSixiemes (d : Nat) : Nat :=
  if d < 14 then 3 * d else 2 * d

theorem l1244_3_1_carence_non_monotone :
    ∃ d1 d2 : Nat, d1 < d2 ∧ carenceSixiemes d1 > carenceSixiemes d2 :=
  ⟨13, 19, by omega, by decide⟩
