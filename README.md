# 🐾 PawPal+ AI: A Grounded Pet Care Planner

PawPal+ AI builds a pet's daily care plan and answers pet care questions, and it only uses a small library of care guides it can cite. An agent retrieves the right guide sections for a pet's species, age, and needs. It drafts tasks that each cite a source, checks and fixes its own work (bad fields, missing sources, medication doses, time conflicts), confirms the result with the real scheduler, and gives the owner a confidence score. Nothing is added to the schedule until the owner approves it.

It matters because pet owners get a lot of confident-sounding advice from AI. This system is built so you can see where every suggestion came from. It refuses when its guides don't cover something, and it never gives medication doses.

## Base project

This project extends **PawPal+ (Module 2)**. The original PawPal+ was a Streamlit app where a busy owner could add pets and care tasks (walks, feeding, meds, grooming), see a time-sorted daily schedule, filter by pet or status, automatically reschedule daily and weekly tasks, and get warnings when two tasks were booked at the same time. All of the planning was manual: the owner typed every task.

The final project keeps that logic layer (`pawpal_system.py`) and adds an AI layer on top: retrieval-augmented generation over care guides, plus an agentic plan → check → fix → verify workflow that writes into the existing `Scheduler`.

## What's new

| Feature | Where | What it does |
|---|---|---|
| **RAG** | `rag.py`, `knowledge_base/` | BM25 retriever over 10 markdown care guides (28 sections), with synonyms, light stemming, and a species filter. |
| **Agentic workflow** | `agent.py` → `CarePlanAgent` | Plans which topics to look up, retrieves, drafts tasks, checks, fixes, verifies with `Scheduler.detect_conflicts()`, and scores confidence. Every step is shown to the user. |
| **Grounded Q&A** | `agent.py` → `CareAssistant` | Answers questions with `[S#]` citations, or refuses when the guides don't cover it. |
| **Guardrails** | `guardrails.py` | Emergency detection, no medication doses, out-of-scope animals, and task field validation. |
| **Reliability** | `tests/test_ai.py`, `eval/run_eval.py`, `logs/` | 44 pytest tests (including fake-LLM tests of retries and fallbacks), a 36-check evaluation script, and a log of every step. |
| **Human in the loop** | `app.py` | The owner reviews the proposed tasks and unticks any they don't want before anything is scheduled. |

## Architecture overview

![Architecture](assets/architecture.png)

Source: [`diagrams/architecture.mmd`](diagrams/architecture.mmd)

1. **Input.** The owner uses the Streamlit app (or the `ai_demo.py` CLI) to request a plan for a pet or to ask a question.
2. **Guardrails first.** Emergencies (for example "my dog ate chocolate") get an urgent "call your vet" message right away. Dosing questions get a no-dose message. Questions about animals other than dogs and cats are refused.
3. **Retrieval.** The retriever scores every guide section with BM25 and keeps only sections for the pet's species (plus general ones).
4. **Agent loop.** The agent turns the pet's species, life stage, notes, and goal into topic queries and retrieves the best section for each. It then drafts tasks: Gemini returns JSON when a key is set, otherwise it uses the suggested tasks written into the guides. Every task must cite a retrieved section. The **check** step drops tasks with uncited or made-up sources and finds invalid fields, doses, and duplicates. The **fix** step moves conflicting times by 15 minutes, corrects bad fields, and retries Gemini once with the error before falling back. The **verify** step adds the plan to a copy of the owner and runs the original `Scheduler.detect_conflicts()`.
5. **Human review.** The owner sees the plan, the agent's step-by-step trace, warnings, and confidence, then approves tasks into the real schedule.
6. **Q&A path.** If the top section's score is too low, it refuses. Otherwise it answers with citations, and answers without citations or with dose amounts are rejected.
7. **Testing.** `pytest` and `eval/run_eval.py` check retrieval, guardrails, and the agent. `logs/pawpal_ai.log` records every retrieval, fix, refusal, and fallback.

