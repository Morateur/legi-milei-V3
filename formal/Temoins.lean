/-!
  Discipline du témoin pour les « contradictions » et « trous » prouvés en Lean
  Projet Legi-Milei — Lean 4 core, aucun import, aucun `sorry`.

  Un théorème de la forme « hypothèses ⊢ False » prouve seulement que les
  hypothèses, telles qu'elles ont été écrites, ne peuvent pas être vraies
  ensemble. Il ne prouve ni que la situation visée peut se produire, ni que le
  droit la laisse sans réponse. Les deux erreurs relevées à la relecture
  (L. 1234-12/13 et tableau TPE de L. 1235-3) venaient de là : le modèle
  ignorait la règle spéciale ou la dérogation.

  Une contradiction n'est donc affirmée que si trois conditions sont prouvées :
  1. un témoin : une situation concrète, avec des valeurs, où chaque condition
     de déclenchement est remplie (`decide` l'établit) ;
  2. sur ce témoin, les issues imposées sont incompatibles ;
  3. aucune règle de priorité déclarée ne départage les règles en cause
     (règle spéciale, dérogation expresse, « sans préjudice », exclusion de
     champ, sanction prévue par le texte lui-même).

  Le registre `data/temoins.json` donne, pour chaque théorème de `formal/`,
  le statut qui en résulte et les théorèmes de ce fichier qui le fondent ;
  `scripts/verifier_temoins.py` contrôle la cohérence entre les deux.
  Démarche inspirée de Semantica (github.com/richardsondx/semantica), où un
  verdict de réfutation ou d'incohérence porte son contre-exemple.
-/

namespace Temoins

/-! ## Outillage commun -/

/-- Les articles mis en cause dans ce fichier. -/
inductive Article where
  | L1221_25 | L1234_12 | L1234_13 | L1235_3 | L1235_13 | L1235_14 | L1235_15
  | L1242_10 | R1234_2
  deriving DecidableEq, Repr

/-- Une règle : son article, sa condition de déclenchement, l'issue qu'elle
impose sur une situation. -/
structure Regle (S O : Type) where
  article : Article
  declenche : S → Bool
  issue : S → O

/-- Une priorité déclarée : `prime` écarte `ecartee` quand les deux se
déclenchent. `motif` et `source` sont pour le lecteur. -/
structure Priorite where
  prime : Article
  ecartee : Article
  motif : String
  source : String

/-- Une priorité déclarée départage-t-elle les deux articles ? -/
def couvre (ps : List Priorite) (a b : Article) : Bool :=
  ps.any (fun p => (p.prime == a && p.ecartee == b) || (p.prime == b && p.ecartee == a))

/-- Conflit réel sur `s` : les deux règles se déclenchent, leurs issues
diffèrent et aucune priorité déclarée ne les départage. -/
def conflitReel {S O : Type} [BEq O] (ps : List Priorite) (a b : Regle S O) (s : S) : Bool :=
  a.declenche s && b.declenche s && (a.issue s != b.issue s) && !couvre ps a.article b.article

/-- Issue retenue sur `s` : parmi les règles déclenchées, on écarte celles
qu'une autre règle déclenchée prime ; s'il en reste et qu'elles s'accordent,
leur issue ; sinon `none` (aucune règle, ou conflit non résolu). -/
def issueRetenue {S O : Type} [BEq O] (ps : List Priorite) (rs : List (Regle S O)) (s : S) :
    Option O :=
  let actives := rs.filter (fun r => r.declenche s)
  let ecartee := fun (r : Regle S O) =>
    actives.any (fun q => ps.any (fun p => p.prime == q.article && p.ecartee == r.article))
  match actives.filter (fun r => !ecartee r) with
  | [] => none
  | r :: reste => if reste.all (fun q => q.issue s == r.issue s) then some (r.issue s) else none

/-! ## P4 — Force majeure : L. 1234-12 et L. 1234-13

L. 1234-12 : la cessation de l'entreprise pour force majeure libère l'employeur
du préavis et de l'indemnité de licenciement de L. 1234-9. L. 1234-13 : quand
la rupture du CDI résulte d'un sinistre relevant de la force majeure, le
salarié a droit à une indemnité compensatrice d'un montant égal au préavis et
à l'indemnité de licenciement, à la charge de l'employeur.

Issue modélisée : l'employeur doit-il une somme égale au préavis et à
l'indemnité de licenciement ? -/

structure SituationFM where
  cessationEntreprise : Bool
  forceMajeure : Bool
  sinistre : Bool
  deriving DecidableEq, Repr

def l1234_12 : Regle SituationFM Bool :=
  { article := .L1234_12
    declenche := fun s => s.cessationEntreprise && s.forceMajeure
    issue := fun _ => false }

def l1234_13 : Regle SituationFM Bool :=
  { article := .L1234_13
    declenche := fun s => s.sinistre && s.forceMajeure
    issue := fun _ => true }

/-- Le sinistre est un cas particulier de force majeure : la règle spéciale
prime. -/
def prioritesFM : List Priorite :=
  [{ prime := .L1234_13, ecartee := .L1234_12
     motif := "règle spéciale : le sinistre est un cas particulier de force majeure"
     source := "C. trav., art. L. 1234-13 (issu de la loi n° 2002-73 du 17 janvier 2002)" }]

/-- Incendie qui détruit l'entreprise. -/
def incendie : SituationFM := { cessationEntreprise := true, forceMajeure := true, sinistre := true }

/-- Cessation pour force majeure sans sinistre (fait du prince, par exemple). -/
def fmSansSinistre : SituationFM :=
  { cessationEntreprise := true, forceMajeure := true, sinistre := false }

/-- Le témoin existe : sur l'incendie, les deux règles se déclenchent et, sans
priorité, elles se contredisent. C'est tout ce que prouvait l'ancien théorème. -/
theorem fm_temoin_sans_priorite : conflitReel [] l1234_12 l1234_13 incendie = true := by decide

/-- Avec la priorité de la règle spéciale, le conflit disparaît. -/
theorem fm_resolu_par_priorite : conflitReel prioritesFM l1234_12 l1234_13 incendie = false := by
  decide

/-- Issue retenue sur l'incendie : l'indemnité compensatrice est due. -/
theorem fm_issue_sinistre : issueRetenue prioritesFM [l1234_12, l1234_13] incendie = some true := by
  decide

/-- Sans sinistre, L. 1234-12 s'applique seule : l'employeur est libéré. -/
theorem fm_issue_sans_sinistre :
    issueRetenue prioritesFM [l1234_12, l1234_13] fmSansSinistre = some false := by decide

/-- Sur toutes les situations, la priorité supprime le conflit. -/
theorem fm_jamais_de_conflit (s : SituationFM) : conflitReel prioritesFM l1234_12 l1234_13 s = false := by
  cases s with
  | mk c f n => cases c <;> cases f <;> cases n <;> decide

/-! ## P1 — Cumul plafonné des indemnités (L. 1235-3, dernier alinéa)

L. 1235-3 : si la réintégration est refusée, le juge octroie une indemnité
comprise entre un minimum et un maximum ; elle se cumule avec celles de
L. 1235-12, L. 1235-13 et L. 1235-15 « dans la limite des montants maximaux ».
L. 1235-13 (priorité de réembauche) et L. 1235-15 (absence de CSE) imposent
chacune au moins un mois. L. 1235-14 écarte L. 1235-13 pour un salarié de moins
de deux ans d'ancienneté ou une entreprise de moins de onze salariés (indemnité
selon le préjudice). Montants en demi-mois de salaire brut. -/

