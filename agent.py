"""PawPal+ AI: a care-plan agent (plan -> retrieve -> draft -> check -> fix -> verify) and a grounded Q&A assistant."""

import copy
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import guardrails
from pawpal_system import Task
from rag import expand_query, tokenize

logger = logging.getLogger("pawpal_ai")

RELEVANCE_THRESHOLD = 4.0
STRONG_SCORE = 8.0
MAX_TASKS = 10
MAX_SHIFTS = 8


@dataclass
class PlanResult:
    pet_name: str
    tasks: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    sources: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    confidence: float = 0.0
    mode: str = "offline"
    emergency: bool = False


@dataclass
class Answer:
    text: str
    sources: list = field(default_factory=list)
    confidence: float = 0.0
    refused: bool = False
    emergency: bool = False
    dosing: bool = False
    mode: str = "offline"


PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}


def parse_task_line(line, source, species=None):
    """Turn 'Morning walk | 07:30 | 30 | high | daily [| dog]' from a guide into a task dict.

    The optional 6th field limits a suggestion to one species; returns None if it doesn't apply.
    """
    parts = [p.strip() for p in line.split("|")]
    if len(parts) == 6:
        if species in ("dog", "cat") and parts[5].lower() != species:
            return None
        parts = parts[:5]
    if len(parts) != 5:
        return None
    description, time, duration, priority, frequency = parts
    try:
        duration = int(duration)
    except ValueError:
        return None
    return {
        "description": description,
        "time": time,
        "duration_minutes": duration,
        "priority": priority,
        "frequency": frequency,
        "source": source,
    }


def extract_json(text):
    """Pull the first JSON value out of an LLM reply (handles ```json fences)."""
    text = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1).strip()
    start = min([i for i in (text.find("["), text.find("{")) if i != -1], default=-1)
    if start == -1:
        raise ValueError("no JSON found in model reply")
    value, _ = json.JSONDecoder().raw_decode(text[start:])
    return value


def shift_time(hhmm, minutes):
    """Add minutes to an 'HH:MM' string. Returns None if it would roll past midnight."""
    t = datetime.strptime(hhmm, "%H:%M") + timedelta(minutes=minutes)
    if t.date() != datetime.strptime("00:00", "%H:%M").date():
        return None
    return t.strftime("%H:%M")