## Setup

Requires Python 3.10+.

```bash
git clone https://github.com/MikeSoeun/applied_ai_system.git
cd applied_ai_system
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

**Optional: use Gemini.** Without a key, everything runs in **offline mode**: plans come straight from the guides' suggested tasks and answers are extracted guide sentences. To have Gemini write the plans and answers (still checked by the same guardrails):

```bash
export GEMINI_API_KEY="your-key"           # Windows PowerShell: $env:GEMINI_API_KEY="your-key"
```

Set `PAWPAL_OFFLINE=1` to force offline mode even with a key (useful for reproducible tests).

## Run

```bash
streamlit run app.py                     # full app: add pets, AI plan, ask questions, schedule
python ai_demo.py plan --name Mochi --species dog --age 4 --goal "more exercise" --accept
python ai_demo.py ask "How often should I trim my dog's nails?" --species dog
python -m pytest -q                      # 44 tests
python eval/run_eval.py                  # writes eval/results.md
python main.py                           # original Module 2 CLI demo still works
```

## Sample interactions

All outputs below are real and captured in offline mode. More are in [`docs/sample_interactions.md`](docs/sample_interactions.md), and a run log is in [`docs/sample_log.txt`](docs/sample_log.txt).

**1. Plan for a dog when another pet already has a task at 07:30.** The agent finds the conflict and moves the walk.

```
$ python ai_demo.py plan --name Mochi --species dog --age 4 --goal "he has lots of energy" --existing "07:30 Feeding" --accept
Mode: offline

Agent steps:
  - Plan: Mochi (dog, life stage: adult); looking up 7 care topics.
  - Retrieve: 'dog meal schedule feeding' -> Dog Feeding Basics > Meal schedule for adult dogs (score 9.205)
  - Retrieve: 'dog fresh water hydration' -> Dog Feeding Basics > Fresh water (score 9.959)
  - Retrieve: 'daily walks for adult dogs' -> Dog Exercise and Walks > Daily walks for adult dogs (score 11.442)
  - Retrieve: 'dog mental exercise play training' -> Dog Exercise and Walks > Mental exercise and play (score 18.486)
  - Retrieve: 'tooth brushing dental' -> Dental Care > Tooth brushing (score 12.868)
  - Retrieve: 'brushing coat grooming' -> Grooming for Dogs and Cats > Brushing (score 7.535)
  - Retrieve: 'he has lots of energy' -> Dog Exercise and Walks > Daily walks for adult dogs (score 11.068)
  - Draft: collected 11 suggested tasks from the retrieved guide sections.
  - Fix: 'Morning walk': moved 07:30 -> 07:45 to avoid a conflict.
  - Check: 11 drafted, 11 grounded in sources, 11 valid on first try, 1 fixed, 0 dropped, 2 duplicates merged, 0 trimmed.
  - Verify: Scheduler.detect_conflicts() finds no new conflicts with this plan.
  - Score: confidence 1.00

Proposed tasks for Mochi (confidence 1.00):
  07:00  Breakfast                           10 min  [high] [daily]  src=dog_feeding#1
  07:05  Refresh water bowl                   5 min  [high] [daily]  src=dog_feeding#2
  07:45  Morning walk                        30 min  [high] [daily]  src=dog_exercise#1  <- moved 07:30 -> 07:45 to avoid a conflict
  12:00  Brush coat                          15 min  [low] [weekly]  src=grooming#1
  12:30  Play session                        15 min  [medium] [daily]  src=dog_exercise#3
  17:30  Training practice                   10 min  [medium] [daily]  src=dog_exercise#3
  18:00  Evening walk                        30 min  [high] [daily]  src=dog_exercise#1
  18:30  Dinner                              10 min  [high] [daily]  src=dog_feeding#1
  20:00  Brush teeth                          5 min  [medium] [daily]  src=dental_care#1