structure SituationCumul where
  anciennete : Nat            -- années complètes
  effectif : Nat              -- salariés habituellement employés
  reintegrationRefusee : Bool -- L. 1235-3 : indemnité du barème
  sansCSE : Bool              -- L. 1235-15 : licenciement économique sans CSE ni PV de carence
  reembaucheViolee : Bool     -- L. 1235-13 : priorité de réembauche méconnue
  deriving DecidableEq, Repr

/-- Plancher de L. 1235-3 (lignes 1 et 2 ans ; minima dérogatoires sous onze
salariés). -/
def plancher1235_3 (s : SituationCumul) : Nat :=
  if s.effectif < 11 then (if s.anciennete ≤ 2 then 1 else 2)
  else (if s.anciennete ≤ 1 then 2 else 6)

/-- Plafond de L. 1235-3 (lignes 1 et 2 ans). -/
def plafond1235_3 (s : SituationCumul) : Nat :=
  if s.anciennete ≤ 1 then 4 else 7

/-- L. 1235-14 : exclusion de L. 1235-13. -/
def exclu1235_14 (s : SituationCumul) : Bool := s.anciennete < 2 || s.effectif < 11

def declenche1235_13 (s : SituationCumul) : Bool := s.reembaucheViolee && !exclu1235_14 s

/-- Somme des planchers qui s'appliquent ensemble. -/
def planchers (s : SituationCumul) : Nat :=
  (if s.reintegrationRefusee then plancher1235_3 s else 0) +
  (if s.sansCSE then 2 else 0) +
  (if declenche1235_13 s then 2 else 0)

