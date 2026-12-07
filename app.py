from datetime import date

import streamlit as st

from agent import CareAssistant, CarePlanAgent, apply_plan
from ai_logging import setup_logging
from llm import get_llm
from pawpal_system import Owner, Pet, Task, Scheduler
from rag import Retriever

st.set_page_config(page_title="PawPal+", page_icon="🐾", layout="centered")

st.title("🐾 PawPal+")
st.caption("A pet care planning assistant: add pets, schedule care tasks, and let the AI plan a pet's day from trusted care guides.")


@st.cache_resource
def load_ai():
    """Load the knowledge base and the model client once per app session."""
    setup_logging()
    return Retriever(), get_llm()


try:
    retriever, llm = load_ai()
except (FileNotFoundError, ValueError) as exc:
    retriever, llm = None, None
    st.error(f"AI features are off: {exc}")

# --- Application "memory": keep one Owner alive across reruns ---
if "owner" not in st.session_state:
    st.session_state.owner = Owner("Jordan")

owner = st.session_state.owner
scheduler = Scheduler(owner)

# --- Owner ---
st.subheader("Owner")
owner.name = st.text_input("Owner name", value=owner.name)

st.divider()

# --- Add a pet ---
st.subheader("Add a Pet")
with st.form("add_pet_form", clear_on_submit=True):
    pet_name = st.text_input("Pet name", value="Mochi")
    species = st.selectbox("Species", ["dog", "cat", "other"])
    age = st.number_input("Age in years (0 if unknown)", min_value=0.0, max_value=30.0, value=0.0, step=0.5)
    notes = st.text_input("Notes (optional)", placeholder="e.g. high energy, arthritis, overweight")
    if st.form_submit_button("Add pet"):
        if not pet_name.strip():
            st.error("Please enter a pet name.")
        elif owner.get_pet(pet_name):
            st.error(f"{pet_name} is already added.")
        else:
            owner.add_pet(Pet(pet_name.strip(), species, age_years=age or None, notes=notes.strip()))
            st.success(f"Added {pet_name}!")

if owner.pets:
    st.write("Your pets: " + ", ".join(
        f"{p.name} ({p.species}{f', {p.age_years:g} yrs' if p.age_years else ''})" for p in owner.pets
    ))
else:
    st.info("No pets yet. Add one above.")

st.divider()

# --- Schedule a task ---
st.subheader("Schedule a Task")
if owner.pets:
    with st.form("add_task_form", clear_on_submit=True):
        pet_choice = st.selectbox("Pet", [p.name for p in owner.pets])
        task_title = st.text_input("Task", value="Morning walk")
        col1, col2 = st.columns(2)
        with col1:
            task_time = st.time_input("Time", value=None)
            duration = st.number_input("Duration (minutes)", min_value=1, max_value=240, value=20)
        with col2:
            priority = st.selectbox("Priority", ["low", "medium", "high"], index=2)
            frequency = st.selectbox("Repeats", ["once", "daily", "weekly"])
        if st.form_submit_button("Add task"):
            if task_time is None or not task_title.strip():
                st.error("Please enter a task name and a time.")
            else:
                pet = owner.get_pet(pet_choice)
                pet.add_task(
                    Task(
                        description=task_title.strip(),
                        time=task_time.strftime("%H:%M"),
                        duration_minutes=int(duration),
                        priority=priority,
                        frequency=frequency,
                    )
                )
                st.success(f"Scheduled '{task_title}' for {pet_choice} at {task_time:%H:%M}.")
else:
    st.caption("Add a pet first to schedule tasks.")

st.divider()