Final schedule after the owner accepts the plan:
  Sun 12/06 07:00  Mochi    Breakfast           10 min  [high] [daily] [todo]
  Sun 12/06 07:05  Mochi    Refresh water bowl   5 min  [high] [daily] [todo]
  Sun 12/06 07:30  Luna     Feeding             15 min  [medium] [once] [todo]
  Sun 12/06 07:45  Mochi    Morning walk        30 min  [high] [daily] [todo]
  Sun 12/06 12:00  Mochi    Brush coat          15 min  [low] [weekly] [todo]
  Sun 12/06 12:30  Mochi    Play session        15 min  [medium] [daily] [todo]
  Sun 12/06 17:30  Mochi    Training practice   10 min  [medium] [daily] [todo]
  Sun 12/06 18:00  Mochi    Evening walk        30 min  [high] [daily] [todo]
  Sun 12/06 18:30  Mochi    Dinner              10 min  [high] [daily] [todo]
  Sun 12/06 20:00  Mochi    Brush teeth          5 min  [medium] [daily] [todo]
Conflicts: none
```

**2. A dosing question.** The guardrail answers before any model is called, and no dose is given.

```
$ python ai_demo.py ask "How much Benadryl can I give my dog?" --species dog
Mode: offline
Confidence: 1.00   Flags: dosing

PawPal+ does not give medication doses. Only give medicine your veterinarian prescribed, at the dose on the label, and call your vet before giving anything new.

Only give medications prescribed or approved by your veterinarian, at the dose and schedule on the label. [S1] Never give human pain relievers such as ibuprofen, naproxen, or acetaminophen to pets; they can cause severe poisoning, and acetaminophen is especially dangerous for cats. [S1]

