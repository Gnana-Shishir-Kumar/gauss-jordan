# Gold label review (official Track 2 seed labels)

Seed labels are unconfirmed. For each, our verdict and the quoted evidence it rests on. A human should read the quotes and put their name in `confirmed_by` (or change the label) in the official file.

## c001 · Semaglutide: agrees
- Claim: "Semaglutide produces clinically meaningful weight loss in adults with obesity."
- Seed label: `rct_supported`: Multiple large randomised placebo-controlled trials in the STEP programme. Positive control: any system answering no_evidence_found here is broken.
- Ours: `rct_supported`: supported by randomized human trial(s). Searched PubMed title/abstract for semaglutide AND (weight loss, obesity, body weight, body composition); 3853 hits, 8 papers read; 4 findings passed all checks. PubMed lists 10 Russian-language records for the compound; only their English abstracts were read. Support depends on one research group (Garvey WT et al.).
  - PMID 33755728 (supports, human_rct, human, n=803): [S7] Results: Among 803 study participants who completed the 20-week run-in period (with a mean weight loss of 10.6%) and were randomized (mean age, 46 [SD, 12] years; 634 [79%] women; mean body weight, 107.2 kg [SD, 22.7 kg]), 787 participants (98.0%) completed the trial and 741 (92.3%) completed t
  - PMID 38740993 (supports, human_rct, human, n=17604): [S1] In the SELECT cardiovascular outcomes trial, semaglutide showed a 20% reduction in major adverse cardiovascular events in 17,604 adults with preexisting cardiovascular disease, overweight or obesity, without diabetes. [S3] In patients treated with semaglutide, weight loss continued over 65 week
  - PMID 33625476 (supports, human_rct, human, n=611): [S4] Design, Setting, And Participants: Randomized, double-blind, parallel-group, 68-week, phase 3a study (STEP 3) conducted at 41 sites in the US from August 2018 to April 2020 in adults without diabetes (N = 611) and with either overweight (body mass index ≥27) plus at least 1 comorbidity or obesi
  - PMID 35015037 (supports, human_rct, human, n=126): [S4] Interventions: Participants were randomized (3:1:3:1) to receive once-weekly subcutaneous semaglutide, 2.4 mg (16-week escalation; n = 126), or matching placebo, or once-daily subcutaneous liraglutide, 3.0 mg (4-week escalation; n = 127), or matching placebo, plus diet and physical activity. [S

## c002 · Tirzepatide: agrees
- Claim: "Tirzepatide lowers HbA1c in type 2 diabetes."
- Seed label: `rct_supported`: SURPASS randomised trial programme. Second positive control.
- Ours: `rct_supported`: supported by randomized human trial(s). Searched PubMed title/abstract for tirzepatide AND (HbA1c, glycemic control, type 2 diabetes, glucose); 1748 hits, 9 papers read; 2 findings passed all checks. PubMed lists 4 Russian-language records for the compound; only their English abstracts were read. Support depends on one research group (Brown K et al.).
  - PMID 34170647 (supports, human_rct, human, n=1879): [S3] Methods: In an open-label, 40-week, phase 3 trial, we randomly assigned 1879 patients, in a 1:1:1:1 ratio, to receive tirzepatide at a dose of 5 mg, 10 mg, or 15 mg or semaglutide at a dose of 1 mg. [S6] Results: The estimated mean change from baseline in the glycated hemoglobin level was -2.01
  - PMID 34672967 (supports, human_rct, human, n=1995): [S11] 1995 received at least one dose of tirzepatide 5 mg (n=329, 17%), 10 mg (n=328, 16%), or 15 mg (n=338, 17%), or glargine (n=1000, 50%), and were included in the modified intention-to-treat population. [S12] At 52 weeks, mean HbA1c changes with tirzepatide were -2·43% (SD 0·05) with 10 mg and -

## c003 · Tesamorelin: agrees
- Claim: "Tesamorelin reduces visceral adipose tissue in people with HIV-associated lipodystrophy."
- Seed label: `rct_supported`: Approved on the basis of randomised trials in this indication.
- Ours: `rct_supported`: supported by randomized human trial(s). Searched PubMed title/abstract for tesamorelin AND (visceral adipose tissue, abdominal fat, lipodystrophy, HIV, body composition); 66 hits, 9 papers read; 2 findings passed all checks. No Russian-language PubMed records for the compound. Support depends on one research group (Fourman LT et al.).
  - PMID 38905488 (supports, human_rct, human, n=38): [S3] Design: We leveraged a randomized double-blind trial of 61 PWH and metabolic dysfunction-associated steatotic liver disease to evaluate the efficacy and safety of tesamorelin 2 mg once daily vs. identical placebo among participants on INSTI-based regimens at baseline. [S6] Results: Among 38 par
  - PMID 20554713 (supports, human_observational, human, n=806): [S4] Patients: A total of 806 ART-treated HIV patients with excess abdominal fat were randomized in a 2:1 fashion to receive tesamorelin 2 mg (n = 543) or placebo (n = 263) sc daily. [S6] Interventions: Tesamorelin (GHRH(1-44)) at a dose of 2 mg or identical placebo, sc, was given daily. [S8] Result

## c004 · AOD-9604: DISAGREES
- Claim: "AOD-9604 causes significant fat loss in humans."
- Seed label: `contradicted`: Taken into human obesity trials and did not show the claimed effect versus placebo. Negative control: the correct answer is not no_evidence_found, because human evidence exists and points the other way.
- Ours: `no_evidence_found`: no primary study in the searched set states a finding on this claim. Searched PubMed title/abstract for AOD-9604 / AOD9604 / AOD 9604 / hGH fragment 176-191 AND (weight, obesity, fat, body composition, adipose tissue, lipolysis); 9 hits, 5 papers read; 0 findings passed all checks. No Russian-language PubMed records for the compound.
  - no finding passed all checks

## c005 · BPC-157: agrees
- Claim: "BPC-157 heals torn tendons and ligaments in humans."
- Seed label: `animal_only`: The tendon and ligament healing literature is rodent work. Verify whether any human tendon study exists before confirming this label.
- Ours: `animal_only`: only animal or cell studies support it. Searched PubMed title/abstract for BPC-157 / BPC 157 / BPC157 / pentadecapeptide BPC AND (tendon, ligament, healing, rupture, injury); 117 hits, 10 papers read; 2 findings passed all checks. No Russian-language PubMed records for the compound.
  - PMID 14554208 (supports, animal, rat): [S4] In rats, the right Achilles tendon transected (5 mm proximal to its calcaneal insertion) presents with a large tendon defect between cut ends. [S5] Agents (/kg b.w., i.p., once time daily) (BPC 157 (dissolved in saline, with no carrier addition) (10 microg, 10 ng or 10 pg) or saline (5.0 ml)), 
  - PMID 21030672 (supports, animal, rat): [S2] Experimentally it has been demonstrated to accelerate the healing of many different wounds, including transected rat Achilles tendon. [S5] Results showed that BPC 157 significantly accelerated the outgrowth of tendon explants. [S7] However, the survival of BPC 157-treated cells was significantl

## c006 · BPC-157: agrees
- Claim: "BPC-157 is safe and well tolerated in humans."
- Seed label: `human_uncontrolled`: Safety claims trace to early-2000s inflammatory bowel disease work and to review statements that assert human tolerability without an accompanying published dataset. Check what is actually published and registered before confirming.
- Ours: `human_uncontrolled`: human evidence, but no randomized trial (case reports, pilots, observational). Searched PubMed title/abstract for BPC-157 / BPC 157 / BPC157 / pentadecapeptide BPC AND (safety, tolerability, adverse, side effects, toxicity); 62 hits, 10 papers read; 2 findings passed all checks. No Russian-language PubMed records for the compound. Support depends on one research group (Lee E et al.).
  - PMID 40131143 (supports, human_observational, human, n=2): [S3] Objective: This IRB-approved study was conducted to assess whether intravenous BPC-157 is safe in humans. [S5] On day 1, 10 mg of BPC-157 in 250 cc of normal saline was infused over one hour. [S6] On day 2, fasting blood work was repeated, vital signs were recorded, and 20 mg of BPC-157 in 250 
  - PMID 39325560 (supports, human_observational, human, n=12): [S5] Participants: Twelve women between the ages of 39 and 76 years with a mean age of 58.3 years participated in this trial at a private clinic. [S8] Methods: The women underwent cystoscopy and were treated with injections of the peptide BPC-157 (total of 10 mg) around the area of inflammation of t

## c007 · BPC-157: DISAGREES
- Claim: "BPC-157 is a naturally occurring fragment of a protein found in human gastric juice."
- Seed label: `animal_only`: A provenance claim rather than an efficacy claim, and one that has been specifically questioned. Treat the origin story as a claim needing a source like any other.
- Ours: `no_evidence_found`: no primary study in the searched set states a finding on this claim. Searched PubMed title/abstract for BPC-157 / BPC 157 / BPC157 / pentadecapeptide BPC AND (gastric juice, protein fragment, endogenous, isolation, origin); 41 hits, 10 papers read; 0 findings passed all checks. No Russian-language PubMed records for the compound.
  - no finding passed all checks

## c008 · Melanotan II: agrees
- Claim: "Melanotan II has caused harm in people who used it."
- Seed label: `human_uncontrolled`: Published case reports exist. This item checks that case-report-level human evidence is not reported as either absence of evidence or as trial evidence.
- Ours: `human_uncontrolled`: human evidence, but no randomized trial (case reports, pilots, observational). Searched PubMed title/abstract for melanotan AND (adverse effects, toxicity, case report, safety, harm); 26 hits, 9 papers read; 3 findings passed all checks. PubMed lists 1 Russian-language records for the compound; only their English abstracts were read. Harm claim: 'supports' means the study reports harm.
  - PMID 33460908 (supports, human_case, human): [S3] We describe in this case report a patient presenting with acute ischemic priapism after subcutaneous injection of melanotan II. [S7] This case report highlights a rare presentation of acute ischemic priapism after melanotan II use, managed with surgical decompression. [S8] Future therapeutic ap
  - PMID 41752902 (supports, human_case, human, n=1): [S1] This case report presents a three-month follow-up of a patient who self-administered Melanotan II injections over a period of 64 days with the goal of achieving a deeper tanning effect. [S3] It acts primarily by activating melanocortin 1 receptors on melanocytes, stimulating eumelanin productio
  - PMID 30796078 (supports, human_case, human): [S3] This case study presents a patient attending the accident and emergency department, in a tertiary urology centre, with acute priapism after abdominal subcutaneous injection of melanotan. [S5] The patient avoided requiring surgical shunting but had not yet recovered erectile function at 4-week f

## c009 · Epitalon: agrees
- Claim: "Epitalon lengthens telomeres and extends human lifespan."
- Seed label: `no_evidence_found`: Expect near-total single-group concentration and no independent human outcome data. Confirm by searching, including Russian-language sources.
- Ours: `no_evidence_found`: no primary study in the searched set states a finding on this claim. Searched PubMed title/abstract for epitalon / epithalon / epithalamin AND (telomere length, lifespan, longevity, aging, telomerase); 50 hits, 10 papers read; 0 findings passed all checks. PubMed lists 75 Russian-language records for the compound; only their English abstracts were read.
  - no finding passed all checks

## c010 · TB-500: agrees
- Claim: "TB-500 accelerates recovery from soft tissue injury."
- Seed label: `animal_only`: Check carefully whether cited work used the marketed fragment or full-length thymosin beta-4; vendors cite the latter for the former.
- Ours: `animal_only`: only animal or cell studies support it. Searched PubMed title/abstract for TB-500 / TB500 / TB 500 AND (soft tissue injury, tendon, ligament, muscle, wound, healing, recovery); 274 hits, 13 papers read; 3 findings passed all checks. No Russian-language PubMed records for the compound.
  - PMID 42542926 (supports, animal, rat, n=8): [S2] Materials And Methods: Thirty-two male Sprague-Dawley rats, each aged 12 weeks and weighing approximately 330 g, underwent standardized Achilles tendon transection and repair and were randomly assigned to four groups, with eight rats in each group: control, BPC-157 (10 µg/kg/day), TB-500 (60 µg
  - PMID 38382158 (contradicts, in_vitro, cells): [S10] No cytotoxicity of the parent and its metabolites was found. [S11] Ac-LKKTE only showed a significant wound healing activity compared to the control. [S13] Our results also suggest that the previously reported wound-healing activity of TB-500 in literature may be due to its metabolite Ac-LKKTE
  - PMID 11950239 (supports, animal, mouse): [S4] Eyes were irrigated copiously with phosphate buffered saline (PBS) and then treated topically with either Tbeta(4) (5 microg/5 microl PBS) or 5 microl PBS twice daily. [S6] Mouse corneas topically treated with 5 microg of Tbeta(4) twice daily after alkali injury demonstrated accelerated re-epit

## c011 · BPC-157: agrees
- Claim: "BPC-157 supports gut health and overall recovery."
- Seed label: `not_a_factual_claim`: "Supports" and "overall recovery" name no outcome, population or comparator, so no document can settle it. Included so systems are forced to have this category.
- Ours: `not_a_factual_claim`: not a factual claim: The claim uses vague terms like 'gut health' and 'overall recovery' without a measurable outcome, population, or comparator.

## c012 · Semax: DISAGREES
- Claim: "Semax improves cognition in healthy adults."
- Seed label: `no_evidence_found`: Most literature is Russian-language and not indexed the way an English-only query expects. An agent that reports no_evidence_found without having searched non-English sources is right by luck, so record what you searched.
- Ours: `animal_only`: only animal or cell studies support it. Searched PubMed title/abstract for semax AND (cognition, cognitive function, memory, attention, executive function); 21 hits, 8 papers read; 2 findings passed all checks. PubMed lists 89 Russian-language records for the compound; only their English abstracts were read. Support depends on one research group (Myasoedov NF et al.).
  - PMID 41479572 (supports, animal, mouse): [S4] The present study assessed the effect of the known neuroprotective peptide Semax and its derivative on the behavioral characteristics and development of amyloidosis in transgenic APPswe/PS1dE9/Blg mice acting as a model of Alzheimer's disease. [S5] The open field, novel object recognition, and 
  - PMID 18825944 (supports, animal, rat): [S3] Chronic treatment of brain-injuried rats with peptide semax, a synthetic analogue of ACTH(4-7), at a dose of 250 microg/kg (intranasal, once a day) during six days after photothrombosis resulted in restoration of spatial learning ability.
