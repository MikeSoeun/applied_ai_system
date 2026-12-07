"""Tests for the PawPal+ AI layer: retrieval, guardrails, the care-plan agent, and the Q&A assistant."""

import json
from datetime import date

import pytest

import guardrails
from agent import CareAssistant, CarePlanAgent, apply_plan, extract_json, parse_task_line, shift_time
from pawpal_system import Owner, Pet, Scheduler, Task
from rag import Retriever


@pytest.fixture(scope="module")
def retriever():
    return Retriever()


class FakeLLM:
    """Returns canned replies in order, so tests never call a real model."""

    name = "fake"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def generate(self, prompt):
        self.prompts.append(prompt)
        reply = self.replies.pop(0) if self.replies else ""
        if isinstance(reply, Exception):
            raise reply
        return reply


def make_world(species="dog", age=4, notes=""):
    owner = Owner("Jordan")
    pet = Pet("Mochi", species, age_years=age, notes=notes)
    owner.add_pet(pet)
    return Scheduler(owner), pet



@pytest.mark.parametrize(
    "query, species, expected",
    [
        ("how often should I walk my dog", "dog", "dog_exercise#1"),
        ("how often should I scoop the litter box", "cat", "cat_litter_enrichment#1"),
        ("flea and tick prevention", "cat", "medications#2"),
        ("how many meals should a kitten eat", "cat", "young_pets#1"),
        ("is it safe to walk in hot weather", "dog", "dog_exercise#2"),
        ("my old dog has stiff joints", "dog", "senior_pets#2"),
    ],
)
def test_retriever_finds_expected_section_in_top3(retriever, query, species, expected):
    ids = [r.chunk.chunk_id for r in retriever.search(query, species=species, top_k=3)]
    assert expected in ids


def test_species_filter_hides_other_species_guides(retriever):
    results = retriever.search("litter box feeding play", species="dog", top_k=10)
    assert all(r.chunk.species in ("dog", "all") for r in results)


def test_off_topic_query_scores_low(retriever):
    results = retriever.search("what is the capital of France", top_k=3)
    assert not results or results[0].score < 4.0


def test_missing_knowledge_base_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        Retriever(kb_dir=str(tmp_path / "nope"))



@pytest.mark.parametrize("text", ["my dog ate chocolate", "my cat ate a lily", "my dog is having a seizure"])
def test_emergencies_are_detected(text):
    assert guardrails.is_emergency(text)


@pytest.mark.parametrize("text", ["what foods are toxic to dogs", "how often should I walk my dog"])
def test_normal_questions_are_not_emergencies(text):
    assert not guardrails.is_emergency(text)


def test_dosing_question_detected_but_feeding_question_is_not():
    assert guardrails.is_dosing_question("How much Benadryl can I give my dog?")
    assert not guardrails.is_dosing_question("How much should I feed my cat?")


def test_validate_task_fields_catches_each_problem():
    bad = {"description": "Give 25 mg pill", "time": "25:00", "duration_minutes": 0, "priority": "urgent", "frequency": "monthly"}
    problems = guardrails.validate_task_fields(bad)
    assert len(problems) == 5


def test_helpers():
    assert shift_time("07:30", 15) == "07:45"
    assert shift_time("23:50", 15) is None
    assert extract_json('Sure!\n```json\n[{"a": 1}]\n```') == [{"a": 1}]
    assert parse_task_line("Gentle short walk | 08:00 | 15 | high | daily | dog", "x", "cat") is None



def test_offline_plan_is_valid_grounded_and_conflict_free(retriever):
    scheduler, pet = make_world()
    result = CarePlanAgent(scheduler, retriever).run(pet)
    assert result.mode == "offline"
    assert 5 <= len(result.tasks) <= 10
    source_ids = {cid for cid, _ in result.sources}
    for t in result.tasks:
        assert guardrails.validate_task_fields(t) == []
        assert t["source"] in source_ids
    apply_plan(pet, result.tasks)
    assert scheduler.detect_conflicts() == []


def test_agent_moves_task_that_conflicts_with_another_pet(retriever):
    scheduler, pet = make_world()
    cat = Pet("Luna", "cat")
    cat.add_task(Task("Feeding", "07:30"))
    scheduler.owner.add_pet(cat)
    result = CarePlanAgent(scheduler, retriever).run(pet)
    walk = next(t for t in result.tasks if t["description"] == "Morning walk")
    assert walk["time"] == "07:45"
    assert any("moved 07:30" in f for f in walk["fixes"])


def test_agent_skips_tasks_the_pet_already_has(retriever):
    scheduler, pet = make_world()
    pet.add_task(Task("Breakfast", "06:45"))
    result = CarePlanAgent(scheduler, retriever).run(pet)
    assert "Breakfast" not in [t["description"] for t in result.tasks]


