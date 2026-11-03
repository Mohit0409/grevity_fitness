"""Input validation, safety screening, nutrition targets and plan checks for paid AI diet plans.

Everything here is deterministic. The AI only arranges meals around the targets computed
here, and its output is checked against the buyer's diet rules before anyone sees it.
"""
from __future__ import annotations

from typing import Mapping
import re


class DietInputError(Exception):
    def __init__(self, fields: Mapping[str, str]) -> None:
        super().__init__("Diet plan input is invalid")
        self.fields = dict(fields)


class PlanValidationError(Exception):
    def __init__(self, issues: list[str]) -> None:
        super().__init__("Generated plan failed validation")
        self.issues = issues


SEXES = {"male", "female", "unspecified"}
ACTIVITY_FACTORS = {"sedentary": 1.2, "light": 1.375, "moderate": 1.55, "very_active": 1.725}
GOALS = {"fat_loss", "muscle_gain", "maintenance", "general_fitness"}
DIET_TYPES = {"vegetarian", "non_vegetarian", "eggetarian", "vegan", "jain"}
BUDGETS = {
    "low": "under Rs 150 per day",
    "medium": "Rs 150 to 250 per day",
    "high": "Rs 250 to 400 per day",
    "flexible": "Rs 400 or more per day",
}
CUISINES = {
    "mixed_indian": "mixed Indian",
    "north_indian": "North Indian",
    "south_indian": "South Indian",
    "gujarati_rajasthani": "Gujarati and Rajasthani",
    "maharashtrian": "Maharashtrian",
    "bengali": "Bengali",
}
TRAINING_TIMES = {"morning", "afternoon", "evening", "none"}
HEALTH_CONDITIONS = {
    "diabetes", "thyroid", "pcos", "high_blood_pressure", "heart_disease",
    "kidney_disease", "liver_disease", "digestive_disorder", "other",
}
GOAL_LABELS = {
    "fat_loss": "Fat loss",
    "muscle_gain": "Muscle gain",
    "maintenance": "Weight maintenance",
    "general_fitness": "General fitness",
}
DIET_LABELS = {
    "vegetarian": "Vegetarian",
    "non_vegetarian": "Non-vegetarian",
    "eggetarian": "Eggetarian",
    "vegan": "Vegan",
    "jain": "Jain",
}
REVIEW_REASON_LABELS = {
    "minor": "Under 18",
    "senior": "Over 70",
    "pregnancy": "Pregnant or breastfeeding",
    "medical_condition": "Medical condition",
    "medication": "Takes medication that affects nutrition",
    "eating_disorder": "History of an eating disorder",
    "underweight": "BMI below 18.5",
    "severe_obesity": "BMI 40 or above",
}

SLOTS = ("breakfast", "mid_morning", "lunch", "evening_snack", "dinner", "pre_workout", "post_workout")
SLOT_LABELS = {
    "breakfast": "Breakfast",
    "mid_morning": "Mid-morning snack",
    "lunch": "Lunch",
    "evening_snack": "Evening snack",
    "dinner": "Dinner",
    "pre_workout": "Pre-workout",
    "post_workout": "Post-workout",
}
REQUIRED_SLOTS = {
    3: ("breakfast", "lunch", "dinner"),
    4: ("breakfast", "lunch", "evening_snack", "dinner"),
    5: ("breakfast", "mid_morning", "lunch", "evening_snack", "dinner"),
    6: ("breakfast", "mid_morning", "lunch", "evening_snack", "dinner"),
}

NAME_PATTERN = re.compile(r"^[A-Za-zऀ-ॿ][A-Za-zऀ-ॿ .'-]{1,59}$")
FOOD_TEXT_PATTERN = re.compile(r"^[A-Za-z0-9ऀ-ॿ ,./()&'-]*$")