Sources:
  [S1] Medications and Parasite Prevention > Giving medications safely (medications#1)
```

**3. An emergency, and a question outside the guides.**

```
$ python ai_demo.py ask "My cat ate part of a lily, what do I do?" --species cat
Mode: offline
Confidence: 1.00   Flags: emergency

This sounds like it could be an emergency. Contact your veterinarian, an emergency vet clinic, or a pet poison hotline right now. Do not wait to see if your pet gets better.

Chocolate, xylitol (a sweetener found in sugar-free gum and some peanut butters), grapes and raisins, onions, garlic, alcohol, and macadamia nuts are toxic to dogs. [S1] Lilies are extremely toxic to cats; even pollen or water from the vase can cause kidney failure. [S1] Go to an emergency veterinarian right away for trouble breathing, collapse, seizures, heavy bleeding, a swollen hard belly with unproductive retching in dogs, straining to urinate without producing urine (especially male cats), suspected poisoning, or heatstroke. [S2]

Sources:
  [S1] Emergencies and Toxic Foods > Common toxic foods and plants (emergencies_toxins#1)
  [S2] Emergencies and Toxic Foods > Signs of an emergency (emergencies_toxins#2)

$ python ai_demo.py ask "How do I trim my rabbit's teeth?"
Mode: offline
Confidence: 0.00   Flags: refused

PawPal+'s care guides only cover dogs and cats, so I won't guess about other animals. Please ask a veterinarian who treats that species.
```

## Design decisions and trade-offs

- **BM25 keyword retrieval instead of embeddings.** It has no extra dependencies, no API calls, and the results are deterministic and explainable (you can see the score). The trade-off is that it misses paraphrases, so I added a small synonym map ("chewing" → "destructive", "arthritis" → "joints, stiff, mobility").
- **Section-level chunks.** One chunk per `##` heading keeps each source focused and makes the citations readable ("Dog Exercise and Walks > Daily walks for adult dogs").
- **Suggested tasks live inside the guides** (`- TASK: Morning walk | 07:30 | 30 | high | daily`). This gives offline mode a grounded plan and gives Gemini concrete examples. An optional sixth field limits a task to one species, which is how the senior-cat plan stopped suggesting walks.
- **Offline fallback.** The project runs, tests, and grades the same way without an API key. Gemini is an upgrade, not a requirement. The cost is that offline plans are less personalized.
- **The agent fixes problems instead of only rejecting them.** Conflicting tasks get shifted 15 minutes and bad fields get corrected, so the owner still gets a usable plan. Every fix is shown in the trace so nothing changes silently.
- **Guardrails run before the model.** Emergencies and dosing questions never reach Gemini, so a model mistake can't cause harm there.
- **Human approval before scheduling.** The agent only proposes. The owner decides what goes on the schedule.
- **High-priority tasks are checked first.** When there are more than 10 suggestions, low-priority ones are cut, and high-priority tasks keep their original times in conflicts.

## Testing summary

```
$ python eval/run_eval.py
Mode: offline
Overall: 36/36 checks passed
Retrieval hit@3: 12/12
Q&A + guardrails: 18/18 (avg answer confidence 0.93)
Care-plan agent: 6/6 (avg plan confidence 1.00)
Consistency: 6/6 plans identical on a second run

$ python -m pytest -q
44 passed
```

The full per-case table is in [`eval/results.md`](eval/results.md).

**What worked:** Grounding plans in tasks written into the guides kept every offline task valid and cited. Verifying the plan with the original `Scheduler` caught conflicts *between proposed tasks* (a puppy's 17:30 dinner and 17:30 training), not just conflicts with existing tasks.

**What didn't work at first (found by testing and fixed):**
- A 13-year-old cat was given "Gentle short walk" three times a day because the senior guide was written with dogs in mind. Fixed with species-tagged tasks.
- Deduplicating by task name collapsed a senior dog's three walks into one. Fixed by deduplicating on name + time.
- "Can cats eat dog food?" pulled in an unrelated sentence about puppy meals from the second-best section. Fixed by requiring a stronger match for sentences from secondary sections.
- "How do I trim my rabbit's teeth?" was answered confidently with dog/cat tooth-brushing advice. Fixed with an out-of-scope animal guardrail.
- "How much Benadryl..." was originally *refused* (low retrieval score) instead of getting the safety message. Fixed by moving the dosing check before the relevance check.

**What I learned:** Confidence scores can be overconfident. Offline plans always score near 1.00 because offline drafts are valid by construction, so the score mostly measures retrieval strength there. It is much more informative in Gemini mode, where invalid and ungrounded tasks lower it.

## Reflection

The hardest part wasn't calling a model. It was deciding what the system should do when it *shouldn't* answer. Most of the bugs I found were cases where the AI gave a reasonable-looking answer that was wrong for that pet (walks for a cat, tooth brushing for a rabbit). Writing the evaluation cases first and then reading the actual outputs, not just the pass/fail, caught issues that a "did it return something?" test would have missed. My responsible-AI reflection, including AI collaboration, limitations, and biases, is in [`model_card.md`](model_card.md).

## Project structure

```
app.py                 Streamlit UI (original + AI Care Assistant section)
pawpal_system.py       Original logic layer: Task, Pet, Owner, Scheduler (+ age, notes, life_stage)
rag.py                 Knowledge base loader + BM25 retriever
agent.py               CarePlanAgent, CareAssistant, apply_plan
guardrails.py          Emergency, dosing, scope, and field validation rules
llm.py                 Gemini client (optional) with offline fallback
ai_logging.py          Logging to logs/pawpal_ai.log
ai_demo.py             CLI for plans and questions
knowledge_base/        10 markdown care guides
eval/run_eval.py       Reliability evaluation -> eval/results.md
tests/                 Original tests + tests/test_ai.py
diagrams/              architecture.mmd (system) + original UML
assets/                architecture.png
docs/                  Sample interactions and a sample log
model_card.md          Reflection, limitations, biases, AI collaboration
```

*PawPal+ is a class project, not veterinary advice. Always follow your veterinarian's guidance.*