/-- Conflit : le barème s'applique et la somme des planchers dépasse le plafond
de cumul. -/
def conflitCumul (s : SituationCumul) : Bool :=
  s.reintegrationRefusee && decide (planchers s > plafond1235_3 s)

/-- Deux ans d'ancienneté, onze salariés, licenciement économique sans cause
réelle et sérieuse, réintégration refusée, CSE non mis en place. -/
def deuxAns : SituationCumul :=
  { anciennete := 2, effectif := 11, reintegrationRefusee := true, sansCSE := true,
    reembaucheViolee := false }

/-- Témoin réalisable : 3 mois + 1 mois > 3,5 mois. -/
theorem cumul_2ans_temoin : conflitCumul deuxAns = true := by decide

/-- Sur ce témoin, aucun couple de montants ne respecte les trois textes. -/
theorem cumul_2ans_incompatible (i j : Nat) (h1 : i ≥ plancher1235_3 deuxAns) (h2 : j ≥ 2)
    (h3 : i + j ≤ plafond1235_3 deuxAns) : False := by
  have hp : plancher1235_3 deuxAns = 6 := by decide
  have hq : plafond1235_3 deuxAns = 7 := by decide
  omega

/-- Aucune priorité n'est déclarée entre L. 1235-3 et L. 1235-15. -/
def prioritesCumul : List Priorite := []

theorem cumul_2ans_sans_priorite : couvre prioritesCumul .L1235_3 .L1235_15 = false := by decide

/-- Un an d'ancienneté, onze salariés, les trois manquements réunis : le
témoin de l'ancien théorème `l1235_3_cumul_unsat_1an`. -/
def unAn : SituationCumul :=
  { anciennete := 1, effectif := 11, reintegrationRefusee := true, sansCSE := true,
    reembaucheViolee := true }

/-- L. 1235-14 écarte le plancher de L. 1235-13 sous deux ans d'ancienneté :
le témoin de l'ancien théorème n'est pas réalisable. -/
theorem cumul_1an_l1235_13_exclu : declenche1235_13 unAn = false := by decide

/-- Sans L. 1235-13, 1 mois + 1 mois tient dans le plafond de 2 mois. -/
theorem cumul_1an_sans_conflit : conflitCumul unAn = false := by decide

/-- Quel que soit l'effectif et quels que soient les manquements, il n'y a pas
de conflit à un an d'ancienneté. -/
theorem cumul_1an_jamais (e : Nat) (r c v : Bool) :
    conflitCumul { anciennete := 1, effectif := e, reintegrationRefusee := r, sansCSE := c,
                   reembaucheViolee := v } = false := by
  by_cases h : e < 11 <;>
    cases r <;> cases c <;> cases v <;>
    simp [conflitCumul, planchers, plancher1235_3, plafond1235_3, declenche1235_13,
      exclu1235_14, h]

/-! ## P3 — Tableau dérogatoire TPE (L. 1235-3, minima sous onze salariés)

Le tableau dérogatoire s'arrête à 10 ans. La dérogation ne joue que dans son
champ : au-delà, les minima généraux s'appliquent (Cass. soc., 29 avril 2025,
n° 23-23.494 : à partir de la onzième année complète, le barème général
s'applique quel que soit l'effectif). Montants en demi-mois. -/

/-- Minima dérogatoires (copie du tableau de `DroitFrancaisPreuves.lean`). -/
def plancherTPE (anciennete : Nat) : Option Nat :=
  match anciennete with
  | 0 => none | 1 => some 1 | 2 => some 1 | 3 => some 2 | 4 => some 2
  | 5 => some 3 | 6 => some 3 | 7 => some 4 | 8 => some 4 | 9 => some 5 | 10 => some 5
  | _ => none

/-- Minima généraux : sans objet avant un an, 1 mois à un an, 3 mois ensuite. -/
def plancherGeneral (anciennete : Nat) : Option Nat :=
  if anciennete = 0 then none else if anciennete = 1 then some 2 else some 6

/-- Minimum applicable : la dérogation dans son champ, la règle générale
ailleurs. -/
def plancherApplicable (effectif anciennete : Nat) : Option Nat :=
  if effectif < 11 ∧ anciennete ≤ 10 then plancherTPE anciennete else plancherGeneral anciennete

/-- Le tableau seul s'arrête bien à 10 ans : c'est ce que prouvait l'ancien
théorème. -/
theorem tpe_tableau_seul : ∃ a : Nat, a ≥ 11 ∧ plancherTPE a = none := ⟨11, by omega, rfl⟩

theorem tpe_tableau_complet_jusqua_10 : ∀ a, a < 11 → 1 ≤ a → (plancherTPE a).isSome = true := by
  decide