MEAT_WORDS = (
    "chicken", "mutton", "lamb", "goat", "beef", "pork", "bacon", "ham", "meat", "keema", "kheema",
    "fish", "tuna", "salmon", "rohu", "pomfret", "surmai", "prawn", "prawns", "shrimp", "crab",
    "seafood", "squid", "lobster", "gelatin", "gelatine", "sausage", "salami", "pepperoni",
)
EGG_WORDS = ("egg", "eggs", "omelette", "omelet", "anda", "mayonnaise", "mayo")
DAIRY_WORDS = (
    "milk", "paneer", "curd", "curds", "dahi", "ghee", "butter", "cheese", "yogurt", "yoghurt",
    "whey", "buttermilk", "chaas", "chhaas", "lassi", "cream", "khoa", "khoya", "raita", "shrikhand",
    "kheer", "honey", "casein",
)
PLANT_MILK_PREFIXES = ("soy", "soya", "almond", "oat", "coconut", "peanut", "rice", "cashew")
VEGAN_EXEMPT_PHRASES = ("peanut butter", "almond butter", "cashew butter", "coconut cream", "soy curd", "soya curd")
JAIN_WORDS = (
    "onion", "onions", "garlic", "potato", "potatoes", "carrot", "carrots", "radish", "beetroot",
    "beet", "ginger", "sweet potato", "yam", "mushroom", "mushrooms", "aloo", "pyaz", "pyaaz",
    "lehsun", "lahsun", "adrak", "mooli", "shakarkandi", "arbi", "suran", "turnip", "honey",
    "spring onion", "leek", "shallot",
)
JAIN_EXEMPT_PHRASES = ("dry ginger", "ginger powder", "sonth", "saunth")
ALLERGEN_EXPANSIONS = {
    "peanut": ("peanut", "peanuts", "groundnut", "groundnuts", "moongphali", "mungfali"),
    "groundnut": ("peanut", "peanuts", "groundnut", "groundnuts", "moongphali", "mungfali"),
    "nut": ("almond", "almonds", "cashew", "cashews", "walnut", "walnuts", "pistachio", "pista", "badam", "kaju", "akhrot"),
    "nuts": ("almond", "almonds", "cashew", "cashews", "walnut", "walnuts", "pistachio", "pista", "badam", "kaju", "akhrot"),
    "tree nut": ("almond", "almonds", "cashew", "cashews", "walnut", "walnuts", "pistachio", "pista", "badam", "kaju", "akhrot"),
    "lactose": DAIRY_WORDS,
    "dairy": DAIRY_WORDS,
    "milk": DAIRY_WORDS,
    "gluten": ("wheat", "atta", "roti", "chapati", "chapatti", "phulka", "paratha", "maida", "suji", "sooji", "rava", "semolina", "bread", "dalia", "barley", "pasta", "noodles", "upma", "poori", "puri", "naan", "seitan"),
    "wheat": ("wheat", "atta", "roti", "chapati", "chapatti", "phulka", "paratha", "maida", "suji", "sooji", "rava", "semolina", "bread", "dalia", "pasta", "noodles", "upma", "poori", "puri", "naan"),
    "soy": ("soy", "soya", "tofu", "edamame", "tempeh"),
    "soya": ("soy", "soya", "tofu", "edamame", "tempeh"),
    "egg": EGG_WORDS,
    "eggs": EGG_WORDS,
    "fish": ("fish", "tuna", "salmon", "rohu", "pomfret", "surmai", "sardine", "mackerel"),
    "seafood": ("fish", "tuna", "salmon", "prawn", "prawns", "shrimp", "crab", "squid", "lobster", "seafood"),
    "shellfish": ("prawn", "prawns", "shrimp", "crab", "lobster"),
    "sesame": ("sesame", "til", "tahini"),
}


def _number(payload: Mapping[str, object], key: str, errors: dict[str, str], minimum: float, maximum: float, label: str) -> float:
    value = payload.get(key)
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        errors[key] = f"Enter your {label}"
        return 0.0
    if number != number or not minimum <= number <= maximum:
        errors[key] = f"Enter a {label} between {minimum:g} and {maximum:g}"
        return 0.0
    return number