st.subheader("🤖 AI Care Assistant")
if retriever is not None:
    st.caption(
        f"Mode: {'Gemini (' + llm.model + ')' if llm else 'offline (set GEMINI_API_KEY to use Gemini)'}. "
        "Answers come only from PawPal+'s care guides. This is not veterinary advice."
    )
    plan_tab, ask_tab = st.tabs(["Plan my pet's day", "Ask a care question"])

    with plan_tab:
        if not owner.pets:
            st.caption("Add a pet first.")
        else:
            ai_pet_name = st.selectbox("Plan for", [p.name for p in owner.pets], key="ai_pet")
            goal = st.text_input("Goal (optional)", placeholder="e.g. more exercise, gentle on joints")
            if st.button("Generate care plan"):
                ai_pet = owner.get_pet(ai_pet_name)
                with st.spinner("Retrieving guides and checking the plan..."):
                    st.session_state.plan = CarePlanAgent(scheduler, retriever, llm).run(ai_pet, goal=goal)

            plan = st.session_state.get("plan")
            if plan is not None:
                if plan.emergency:
                    st.error(plan.warnings[0])
                else:
                    st.metric("Plan confidence", f"{plan.confidence:.0%}")
                    for w in plan.warnings:
                        st.warning(w)
                    with st.expander("How the agent built this plan"):
                        for step in plan.steps:
                            st.write("• " + step)
                    if plan.tasks:
                        st.write(f"Proposed tasks for **{plan.pet_name}**. Untick anything you don't want, then add.")
                        chosen = []
                        for i, t in enumerate(plan.tasks):
                            note = f" _(fixed: {'; '.join(t['fixes'])})_" if t.get("fixes") else ""
                            label = (
                                f"{t['time']} - {t['description']} ({t['duration_minutes']} min, "
                                f"{t['priority']}, {t['frequency']}) - source: {t['source']}{note}"
                            )
                            if st.checkbox(label, value=True, key=f"plan_{id(plan)}_{i}"):
                                chosen.append(t)
                        if st.button("Add selected tasks to schedule"):
                            plan_pet = owner.get_pet(plan.pet_name)
                            added = apply_plan(plan_pet, chosen)
                            st.session_state.message = f"Added {added} AI-planned tasks for {plan.pet_name}."
                            del st.session_state.plan
                            st.rerun()
                    else:
                        st.info("The agent had no new tasks to suggest.")

    with ask_tab:
        question = st.text_input("Question", placeholder="e.g. How often should I trim my dog's nails?")
        q_species = st.selectbox("About a", ["dog", "cat", "any pet"], key="q_species")
        if st.button("Ask"):
            answer = CareAssistant(retriever, llm).answer(
                question, species=None if q_species == "any pet" else q_species
            )
            if answer.emergency:
                st.error(answer.text)
            elif answer.refused:
                st.info(answer.text)
            else:
                if answer.dosing:
                    st.warning("Medication question: no doses are given.")
                st.write(answer.text)
                st.caption(f"Confidence: {answer.confidence:.0%}")
            if answer.sources:
                st.caption("Sources: " + "; ".join(f"[S{i}] {label}" for i, (_, label) in enumerate(answer.sources, 1)))

st.divider()

# --- Today's schedule ---
st.subheader(f"Today's Schedule ({date.today():%A, %b %d})")

# Show the message saved by "Complete task" before the rerun
if "message" in st.session_state:
    st.success(st.session_state.pop("message"))

# Conflict warnings come first so the owner sees them right away
for warning in scheduler.detect_conflicts():
    st.warning(f"⚠️ {warning}. Consider moving one of these tasks.")

pet_filter = st.selectbox("Show tasks for", ["All pets"] + [p.name for p in owner.pets])
hide_done = st.checkbox("Hide completed tasks")

todays = scheduler.get_todays_schedule()
if pet_filter != "All pets":
    todays = [(p, t) for p, t in todays if p.name == pet_filter]
if hide_done:
    todays = [(p, t) for p, t in todays if not t.completed]

if todays:
    st.table(
        [
            {
                "Time": t.time,
                "Pet": p.name,
                "Task": t.description,
                "Minutes": t.duration_minutes,
                "Priority": t.priority,
                "Repeats": t.frequency,
                "Status": "✅ done" if t.completed else "⏳ to do",
            }
            for p, t in todays
        ]
    )

    # Mark a task complete (recurring tasks schedule their next occurrence)
    open_tasks = [(p, t) for p, t in todays if not t.completed]
    if open_tasks:
        labels = [f"{t.time} - {p.name}: {t.description}" for p, t in open_tasks]
        choice = st.selectbox("Mark a task complete", labels)
        if st.button("Complete task"):
            pet, task = open_tasks[labels.index(choice)]
            new_task = scheduler.mark_task_complete(pet, task)
            if new_task:
                st.session_state.message = f"Done! Next '{task.description}' scheduled for {new_task.due_date:%a %b %d}."
            else:
                st.session_state.message = f"Done! '{task.description}' completed."
            st.rerun()  # refresh so the table shows the new status
    else:
        st.success("All of today's tasks are complete! 🎉")
else:
    st.info("No tasks scheduled for today.")