/-- Avec la règle générale, aucun trou : un minimum existe dès un an
d'ancienneté, quel que soit l'effectif. -/
theorem tpe_pas_de_trou (e a : Nat) (h : 1 ≤ a) : (plancherApplicable e a).isSome = true := by
  unfold plancherApplicable
  split
  · rename_i hc
    exact tpe_tableau_complet_jusqua_10 a (by omega) h
  · unfold plancherGeneral
    split
    · omega
    · split <;> rfl

/-- L'espèce jugée le 29 avril 2025 : 16 ans d'ancienneté, moins de onze
salariés, minimum de 3 mois. -/
theorem tpe_espece_2025 : plancherApplicable 5 16 = some 6 := by decide

/-! ## P2 — Délai de prévenance en fin de période d'essai (L. 1221-25)

Après trois mois de présence, le délai de prévenance est d'un mois ; la
période d'essai, renouvellement inclus, ne peut être prolongée du fait de ce
délai ; s'il n'est pas respecté, son inexécution ouvre droit à une indemnité
compensatrice (dernier alinéa, issu de l'ordonnance n° 2014-699 du 26 juin
2014). Durées en jours (1 mois = 30). -/

/-- Partie du délai exécutée avant la fin de l'essai. -/
def prevenanceExecutee (presence finEssai : Nat) : Nat := min 30 (finEssai - presence)

/-- Partie compensée par l'indemnité. -/
def prevenanceCompensee (presence finEssai : Nat) : Nat := 30 - prevenanceExecutee presence finEssai

/-- Témoin réalisable : essai de 4 mois, rupture notifiée au 91e jour ; le
délai ne peut pas être exécuté en entier. -/
theorem prevenance_temoin : 91 > 90 ∧ 91 + 30 > 120 := by decide

/-- Le texte prévoit l'issue : le mois de prévenance est toujours soit
exécuté, soit compensé. -/
theorem prevenance_issue_prevue (p e : Nat) :
    prevenanceExecutee p e + prevenanceCompensee p e = 30 := by
  unfold prevenanceCompensee prevenanceExecutee
  omega

/-- Sur le témoin : 29 jours exécutés, 1 jour compensé. -/
theorem prevenance_temoin_compense : prevenanceCompensee 91 120 = 1 := by decide

/-! ## « Clause morte » : L. 1242-10 et L. 1221-25, 3°

L. 1242-10 plafonne l'essai du CDD à un mois ; L. 1221-25, 3° vise la
présence de plus d'un mois. Les deux conditions ne se rencontrent jamais :
aucun témoin de conflit. La branche 3° reste applicable au CDI. -/

theorem cdd_aucun_temoin : ∀ p : Nat, ¬ (p ≤ 30 ∧ p > 30) := by omega

/-- CDI avec un essai de deux mois, rupture au 45e jour : la branche 3° joue. -/
theorem l1221_25_3_applicable_cdi : ∃ p : Nat, p > 30 ∧ p ≤ 60 := ⟨45, by omega, by omega⟩

/-! ## P5 — Indemnité légale de licenciement (R. 1234-2)

« Un quart de mois de salaire par année d'ancienneté pour les années jusqu'à
dix ans ; un tiers de mois pour les années à partir de dix ans. » Le barème se
lit par tranches (c'est le calcul retenu par l'administration) : la k-ième
année, de k − 1 à k ans, relève du 1° si elle s'achève au plus à dix ans, du 2°
si elle commence à dix ans ou plus. Chaque année relève d'un seul taux :
aucun témoin de chevauchement. -/

def relevePremier (k : Nat) : Bool := decide (k ≤ 10)
def releveSecond (k : Nat) : Bool := decide (k - 1 ≥ 10)

theorem r1234_2_aucun_chevauchement (k : Nat) (h : 1 ≤ k) :
    (relevePremier k && releveSecond k) = false := by
  unfold relevePremier releveSecond
  by_cases h1 : k ≤ 10 <;> simp [h1] <;> omega

theorem r1234_2_couverture (k : Nat) :
    (relevePremier k || releveSecond k) = true := by
  unfold relevePremier releveSecond
  by_cases h1 : k ≤ 10 <;> simp [h1] <;> omega

/-- Montant en douzièmes de mois pour `a` années complètes. -/
def indemniteLegale (a : Nat) : Nat := 3 * min a 10 + 4 * (a - 10)

/-- Dix ans : 10 × 1/4 = 2,5 mois ; douze ans : 2,5 + 2 × 1/3 mois. -/
theorem r1234_2_exemples : indemniteLegale 10 = 30 ∧ indemniteLegale 12 = 38 := by decide

end Temoins