def _choice(payload: Mapping[str, object], key: str, allowed: set[str] | dict[str, str], errors: dict[str, str], message: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or value not in allowed:
        errors[key] = message
        return ""
    return value


def normalize_phone(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    digits = "".join(character for character in value if character.isdigit())
    if len(digits) == 10 and digits[0] in "6789":
        return "+91" + digits
    if len(digits) == 12 and digits.startswith("91") and digits[2] in "6789":
        return "+" + digits
    return None


def _food_terms(value: object, key: str, errors: dict[str, str]) -> list[str]:
    if value in (None, ""):
        return []
    if not isinstance(value, str):
        errors[key] = "Use plain food names separated by commas"
        return []
    text = " ".join(value.split())
    if len(text) > 160 or not FOOD_TEXT_PATTERN.fullmatch(text):
        errors[key] = "Use plain food names separated by commas (up to 160 characters)"
        return []
    terms: list[str] = []
    for raw in re.split(r",|/|&|\band\b", text, flags=re.IGNORECASE):
        term = raw.strip(" .()'-").casefold()
        if not term or term in {"none", "no", "nil", "na", "n/a"}:
            continue
        if len(term) < 2 or len(term) > 30 or len(term.split()) > 3:
            errors[key] = "Keep each food to a short name, for example: peanuts, mushroom"
            return []
        if term not in terms:
            terms.append(term)
    if len(terms) > 10:
        errors[key] = "List up to 10 foods"
        return []
    return terms


def validate_input(payload: Mapping[str, object]) -> dict[str, object]:
    """Return a clean snapshot of the buyer's answers or raise DietInputError."""
    allowed = {
        "name", "phone", "age", "sex", "heightCm", "weightKg", "activity", "goal", "targetWeightKg",
        "dietType", "allergies", "avoidFoods", "mealsPerDay", "budget", "cuisine", "trainingTime",
        "health", "consent", "website",
    }
    errors: dict[str, str] = {}
    unknown = sorted(set(payload) - allowed)
    if unknown:
        errors["request"] = "Unexpected fields were sent"
    if payload.get("website"):
        errors["request"] = "Request was rejected"
    name = " ".join(str(payload.get("name") or "").split())
    if not NAME_PATTERN.fullmatch(name):
        errors["name"] = "Enter your name (letters only)"
    phone = normalize_phone(payload.get("phone"))
    if phone is None:
        errors["phone"] = "Enter a valid 10-digit Indian mobile number"
    age = _number(payload, "age", errors, 10, 100, "age")
    if age and age != int(age):
        errors["age"] = "Enter your age in whole years"
    sex = _choice(payload, "sex", SEXES, errors, "Choose an option")
    height = _number(payload, "heightCm", errors, 120, 220, "height in cm")
    weight = _number(payload, "weightKg", errors, 30, 250, "weight in kg")
    activity = _choice(payload, "activity", ACTIVITY_FACTORS, errors, "Choose your activity level")
    goal = _choice(payload, "goal", GOALS, errors, "Choose your goal")
    diet_type = _choice(payload, "dietType", DIET_TYPES, errors, "Choose your diet type")
    budget = _choice(payload, "budget", BUDGETS, errors, "Choose your daily food budget")
    cuisine = _choice(payload, "cuisine", CUISINES, errors, "Choose your food preference")
    training_time = _choice(payload, "trainingTime", TRAINING_TIMES, errors, "Choose when you train")
    meals_value = payload.get("mealsPerDay")
    meals = meals_value if isinstance(meals_value, int) and not isinstance(meals_value, bool) else None
    if meals not in REQUIRED_SLOTS:
        errors["mealsPerDay"] = "Choose 3, 4, 5 or 6 meals"
    allergies = _food_terms(payload.get("allergies"), "allergies", errors)
    avoid = _food_terms(payload.get("avoidFoods"), "avoidFoods", errors)
    target: float | None = None
    if payload.get("targetWeightKg") not in (None, ""):
        target = _number(payload, "targetWeightKg", errors, 30, 250, "target weight in kg")
    if payload.get("consent") is not True:
        errors["consent"] = "Please confirm you have read the health note"

    health = payload.get("health") or {}
    if not isinstance(health, Mapping):
        errors["health"] = "Health answers are invalid"
        health = {}
    conditions = health.get("conditions") or []
    if not isinstance(conditions, list) or any(item not in HEALTH_CONDITIONS for item in conditions):
        errors["health"] = "Health answers are invalid"
        conditions = []
    flags = {}
    for key in ("takesMedication", "pregnantOrBreastfeeding", "eatingDisorderHistory"):
        value = health.get(key, False)
        if not isinstance(value, bool):
            errors["health"] = "Health answers are invalid"
            value = False
        flags[key] = value

    if not errors and target is not None and height:
        target_bmi = target / ((height / 100) ** 2)
        if goal == "fat_loss" and target >= weight:
            errors["targetWeightKg"] = "For fat loss, the target should be below your current weight"
        elif goal == "muscle_gain" and target <= weight:
            errors["targetWeightKg"] = "For muscle gain, the target should be above your current weight"
        elif target_bmi < 18.5:
            errors["targetWeightKg"] = "That target is below a healthy weight for your height"
    if errors:
        raise DietInputError(errors)
    return {
        "name": name,
        "phone": phone,
        "age": int(age),
        "sex": sex,
        "heightCm": round(height, 1),
        "weightKg": round(weight, 1),
        "activity": activity,
        "goal": goal,
        "targetWeightKg": round(target, 1) if target is not None else None,
        "dietType": diet_type,
        "allergies": allergies,
        "avoidFoods": avoid,
        "mealsPerDay": meals,
        "budget": budget,
        "cuisine": cuisine,
        "trainingTime": training_time,
        "health": {"conditions": sorted(set(conditions)), **flags},
    }


def bmi(snapshot: Mapping[str, object]) -> float:
    height_m = float(snapshot["heightCm"]) / 100
    return float(snapshot["weightKg"]) / (height_m * height_m)


def review_reasons(snapshot: Mapping[str, object]) -> list[str]:
    """Reasons a professional should plan this person's diet instead of the automatic plan."""
    health = snapshot["health"]
    assert isinstance(health, Mapping)
    reasons: list[str] = []
    age = int(snapshot["age"])  # type: ignore[arg-type]
    if age < 18:
        reasons.append("minor")
    if age > 70:
        reasons.append("senior")
    if health.get("pregnantOrBreastfeeding"):
        reasons.append("pregnancy")
    if health.get("conditions"):
        reasons.append("medical_condition")
    if health.get("takesMedication"):
        reasons.append("medication")
    if health.get("eatingDisorderHistory"):
        reasons.append("eating_disorder")
    value = bmi(snapshot)
    if value < 18.5:
        reasons.append("underweight")
    if value >= 40:
        reasons.append("severe_obesity")
    return reasons


def _round_to(value: float, step: int) -> int:
    return int(round(value / step) * step)


def compute_targets(snapshot: Mapping[str, object]) -> dict[str, object]:
    """Daily targets from the Mifflin-St Jeor equation with conservative goal adjustments."""
    weight = float(snapshot["weightKg"])  # type: ignore[arg-type]
    height = float(snapshot["heightCm"])  # type: ignore[arg-type]
    age = int(snapshot["age"])  # type: ignore[arg-type]
    sex = snapshot["sex"]
    offset = {"male": 5, "female": -161}.get(str(sex), -78)
    bmr = 10 * weight + 6.25 * height - 5 * age + offset
    tdee = bmr * ACTIVITY_FACTORS[str(snapshot["activity"])]
    goal = str(snapshot["goal"])
    floor = {"male": 1500, "female": 1200}.get(str(sex), 1350)
    if goal == "fat_loss":
        calories = max(tdee * 0.8, bmr, floor)
        adjustment = "about 20% below maintenance"
    elif goal == "muscle_gain":
        calories = tdee * 1.1
        adjustment = "about 10% above maintenance"
    else:
        calories = max(tdee, floor)
        adjustment = "at maintenance"
    calories = _round_to(calories, 50)
    height_m = height / 100
    reference_weight = min(weight, 25 * height_m * height_m) if bmi(snapshot) > 30 else weight
    protein_per_kg = {"fat_loss": 1.8, "muscle_gain": 1.8, "maintenance": 1.4, "general_fitness": 1.2}[goal]
    protein = min(protein_per_kg * reference_weight, 2.0 * reference_weight)
    fat = calories * 0.25 / 9
    carbs = max(0.0, (calories - protein * 4 - fat * 9) / 4)
    water = min(4.5, max(2.0, weight * 0.035))
    return {
        "method": "Mifflin-St Jeor",
        "bmi": round(bmi(snapshot), 1),
        "bmr": int(round(bmr)),
        "maintenanceCalories": int(round(tdee)),
        "calories": calories,
        "adjustment": adjustment,
        "proteinG": int(round(protein)),
        "carbsG": int(round(carbs)),
        "fatG": int(round(fat)),
        "fibreG": int(round(calories / 1000 * 14)),
        "waterLitres": round(water, 1),
    }


def forbidden_terms(snapshot: Mapping[str, object]) -> tuple[str, ...]:
    diet = str(snapshot["dietType"])
    words: list[str] = []
    if diet in {"vegetarian", "eggetarian", "vegan", "jain"}:
        words.extend(MEAT_WORDS)
    if diet in {"vegetarian", "vegan", "jain"}:
        words.extend(EGG_WORDS)
    if diet == "vegan":
        words.extend(DAIRY_WORDS)
    if diet == "jain":
        words.extend(JAIN_WORDS)
    for term in [*snapshot.get("allergies", []), *snapshot.get("avoidFoods", [])]:  # type: ignore[misc]
        words.append(str(term))
        expanded = ALLERGEN_EXPANSIONS.get(str(term)) or ALLERGEN_EXPANSIONS.get(str(term).rstrip("s"))
        if expanded:
            words.extend(expanded)
    seen: dict[str, None] = {}
    for word in words:
        seen.setdefault(word.casefold(), None)
    return tuple(seen)


def find_forbidden(text: str, terms: tuple[str, ...], diet_type: str) -> list[str]:
    lowered = " ".join(text.casefold().split())
    if diet_type == "vegan":
        for phrase in VEGAN_EXEMPT_PHRASES:
            lowered = lowered.replace(phrase, " ")
        lowered = re.sub(r"\b(" + "|".join(PLANT_MILK_PREFIXES) + r")[ -]?(milk|curd|yogurt|yoghurt)\b", " ", lowered)
    if diet_type == "jain":
        for phrase in JAIN_EXEMPT_PHRASES:
            lowered = lowered.replace(phrase, " ")
    hits = []
    for term in terms:
        if re.search(r"(?<![a-zऀ-ॿ])" + re.escape(term) + r"(?![a-zऀ-ॿ])", lowered):
            hits.append(term)
    return hits


def _text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _whole(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == value:
        return int(round(value))
    return None


def validate_plan(raw: object, snapshot: Mapping[str, object], targets: Mapping[str, object]) -> dict[str, object]:
    """Check the AI's plan against the schema, the buyer's diet rules and the calorie target."""
    issues: list[str] = []
    if not isinstance(raw, Mapping):
        raise PlanValidationError(["Plan is not an object"])
    terms = forbidden_terms(snapshot)
    diet_type = str(snapshot["dietType"])
    required = REQUIRED_SLOTS[int(snapshot["mealsPerDay"])]  # type: ignore[arg-type]
    target_kcal = int(targets["calories"])  # type: ignore[arg-type]
    days_raw = raw.get("days")
    if not isinstance(days_raw, list) or len(days_raw) != 7:
        raise PlanValidationError(["Plan must contain exactly 7 days"])
    days = []
    for index, day in enumerate(days_raw, start=1):
        if not isinstance(day, Mapping) or not isinstance(day.get("meals"), list):
            issues.append(f"Day {index} has no meals")
            continue
        meals = []
        slots_seen = []
        for meal in day["meals"][:8]:
            if not isinstance(meal, Mapping):
                issues.append(f"Day {index} has an invalid meal")
                continue
            slot = meal.get("slot")
            if slot not in SLOTS or slot in slots_seen:
                issues.append(f"Day {index} has an invalid or repeated meal slot")
                continue
            slots_seen.append(str(slot))
            items = []
            for item in (meal.get("items") or [])[:8]:
                if isinstance(item, Mapping):
                    food = _text(item.get("food"), 80)
                    quantity = _text(item.get("quantity"), 40)
                    if food and quantity:
                        items.append({"food": food, "quantity": quantity})
            kcal = _whole(meal.get("approx_kcal"))
            protein = _whole(meal.get("approx_protein_g"))
            title = _text(meal.get("title"), 80)
            swap = _text(meal.get("swap"), 120)
            if not title or not items or kcal is None or protein is None or not 0 < kcal < 2000 or not 0 <= protein < 150:
                issues.append(f"Day {index} {SLOT_LABELS[str(slot)]} is incomplete")
                continue
            hits = find_forbidden(" ".join([title, swap, *(f"{i['food']} {i['quantity']}" for i in items)]), terms, diet_type)
            if hits:
                issues.append(f"Day {index} {SLOT_LABELS[str(slot)]} contains excluded food: {', '.join(hits[:3])}")
            meals.append({"slot": slot, "title": title, "items": items, "kcal": kcal, "proteinG": protein, "swap": swap})
        missing = [SLOT_LABELS[slot] for slot in required if slot not in slots_seen]
        if missing:
            issues.append(f"Day {index} is missing {', '.join(missing)}")
        meals.sort(key=lambda item: _slot_order(str(item["slot"])))
        total = sum(int(meal["kcal"]) for meal in meals)
        if meals and not 0.85 * target_kcal <= total <= 1.15 * target_kcal:
            issues.append(f"Day {index} totals {total} kcal against a {target_kcal} kcal target")
        cost = _whole(day.get("approx_cost_inr"))
        days.append({
            "day": f"Day {index}",
            "meals": meals,
            "totalKcal": total,
            "totalProteinG": sum(int(meal["proteinG"]) for meal in meals),
            "approxCostInr": cost if cost is not None and 0 < cost < 5000 else None,
        })
    substitutions = []
    for entry in (raw.get("substitutions") or [])[:12]:
        if isinstance(entry, Mapping):
            instead = _text(entry.get("instead_of"), 60)
            use = _text(entry.get("use"), 100)
            if instead and use:
                if find_forbidden(use, terms, diet_type):
                    issues.append("A substitution suggests an excluded food")
                substitutions.append({"insteadOf": instead, "use": use})
    tips = [_text(tip, 160) for tip in (raw.get("hydration_tips") or [])[:6] if _text(tip, 160)]
    notes = [_text(note, 200) for note in (raw.get("notes") or [])[:6] if _text(note, 200)]
    if find_forbidden(" ".join(notes), terms, diet_type):
        issues.append("A note suggests an excluded food")
    summary = _text(raw.get("summary"), 400)
    if not summary:
        issues.append("Plan summary is missing")
    if issues:
        raise PlanValidationError(issues)
    return {
        "summary": summary,
        "days": days,
        "substitutions": substitutions,
        "hydrationTips": tips,
        "notes": notes,
    }


def _slot_order(slot: str) -> int:
    order = ("breakfast", "mid_morning", "pre_workout", "lunch", "evening_snack", "post_workout", "dinner")
    return order.index(slot) if slot in order else len(order)