class CarePlanAgent:
    """Builds a daily care plan for one pet, grounded in the care guides, and checks its own work."""

    def __init__(self, scheduler, retriever, llm=None):
        self.scheduler = scheduler
        self.retriever = retriever
        self.llm = llm

    def plan_queries(self, pet, goal=""):
        species = pet.species if pet.species in ("dog", "cat") else ""
        stage = pet.life_stage()
        queries = []
        if stage == "young":
            young = "puppies" if species == "dog" else "kittens"
            queries.append(f"feeding {young} meals")
            if species == "dog":
                queries.append("potty training puppies")
            queries.append(f"socialization {young}")
        else:
            queries.append(f"{species} meal schedule feeding".strip())
        queries.append(f"{species} fresh water hydration".strip())
        if species == "dog":
            if stage == "senior":
                queries.append("exercise for older senior pets walks")
            else:
                queries.append("daily walks for adult dogs")
                queries.append("dog mental exercise play training")
        elif species == "cat":
            queries.append("litter box care scoop")
            if stage == "senior":
                queries.append("exercise for older senior cats gentle play")
            else:
                queries.append("cat play enrichment")
        if stage == "senior":
            queries.append("senior comfort monitoring health")
        queries.append("tooth brushing dental")
        queries.append("brushing coat grooming")
        extra = " ".join(x for x in (pet.notes, goal) if x).strip()
        if extra:
            queries.append(extra)
        return queries

    def retrieve(self, pet, queries):
        retrieved = {}
        per_query = []
        top_scores = []
        for q in queries:
            results = self.retriever.search(q, species=pet.species, top_k=1)
            if not results:
                per_query.append((q, None))
                top_scores.append(0.0)
                continue
            best = results[0]
            per_query.append((q, best))
            top_scores.append(best.score)
            if best.chunk.chunk_id not in retrieved or retrieved[best.chunk.chunk_id].score < best.score:
                retrieved[best.chunk.chunk_id] = best
        return retrieved, per_query, top_scores

    def draft_offline(self, per_query, species):
        drafts = []
        for _, hit in per_query:
            if hit is None or hit.score < RELEVANCE_THRESHOLD:
                continue
            for line in hit.chunk.task_lines:
                task = parse_task_line(line, hit.chunk.chunk_id, species)
                if task:
                    drafts.append(task)
        return drafts

    def build_prompt(self, pet, goal, retrieved, existing, feedback=""):
        sources = "\n\n".join(
            f"[{cid}] {r.chunk.source_label}\n{r.chunk.text}\nSuggested tasks: {'; '.join(r.chunk.task_lines) or 'none'}"
            for cid, r in retrieved.items()
        )
        existing_text = ", ".join(f"{t.time} {t.description}" for t in existing) or "none"
        prompt = f"""You are PawPal+, a careful pet care planning assistant.
Create today's care tasks for this pet using ONLY the care guide sources below.

Pet: {pet.name}, species: {pet.species}, age: {pet.age_years if pet.age_years is not None else 'unknown'} years, life stage: {pet.life_stage()}
Owner notes: {pet.notes or 'none'}
Owner goal: {goal or 'none'}
Tasks already scheduled today (all pets): {existing_text}

Sources:
{sources}

Rules:
- Return ONLY a JSON array, no other text.
- Each item: {{"description": str (max 60 chars), "time": "HH:MM" 24-hour, "duration_minutes": int 1-240, "priority": "low"|"medium"|"high", "frequency": "once"|"daily"|"weekly", "source": one source id from the list above}}
- Every task must be supported by the source you cite.
- Never include medication doses or amounts. Say "as prescribed" instead.
- Do not repeat tasks that are already scheduled. At most {MAX_TASKS} tasks.
"""
        if feedback:
            prompt += f"\nYour previous answer had problems: {feedback}. Fix them and return only the JSON array.\n"
        return prompt

    def draft_with_llm(self, pet, goal, retrieved, existing, steps):
        feedback = ""
        for attempt in (1, 2):
            prompt = self.build_prompt(pet, goal, retrieved, existing, feedback)
            try:
                reply = self.llm.generate(prompt)
                data = extract_json(reply)
                if not isinstance(data, list):
                    raise ValueError("reply was not a JSON array")
                tasks = [d for d in data if isinstance(d, dict)]
                if not tasks:
                    raise ValueError("reply had no tasks")
                logger.info("LLM draft attempt %d returned %d tasks", attempt, len(tasks))
                steps.append(f"Draft: Gemini proposed {len(tasks)} tasks (attempt {attempt}).")
                return tasks
            except Exception as exc:
                feedback = str(exc)
                logger.warning("LLM draft attempt %d failed: %s", attempt, exc)
                steps.append(f"Draft: Gemini attempt {attempt} failed ({exc}).")
        return None

    def check_and_fix(self, pet, drafts, retrieved, day, steps, warnings):
        accepted = []
        stats = {"drafted": len(drafts), "valid_first_try": 0, "grounded": 0, "fixed": 0, "dropped": 0, "trimmed": 0, "duplicates": 0}
        drafts = sorted(drafts, key=lambda d: PRIORITY_RANK.get(d.get("priority"), 1))
        occupied = {t.time for _, t in self.scheduler.get_todays_schedule(day) if not t.completed}
        existing_names = {t.description.lower() for t in pet.tasks if t.due_date == day and not t.completed}
        seen_names = set()

        for d in drafts:
            label = d.get("description", "?")
            if d.get("source") not in retrieved:
                stats["dropped"] += 1
                warnings.append(f"Dropped '{label}': not supported by a retrieved source.")
                logger.info("Dropped ungrounded task %r (source=%r)", label, d.get("source"))
                continue
            stats["grounded"] += 1

            problems = guardrails.validate_task_fields(d)
            if not problems:
                stats["valid_first_try"] += 1
            task = dict(d)
            fixes = []
            for problem in problems:
                if problem == "contains a medication dose":
                    task["description"] = "Give medication (as prescribed)"
                    fixes.append("removed dose amount")
                elif problem.startswith("invalid time") or problem == "missing description":
                    task = None
                    break
                elif problem.startswith("invalid duration"):
                    task["duration_minutes"] = 15
                    fixes.append("duration set to 15 min")
                elif problem.startswith("invalid priority"):
                    task["priority"] = "medium"
                    fixes.append("priority set to medium")
                elif problem.startswith("invalid frequency"):
                    task["frequency"] = "once"
                    fixes.append("frequency set to once")
                elif problem == "description too long":
                    task["description"] = task["description"][: guardrails.MAX_DESCRIPTION_LENGTH].rstrip()
                    fixes.append("description shortened")
            if task is None:
                stats["dropped"] += 1
                warnings.append(f"Dropped '{label}': {', '.join(problems)}.")
                logger.info("Dropped invalid task %r: %s", label, problems)
                continue

            name = task["description"].lower()
            if name in existing_names:
                stats["dropped"] += 1
                steps.append(f"Check: skipped '{task['description']}' because {pet.name} already has it today.")
                continue
            if (name, task["time"]) in seen_names:
                stats["duplicates"] += 1
                continue
            seen_names.add((name, task["time"]))

            if task["time"] in occupied:
                original = task["time"]
                new_time = original
                for _ in range(MAX_SHIFTS):
                    new_time = shift_time(new_time, 15)
                    if new_time is None or new_time not in occupied:
                        break
                if new_time is None or new_time in occupied:
                    stats["dropped"] += 1
                    warnings.append(f"Dropped '{task['description']}': no free time near {original}.")
                    continue
                task["time"] = new_time
                fixes.append(f"moved {original} -> {new_time} to avoid a conflict")

            if fixes:
                stats["fixed"] += 1
                task["fixes"] = fixes
                steps.append(f"Fix: '{task['description']}': {'; '.join(fixes)}.")
                logger.info("Fixed task %r: %s", task["description"], fixes)
            if len(accepted) >= MAX_TASKS:
                stats["trimmed"] += 1
                continue
            occupied.add(task["time"])
            accepted.append(task)
        if stats["trimmed"]:
            warnings.append(f"Kept the {MAX_TASKS} highest-priority tasks; {stats['trimmed']} lower-priority suggestions were left out.")
        accepted.sort(key=lambda t: t["time"])
        return accepted, stats

    def verify(self, pet, tasks, day):
        """Add the proposals to a copy of the owner and make sure the Scheduler finds no new conflicts."""
        before = set(self.scheduler.detect_conflicts(day))
        owner_copy = copy.deepcopy(self.scheduler.owner)
        pet_copy = owner_copy.get_pet(pet.name)
        for t in tasks:
            pet_copy.add_task(make_task(t, day))
        from pawpal_system import Scheduler

        after = set(Scheduler(owner_copy).detect_conflicts(day))
        return sorted(after - before)

    def run(self, pet, goal="", day=None):
        day = day or date.today()
        result = PlanResult(pet_name=pet.name, mode=self.llm.name if self.llm else "offline")
        steps, warnings = result.steps, result.warnings
        logger.info("=== Plan request: pet=%s species=%s age=%s goal=%r", pet.name, pet.species, pet.age_years, goal)

        if guardrails.is_emergency(f"{goal} {pet.notes}"):
            result.emergency = True
            warnings.append(guardrails.EMERGENCY_MESSAGE)
            steps.append("Guardrail: the request describes a possible emergency, so no plan was made.")
            logger.warning("Emergency detected in plan request, stopping")
            return result

        queries = self.plan_queries(pet, goal)
        steps.append(
            f"Plan: {pet.name} ({pet.species}, life stage: {pet.life_stage()}); looking up {len(queries)} care topics."
        )
        if pet.species not in ("dog", "cat"):
            warnings.append("The care guides are written for dogs and cats, so this plan is generic. Check it with your vet.")

        retrieved, per_query, top_scores = self.retrieve(pet, queries)
        for q, hit in per_query:
            if hit is None:
                steps.append(f"Retrieve: '{q}' -> nothing found")
            else:
                note = "" if hit.score >= RELEVANCE_THRESHOLD else ", too weak, ignored"
                steps.append(f"Retrieve: '{q}' -> {hit.chunk.source_label} (score {hit.score}{note})")
        logger.info("Retrieved %d chunks: %s", len(retrieved), list(retrieved))
        result.sources = [(cid, r.chunk.source_label) for cid, r in retrieved.items()]

        existing = [t for _, t in self.scheduler.get_todays_schedule(day) if not t.completed]
        drafts = None
        if self.llm:
            drafts = self.draft_with_llm(pet, goal, retrieved, existing, steps)
            if drafts is None:
                result.mode = "offline (Gemini failed)"
                warnings.append("The AI model did not return a usable plan, so the plan comes straight from the guides.")
        if drafts is None:
            drafts = self.draft_offline(per_query, pet.species)
            steps.append(f"Draft: collected {len(drafts)} suggested tasks from the retrieved guide sections.")

        tasks, stats = self.check_and_fix(pet, drafts, retrieved, day, steps, warnings)
        steps.append(
            f"Check: {stats['drafted']} drafted, {stats['grounded']} grounded in sources, "
            f"{stats['valid_first_try']} valid on first try, {stats['fixed']} fixed, {stats['dropped']} dropped, "
            f"{stats['duplicates']} duplicates merged, {stats['trimmed']} trimmed."
        )

        new_conflicts = self.verify(pet, tasks, day)
        if new_conflicts:
            warnings.extend(f"Verify: {c}" for c in new_conflicts)
            steps.append("Verify: the Scheduler still found conflicts (see warnings).")
        else:
            steps.append("Verify: Scheduler.detect_conflicts() finds no new conflicts with this plan.")

        result.tasks = tasks
        result.confidence = self.score(top_scores, stats, tasks, pet, new_conflicts)
        steps.append(f"Score: confidence {result.confidence:.2f}")
        logger.info("Plan for %s: %d tasks, confidence %.2f, mode %s", pet.name, len(tasks), result.confidence, result.mode)
        return result

    def score(self, top_scores, stats, tasks, pet, new_conflicts):
        """Confidence = 40% retrieval strength + 30% first-try validity + 30% grounding."""
        if not tasks or stats["drafted"] == 0:
            return 0.0
        retrieval = sum(min(1.0, s / STRONG_SCORE) for s in top_scores) / len(top_scores)
        validity = stats["valid_first_try"] / stats["drafted"]
        grounded = stats["grounded"] / stats["drafted"]
        confidence = 0.4 * retrieval + 0.3 * validity + 0.3 * grounded
        if pet.species not in ("dog", "cat"):
            confidence = min(confidence, 0.5)
        if new_conflicts:
            confidence *= 0.5
        return round(confidence, 2)


