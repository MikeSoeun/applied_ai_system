# Model Card: PawPal+ AI

## Overview

| | |
|---|---|
| **System** | PawPal+ AI, a retrieval-augmented, agentic pet care planner and Q&A assistant |
| **Base project** | PawPal+ (Module 2), a Streamlit pet care scheduler |
| **Models** | Google Gemini (`gemini-2.5-flash` by default, optional) for drafting plans and answers. With no API key, it runs in deterministic offline mode with no model, using guide-based plans and extractive answers. |
| **Retrieval** | BM25 keyword search over 10 hand-written markdown care guides (28 sections) in `knowledge_base/` |
| **Intended use** | Help a pet owner build a routine daily care schedule for a dog or cat and answer basic care questions, with sources |
| **Not intended for** | Diagnosis, emergencies, medication dosing, exotic animals, or replacing a veterinarian |

## How it decides

1. Guardrails check the input first: emergency wording, dosing questions, and non-dog/cat animals each get a fixed safe response.
2. The retriever finds guide sections for the pet's species and life stage, and refuses below a relevance threshold (BM25 score 4.0).
3. The agent drafts tasks that must cite a retrieved section, then checks fields, sources, doses, and duplicates. It fixes time conflicts, verifies with the original `Scheduler.detect_conflicts()`, and reports a confidence score: 40% retrieval strength, 30% first-try validity, and 30% grounding. The score is capped at 0.5 for non-dog/cat pets and halved if conflicts remain.
4. The owner approves tasks before anything is scheduled.

## Testing results

- `pytest`: **44/44 passed** (11 original + 33 new). The new tests use a fake LLM to check the model paths without network calls: bad JSON gets retried, API errors fall back to offline, uncited tasks are dropped, dose amounts are removed, and answers without citations are rejected.
- `eval/run_eval.py` (offline): **36/36 checks passed**. Retrieval hit@3 was 12/12, Q&A and guardrails 18/18, care-plan agent 6/6, and 6/6 plans were identical on a second run. Average answer confidence was 0.93 and average plan confidence 1.00.
- Several cases failed during development before they were fixed (see the README testing summary): walks suggested for a senior cat, a senior dog's three walks collapsed into one, rabbit questions answered with dog/cat advice, a dosing question refused instead of getting the safety message, and an unrelated sentence mixed into an answer.
- **Not yet measured:** the eval was run in offline mode. Gemini-mode quality has not been evaluated at scale, so its pass rate may be lower. Run `python eval/run_eval.py` with `GEMINI_API_KEY` set to measure it.

## Limitations

- **Small knowledge base.** 10 guides cover common routines only. Anything else is refused, which is safe but not always helpful (for example, "should I shave my husky?").
- **Keyword retrieval.** BM25 misses paraphrases that aren't in the synonym list, and it can be fooled by shared words ("car" matched "never leave a pet in a parked car").
- **Grounding is source-level, not claim-level.** The agent checks that a task cites a retrieved section, not that the section actually supports that specific task. A model could cite the feeding guide for an unrelated task and pass the check.
- **The confidence score is a heuristic.** It is not a calibrated probability. In offline mode it is close to 1.00 for most dog/cat plans because offline drafts are valid by design.
- **Pattern-based guardrails.** The emergency and dosing checks use regular expressions. Unusual wording ("my pup got into the brownies") may not trigger the emergency message.
- **Fixed times.** Suggested times are generic defaults and don't know the owner's work schedule.
- **Dogs and cats only.** Other species get a generic, capped-confidence plan or a refusal.

## Biases

- The guides reflect general US-style pet care advice and a typical indoor-cat and walked-dog lifestyle. Owners with working dogs, outdoor cats, or different cultural norms may get suggestions that don't fit.
- Breed differences are mostly ignored. For example, high-energy breeds and flat-faced breeds are mentioned only briefly.
- The guide content was written with AI help from general pet care knowledge and was not reviewed by a veterinarian. Any mistakes in the guides become mistakes the system confidently repeats with a citation.

## Misuse and how it is limited

- **Using it instead of a vet:** emergency wording triggers an urgent "contact your vet now" message, every screen says it is not veterinary advice, and refusals point back to a vet.
- **Asking for doses:** dosing questions are handled before the model is called, and any answer containing an amount like "25 mg" is rejected.
- **Prompt injection through notes or goals:** the model output is never trusted directly. Every task is re-validated, must cite a retrieved source, and must be approved by the owner.

## AI collaboration

I used an AI assistant (Claude) to help design the architecture, write the code, draft the care guides, and build the test and evaluation scripts. I reviewed the outputs, ran everything, and directed the changes.

- **A suggestion I accepted:** putting machine-readable suggested tasks (`- TASK: Morning walk | 07:30 | 30 | high | daily`) directly inside the care guides. This made offline mode grounded instead of hard-coded, gave Gemini concrete examples to follow, and made it possible to test the agent without an API key.
- **A suggestion I revised:** the AI's first version of the duplicate check removed any task whose name had already been suggested. When I looked at the plan for a 9-year-old dog, it had only one "Gentle short walk" even though the senior guide recommends three short walks. We changed the check to treat the same name *at the same time* as a duplicate. This showed me that a test passing doesn't mean the output is right. I had to read the actual plans.
- **Another flaw caught by reviewing output:** the first plan for a senior cat included daily walks. The senior guide had been written with dogs in mind, so we added a species tag to individual suggested tasks.

## What surprised me

Most of the work went into deciding when the AI should *not* answer, not into getting it to answer. The early mistakes were confident and well formatted, and they cited real sources. Only reading the outputs against what makes sense for that pet exposed them.