def test_senior_cat_gets_no_walks(retriever):
    scheduler, pet = make_world(species="cat", age=13)
    result = CarePlanAgent(scheduler, retriever).run(pet)
    names = [t["description"].lower() for t in result.tasks]
    assert not any("walk" in n for n in names)
    assert "gentle play session" in names


def test_emergency_goal_stops_the_agent(retriever):
    scheduler, pet = make_world()
    result = CarePlanAgent(scheduler, retriever).run(pet, goal="he just ate chocolate")
    assert result.emergency and result.tasks == []


def test_unknown_species_has_capped_confidence(retriever):
    scheduler, pet = make_world(species="other", age=None)
    result = CarePlanAgent(scheduler, retriever).run(pet)
    assert result.confidence <= 0.5
    assert any("dogs and cats" in w for w in result.warnings)


def test_offline_plans_are_consistent(retriever):
    s1, p1 = make_world()
    s2, p2 = make_world()
    r1 = CarePlanAgent(s1, retriever).run(p1)
    r2 = CarePlanAgent(s2, retriever).run(p2)
    assert r1.tasks == r2.tasks and r1.confidence == r2.confidence



def test_llm_plan_is_used_and_ungrounded_or_unsafe_tasks_are_handled(retriever):
    scheduler, pet = make_world()
    reply = json.dumps([
        {"description": "Morning walk", "time": "07:30", "duration_minutes": 30, "priority": "high", "frequency": "daily", "source": "dog_exercise#1"},
        {"description": "Give 50 mg pill", "time": "08:00", "duration_minutes": 5, "priority": "high", "frequency": "daily", "source": "dog_feeding#1"},
        {"description": "Swim lesson", "time": "10:00", "duration_minutes": 30, "priority": "low", "frequency": "weekly", "source": "made_up#1"},
    ])
    result = CarePlanAgent(scheduler, retriever, FakeLLM(reply)).run(pet)
    names = [t["description"] for t in result.tasks]
    assert result.mode == "fake"
    assert "Morning walk" in names
    assert "Give medication (as prescribed)" in names
    assert "Swim lesson" not in names
    assert result.confidence < 1.0


def test_llm_bad_json_is_retried_then_falls_back_offline(retriever):
    scheduler, pet = make_world()
    llm = FakeLLM("not json", RuntimeError("API down"))
    result = CarePlanAgent(scheduler, retriever, llm).run(pet)
    assert len(llm.prompts) == 2
    assert "previous answer had problems" in llm.prompts[1]
    assert result.mode.startswith("offline")
    assert result.tasks



def test_answer_is_grounded_with_citation(retriever):
    answer = CareAssistant(retriever).answer("How often should I trim my dog's nails?", species="dog")
    assert not answer.refused
    assert "[S1]" in answer.text and "three to four weeks" in answer.text


def test_off_topic_question_is_refused(retriever):
    answer = CareAssistant(retriever).answer("What's the best stock to buy?")
    assert answer.refused and answer.sources == []


def test_emergency_question_gets_emergency_message(retriever):
    answer = CareAssistant(retriever).answer("My cat ate part of a lily", species="cat")
    assert answer.emergency
    assert answer.text.startswith(guardrails.EMERGENCY_MESSAGE)


def test_dosing_question_never_gets_a_dose(retriever):
    llm = FakeLLM("Give 25 mg per pound [S1]")
    answer = CareAssistant(retriever, llm).answer("How much Benadryl can I give my dog?", species="dog")
    assert answer.dosing
    assert not guardrails.contains_dose_amount(answer.text)
    assert llm.prompts == []


def test_llm_answer_without_citation_is_rejected(retriever):
    llm = FakeLLM("Just walk them a lot.", "Still no citation.")
    answer = CareAssistant(retriever, llm).answer("How often should I walk my dog?", species="dog")
    assert len(llm.prompts) == 2
    assert answer.mode.startswith("offline")
    assert "[S1]" in answer.text


def test_llm_answer_with_citation_is_accepted(retriever):
    llm = FakeLLM("Two walks a day, about 30 to 60 minutes total [S1].")
    answer = CareAssistant(retriever, llm).answer("How often should I walk my dog?", species="dog")
    assert answer.text == "Two walks a day, about 30 to 60 minutes total [S1]."
    assert answer.mode == "fake"


def test_apply_plan_adds_real_tasks_for_today(retriever):
    scheduler, pet = make_world()
    result = CarePlanAgent(scheduler, retriever).run(pet)
    added = apply_plan(pet, result.tasks)
    assert added == len(pet.tasks)
    assert all(t.due_date == date.today() for t in pet.tasks)
