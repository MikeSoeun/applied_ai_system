"""Command-line demo for PawPal+ AI.

Examples:
  python ai_demo.py plan --name Mochi --species dog --age 9 --goal "keep him active but gentle on his joints"
  python ai_demo.py ask "How often should I scoop the litter box?" --species cat
"""

import argparse
import sys

from agent import CareAssistant, CarePlanAgent, apply_plan
from ai_logging import setup_logging
from llm import get_llm
from pawpal_system import Owner, Pet, Scheduler, Task
from rag import Retriever


def print_plan(result):
    print(f"Mode: {result.mode}")
    print("\nAgent steps:")
    for step in result.steps:
        print(f"  - {step}")
    if result.warnings:
        print("\nWarnings:")
        for w in result.warnings:
            print(f"  ! {w}")
    print(f"\nProposed tasks for {result.pet_name} (confidence {result.confidence:.2f}):")
    if not result.tasks:
        print("  (none)")
    for t in result.tasks:
        fixes = f"  <- {'; '.join(t['fixes'])}" if t.get("fixes") else ""
        print(f"  {t['time']}  {t['description']:<34} {t['duration_minutes']:>3} min  [{t['priority']}] [{t['frequency']}]  src={t['source']}{fixes}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="PawPal+ AI demo")
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="build an AI care plan for a pet")
    plan.add_argument("--name", default="Mochi")
    plan.add_argument("--species", default="dog", choices=["dog", "cat", "other"])
    plan.add_argument("--age", type=float, default=None)
    plan.add_argument("--notes", default="")
    plan.add_argument("--goal", default="")
    plan.add_argument("--existing", action="append", default=[],
                      help='existing task for another pet, as "HH:MM Description" (repeatable)')
    plan.add_argument("--accept", action="store_true", help="add the proposed tasks and print the final schedule")

    ask = sub.add_parser("ask", help="ask a pet care question")
    ask.add_argument("question")
    ask.add_argument("--species", default=None, choices=["dog", "cat", "other"])

    args = parser.parse_args(argv)
    setup_logging()
    try:
        retriever = Retriever()
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}")
        return 1
    llm = get_llm()

    if args.command == "plan":
        owner = Owner("Jordan")
        pet = Pet(args.name, args.species, age_years=args.age, notes=args.notes)
        owner.add_pet(pet)
        if args.existing:
            other = Pet("Luna", "cat")
            owner.add_pet(other)
            for item in args.existing:
                time, _, desc = item.partition(" ")
                other.add_task(Task(desc or "Existing task", time))
        scheduler = Scheduler(owner)
        result = CarePlanAgent(scheduler, retriever, llm).run(pet, goal=args.goal)
        print_plan(result)
        if args.accept and result.tasks:
            apply_plan(pet, result.tasks)
            print("\nFinal schedule after the owner accepts the plan:")
            print(scheduler.format_schedule(scheduler.get_todays_schedule()))
            conflicts = scheduler.detect_conflicts()
            print("Conflicts: " + ("; ".join(conflicts) if conflicts else "none"))
    else:
        answer = CareAssistant(retriever, llm).answer(args.question, species=args.species)
        print(f"Mode: {answer.mode}")
        flags = [name for name in ("emergency", "dosing", "refused") if getattr(answer, name)]
        print(f"Confidence: {answer.confidence:.2f}" + (f"   Flags: {', '.join(flags)}" if flags else ""))
        print(f"\n{answer.text}\n")
        if answer.sources:
            print("Sources:")
            for i, (cid, label) in enumerate(answer.sources, 1):
                print(f"  [S{i}] {label} ({cid})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