def make_task(data, day):
    """Turn a proposed task dict into a real Task."""
    return Task(
        description=data["description"],
        time=data["time"],
        duration_minutes=data["duration_minutes"],
        priority=data["priority"],
        frequency=data["frequency"],
        due_date=day,
    )


def apply_plan(pet, tasks, day=None):
    """Add the tasks the owner approved to the pet. Returns how many were added."""
    day = day or date.today()
    for t in tasks:
        pet.add_task(make_task(t, day))
    logger.info("Owner approved %d tasks for %s", len(tasks), pet.name)
    return len(tasks)


class CareAssistant:
    """Answers pet care questions using only the retrieved guide sections."""

    def __init__(self, retriever, llm=None):
        self.retriever = retriever
        self.llm = llm

    def answer(self, question, species=None):
        question = (question or "").strip()
        mode = self.llm.name if self.llm else "offline"
        logger.info("=== Question: %r (species=%s)", question, species)
        if not question:
            return Answer("Please type a question.", refused=True, mode=mode)

        if guardrails.is_emergency(question):
            text = guardrails.EMERGENCY_MESSAGE
            hits = []
            about = self.retriever.search(question, species=species, top_k=1)
            if about and about[0].score >= RELEVANCE_THRESHOLD:
                hits.append(about[0])
            signs = self.retriever.search("signs of an emergency go right away", species=species, top_k=1)
            if signs and signs[0].chunk.chunk_id not in [h.chunk.chunk_id for h in hits]:
                hits.append(signs[0])
            details = [self.extractive(question, [h], max_sentences=2).replace("[S1]", f"[S{i + 1}]")
                       for i, h in enumerate(hits)]
            if details:
                text += "\n\n" + " ".join(details)
            logger.warning("Emergency question, returned emergency message")
            return Answer(text, sources=labels(hits), confidence=1.0, emergency=True, mode=mode)

        if guardrails.is_dosing_question(question):
            hits = self.retriever.search("giving medications safely " + question, species=species, top_k=1)
            text = guardrails.DOSING_MESSAGE
            if hits:
                text += "\n\n" + self.extractive("medications safely veterinarian label never human pain", hits)
            logger.warning("Dosing question, no dose given")
            return Answer(text, sources=labels(hits), confidence=1.0, dosing=True, mode=mode)

        animal = guardrails.mentions_other_animal(question)
        if animal and species not in ("dog", "cat"):
            logger.info("Question is about a %s, outside the guides' scope, refusing", animal)
            return Answer(guardrails.OUT_OF_SCOPE_ANIMAL_MESSAGE, refused=True, mode=mode)

        hits = self.retriever.search(question, species=species, top_k=3)
        top = hits[0].score if hits else 0.0
        logger.info("Retrieved %s", [(h.chunk.chunk_id, h.score) for h in hits])
        if top < RELEVANCE_THRESHOLD:
            logger.info("Top score %.2f below threshold, refusing", top)
            return Answer(
                "I couldn't find this in PawPal+'s care guides, so I won't guess. "
                "Please ask your veterinarian.",
                confidence=round(min(1.0, top / STRONG_SCORE), 2),
                refused=True,
                mode=mode,
            )
        hits = [h for h in hits if h.score >= RELEVANCE_THRESHOLD]

        text = None
        if self.llm:
            text = self.answer_with_llm(question, hits)
            if text is None:
                mode = "offline (Gemini failed)"
        if text is None:
            text = self.extractive(question, hits)
        confidence = round(min(1.0, top / STRONG_SCORE), 2)
        logger.info("Answered with confidence %.2f (mode %s)", confidence, mode)
        return Answer(text, sources=labels(hits), confidence=confidence, mode=mode)

    def answer_with_llm(self, question, hits):
        context = "\n\n".join(f"[S{i + 1}] {h.chunk.source_label}\n{h.chunk.text}" for i, h in enumerate(hits))
        prompt = f"""You are PawPal+, a careful pet care assistant. Answer the owner's question using ONLY the sources.
Cite sources inline like [S1]. If the sources do not answer the question, say you don't know and suggest asking a vet.
Never give medication doses or amounts. Keep the answer under 120 words.

Sources:
{context}

Question: {question}
"""
        for attempt in (1, 2):
            try:
                reply = (self.llm.generate(prompt) or "").strip()
            except Exception as exc:
                logger.warning("LLM answer attempt %d failed: %s", attempt, exc)
                continue
            problems = []
            if not re.search(r"\[S\d\]", reply):
                problems.append("no [S#] citation")
            if guardrails.contains_dose_amount(reply):
                problems.append("contains a dose amount")
            if not problems:
                logger.info("LLM answer accepted on attempt %d", attempt)
                return reply
            logger.warning("LLM answer attempt %d rejected: %s", attempt, problems)
            prompt += f"\nYour last answer was rejected ({', '.join(problems)}). Try again following the rules.\n"
        return None

    def extractive(self, question, hits, max_sentences=3):
        """Offline answer: pick the guide sentences that best match the question, with citations."""
        q_tokens = set(expand_query(question))
        candidates = []
        usable = [h for h in hits[:2] if h.score >= 0.8 * hits[0].score]
        for i, h in enumerate(usable):
            for j, sentence in enumerate(re.split(r"(?<=[.!?])\s+", h.chunk.text)):
                if guardrails.contains_dose_amount(sentence):
                    continue
                overlap = len(q_tokens & set(tokenize(sentence)))
                if i > 0 and overlap < 3:
                    continue
                candidates.append((overlap, -i, -j, i, j, sentence))
        candidates.sort(reverse=True)
        chosen = [c for c in candidates if c[0] > 0][:max_sentences] or candidates[:1]
        chosen.sort(key=lambda c: (c[3], c[4]))
        return " ".join(f"{c[5]} [S{c[3] + 1}]" for c in chosen)


def labels(hits):
    return [(h.chunk.chunk_id, h.chunk.source_label) for h in hits]
