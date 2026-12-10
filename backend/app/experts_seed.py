"""Synthetic experts for the demo and dev database. Deterministic: same seed, same people.

Experts are reference data, not login users. The demo needs a few specific ones: one works at the
demo institution (same-institution rule), one declares a conflict with it (COI rule), and one has
a blocked range that covers today (unavailable rule). They are fixed by position, not by chance.
"""

import random
from typing import Any

import yaml

from app.regions import REGIONS_FILE

FIRST_NAMES = [
    "Anika", "Ravi", "Meera", "Suresh", "Lakshmi", "Arjun", "Divya", "Kiran", "Priya", "Vikram",
    "Sunita", "Rahul", "Nandini", "Imran", "Farah", "Gopal", "Ritu", "Mohan", "Asha", "Sanjay",
    "Kavya", "Tarun", "Leela", "Dinesh", "Shalini", "Harish", "Pooja", "Ajay", "Revathi", "Nitin",
    "Geeta", "Bharat", "Sneha", "Yusuf",
]  # fmt: skip
LAST_NAMES = [
    "Rao", "Iyer", "Nair", "Verma", "Menon", "Kulkarni", "Das", "Reddy", "Pillai", "Joshi",
    "Sen", "Mehta", "Chandra", "Khan", "Bose", "Gowda", "Patil", "Shah", "Naidu", "Thomas",
]  # fmt: skip
DISCIPLINES = ["cse", "ece", "eee", "mech", "civil", "mba"]
DEMO_AFFILIATION = "1-DEMO-0001"
DEMO_COI_NAME = "ABC Institute of Technology"
# A region with more than four experts (the southern region holds Tamil Nadu, where the demo sits).
EXTRA_IN = "southern"
PER_REGION = 4
EXTRA = 2


def synthetic_experts(seed: int = 26262) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    experts: list[dict[str, Any]] = []
    for region in yaml.safe_load(REGIONS_FILE.read_text())["regions"]:
        count = PER_REGION + (EXTRA if region["code"] == EXTRA_IN else 0)
        for _ in range(count):
            experts.append(
                {
                    "name": f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}",
                    "state": rng.choice(region["states"]),
                    "disciplines": sorted(rng.sample(DISCIPLINES, rng.choice([1, 2]))),
                }
            )
    for n, expert in enumerate(experts, start=1):
        expert["email"] = f"expert{n:02d}@experts.example"
        expert["affiliation"] = None
        expert["coi_names"] = []
    experts[0]["affiliation"] = DEMO_AFFILIATION  # same-institution
    experts[1]["coi_names"] = [DEMO_COI_NAME]  # declared conflict
    return experts
