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

# Websites that send buyers to the paid page; the gym brands the plan, the checkout and the PDF.
GYMS = ("gravity", "nfs", "mj44")

# Plan lengths on sale. The price lives here so the order, the checkout and the page agree.
PLAN_KINDS = {
    "weekly": {"weeks": 1, "pricePaise": 10_000, "label": "Weekly plan"},
    "monthly": {"weeks": 4, "pricePaise": 20_000, "label": "Monthly plan"},
}

# Values a buyer may bring from a body composition (BCA) report: (minimum, maximum, label).
BCA_FIELDS = {
    "weightKg": (30, 250, "weight"),
    "bodyFatPercent": (3, 65, "body fat %"),
    "fatMassKg": (1, 160, "fat mass"),
    "skeletalMuscleKg": (5, 80, "skeletal muscle"),
    "muscleMassKg": (15, 130, "muscle mass"),
    "fatFreeMassKg": (20, 160, "fat-free mass"),
    "visceralFatGrade": (1, 30, "visceral fat grade"),
    "bmrKcal": (800, 3500, "BMR"),
    "proteinKg": (2, 30, "protein mass"),
    "waterKg": (10, 100, "body water"),
    "boneMassKg": (1, 8, "bone mass"),
    "subcutaneousFatPercent": (2, 60, "subcutaneous fat %"),
    "bodyAge": (10, 100, "body age"),
    "bodyScore": (20, 130, "body score"),
    "waistHipRatio": (0.5, 1.5, "waist-hip ratio"),
    "recommendedWeightKg": (30, 200, "recommended weight"),
}
BCA_DATE = re.compile(r"^20\d\d-\d\d-\d\d$")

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
# Vegetarian dishes named after keema (mince): soya, paneer, tofu or vegetable "keema".
VEG_KEEMA = r"\b(soya|soy|paneer|tofu|veg|vegetable|mixed veg|chana|rajma)[ -](keema|kheema)\b"
EGG_KEEMA = r"\b(egg|anda|ande)[ -](keema|kheema)\b"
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


def clean_bca(value: object) -> tuple[dict[str, object] | None, str | None]:
    """Check BCA report values; return (clean values, problem). Fat-free mass is derived when missing."""
    if value in (None, {}):
        return None, None
    if not isinstance(value, Mapping):
        return None, "Body composition values are invalid"
    unknown = set(value) - set(BCA_FIELDS) - {"measuredOn"}
    if unknown:
        return None, "Body composition values are invalid"
    clean: dict[str, object] = {}
    for key, (minimum, maximum, label) in BCA_FIELDS.items():
        raw = value.get(key)
        if raw in (None, ""):
            continue
        try:
            number = float(raw)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None, f"Check the {label} from your report"
        if isinstance(raw, bool) or number != number or not minimum <= number <= maximum:
            return None, f"Check the {label} from your report"
        clean[key] = round(number, 2 if key == "waistHipRatio" else 1)
    measured = value.get("measuredOn")
    if measured not in (None, ""):
        if not isinstance(measured, str) or not BCA_DATE.fullmatch(measured):
            return None, "Check the report date"
        clean["measuredOn"] = measured
    weight = clean.get("weightKg")
    if weight is None or ("bodyFatPercent" not in clean and "fatMassKg" not in clean):
        return None, "The report needs at least your weight and body fat"
    if "bodyFatPercent" not in clean:
        clean["bodyFatPercent"] = round(float(clean["fatMassKg"]) / float(weight) * 100, 1)  # type: ignore[arg-type]
    if "fatMassKg" not in clean:
        clean["fatMassKg"] = round(float(weight) * float(clean["bodyFatPercent"]) / 100, 1)  # type: ignore[arg-type]
    if abs(float(clean["fatMassKg"]) / float(weight) * 100 - float(clean["bodyFatPercent"])) > 3:  # type: ignore[arg-type]
        return None, "Fat mass and body fat % on the report do not match"
    if "fatFreeMassKg" not in clean:
        clean["fatFreeMassKg"] = round(float(weight) - float(clean["fatMassKg"]), 1)  # type: ignore[arg-type]
    for key in ("skeletalMuscleKg", "muscleMassKg", "fatFreeMassKg"):
        if key in clean and float(clean[key]) >= float(weight):  # type: ignore[arg-type]
            return None, "Some report values are larger than your weight"
    return clean, None


def validate_input(payload: Mapping[str, object]) -> dict[str, object]:
    """Return a clean snapshot of the buyer's answers or raise DietInputError."""
    allowed = {
        "name", "phone", "age", "sex", "heightCm", "weightKg", "activity", "goal", "targetWeightKg",
        "dietType", "allergies", "avoidFoods", "mealsPerDay", "budget", "cuisine", "trainingTime",
        "health", "consent", "website", "planKind", "bca", "gym",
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
    gym = payload.get("gym", "gravity")
    if gym not in GYMS:
        errors["gym"] = "Unknown gym"
        gym = "gravity"
    plan_kind = payload.get("planKind", "weekly")
    if plan_kind not in PLAN_KINDS:
        errors["planKind"] = "Choose the weekly or the monthly plan"
        plan_kind = "weekly"
    bca, bca_problem = clean_bca(payload.get("bca"))
    if bca_problem:
        errors["bca"] = bca_problem
    elif bca is not None and weight and abs(float(bca["weightKg"]) - weight) > 5:  # type: ignore[arg-type]
        errors["weightKg"] = "Your weight differs from your BCA report by more than 5 kg"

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
        "planKind": plan_kind,
        "bca": bca,
        "gym": gym,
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


# Body fat bands used to size the calorie deficit and to describe the report.
BODY_FAT_BANDS = {
    "male": ((15, "lean"), (20, "healthy"), (25, "above ideal"), (999, "high")),
    "female": ((22, "lean"), (28, "healthy"), (32, "above ideal"), (999, "high")),
    "unspecified": ((18, "lean"), (24, "healthy"), (29, "above ideal"), (999, "high")),
}
HEALTHY_BODY_FAT = {"male": 18.0, "female": 26.0, "unspecified": 22.0}
WEEKLY_CHANGE_KG = {"fat_loss": -0.5, "muscle_gain": 0.25, "maintenance": 0.0, "general_fitness": 0.0}


def body_fat_band(sex: str, percent: float) -> str:
    for limit, label in BODY_FAT_BANDS.get(sex, BODY_FAT_BANDS["unspecified"]):
        if percent < limit:
            return label
    return "high"


def _daily_targets(snapshot: Mapping[str, object], weight: float, bca: Mapping[str, object] | None) -> dict[str, object]:
    height = float(snapshot["heightCm"])  # type: ignore[arg-type]
    age = int(snapshot["age"])  # type: ignore[arg-type]
    sex = str(snapshot["sex"])
    goal = str(snapshot["goal"])
    offset = {"male": 5, "female": -161}.get(sex, -78)
    lean = float(bca["fatFreeMassKg"]) if bca else None  # type: ignore[index, arg-type]
    if lean is not None:
        # Katch-McArdle uses measured lean mass, which is more accurate than height and weight alone.
        bmr = 370 + 21.6 * lean
        method = "Katch-McArdle (from your BCA lean mass)"
    else:
        bmr = 10 * weight + 6.25 * height - 5 * age + offset
        method = "Mifflin-St Jeor"
    tdee = bmr * ACTIVITY_FACTORS[str(snapshot["activity"])]
    floor = {"male": 1500, "female": 1200}.get(sex, 1350)
    band = body_fat_band(sex, float(bca["bodyFatPercent"])) if bca else None  # type: ignore[index, arg-type]
    if goal == "fat_loss":
        factor = {"high": 0.75, "above ideal": 0.8, "healthy": 0.82, "lean": 0.85}.get(band or "", 0.8)
        calories = max(tdee * factor, bmr, floor)
        adjustment = f"about {round((1 - factor) * 100)}% below maintenance"
    elif goal == "muscle_gain" and band == "high":
        calories = max(tdee, floor)
        adjustment = "at maintenance, to build muscle while body fat comes down"
    elif goal == "muscle_gain":
        calories = tdee * 1.1
        adjustment = "about 10% above maintenance"
    else:
        calories = max(tdee, floor)
        adjustment = "at maintenance"
    calories = _round_to(calories, 50)
    height_m = height / 100
    if lean is not None:
        per_lean = {"fat_loss": 2.2, "muscle_gain": 2.2, "maintenance": 1.8, "general_fitness": 1.6}[goal]
        protein = min(per_lean * lean, 2.0 * weight)
    else:
        reference_weight = min(weight, 25 * height_m * height_m) if weight / (height_m * height_m) > 30 else weight
        protein_per_kg = {"fat_loss": 1.8, "muscle_gain": 1.8, "maintenance": 1.4, "general_fitness": 1.2}[goal]
        protein = min(protein_per_kg * reference_weight, 2.0 * reference_weight)
    visceral_high = bool(bca and float(bca.get("visceralFatGrade") or 0) >= 10)  # type: ignore[arg-type]
    fat = calories * 0.25 / 9
    carbs = max(0.0, (calories - protein * 4 - fat * 9) / 4)
    water = min(4.5, max(2.0, weight * 0.035))
    fibre = calories / 1000 * 14 + (5 if visceral_high else 0)
    return {
        "method": method,
        "bmi": round(weight / (height_m * height_m), 1),
        "bmr": int(round(bmr)),
        "maintenanceCalories": int(round(tdee)),
        "calories": calories,
        "adjustment": adjustment,
        "proteinG": int(round(protein)),
        "carbsG": int(round(carbs)),
        "fatG": int(round(fat)),
        "fibreG": int(round(fibre)),
        "waterLitres": round(water, 1),
    }


def _analysis(snapshot: Mapping[str, object], bca: Mapping[str, object] | None) -> dict[str, object]:
    """Plain numbers the plan page and PDF explain to the buyer. Deterministic, never from the AI."""
    weight = float(snapshot["weightKg"])  # type: ignore[arg-type]
    sex = str(snapshot["sex"])
    goal = str(snapshot["goal"])
    value = bmi(snapshot)
    bmi_band = "below healthy" if value < 18.5 else "healthy" if value < 23 else "above healthy" if value < 27.5 else "high"
    result: dict[str, object] = {
        "bmi": round(value, 1),
        "bmiBand": bmi_band,
        "weeklyChangeKg": WEEKLY_CHANGE_KG[goal],
        "targetWeightKg": snapshot.get("targetWeightKg"),
        "hasBca": bca is not None,
    }
    target = snapshot.get("targetWeightKg")
    rate = abs(WEEKLY_CHANGE_KG[goal])
    if target is not None and rate:
        result["weeksToTarget"] = int(-(-abs(weight - float(target)) // rate))  # type: ignore[arg-type]
    if bca:
        percent = float(bca["bodyFatPercent"])  # type: ignore[arg-type]
        lean = float(bca["fatFreeMassKg"])  # type: ignore[arg-type]
        healthy = HEALTHY_BODY_FAT.get(sex, 22.0)
        result.update({
            "bodyFatPercent": percent,
            "bodyFatBand": body_fat_band(sex, percent),
            "fatMassKg": bca["fatMassKg"],
            "fatFreeMassKg": lean,
            "skeletalMuscleKg": bca.get("skeletalMuscleKg"),
            "visceralFatGrade": bca.get("visceralFatGrade"),
            "visceralFatHigh": bool(float(bca.get("visceralFatGrade") or 0) >= 10),  # type: ignore[arg-type]
            "machineBmrKcal": bca.get("bmrKcal"),
            "bodyAge": bca.get("bodyAge"),
            "measuredOn": bca.get("measuredOn"),
            "healthyBodyFatPercent": healthy,
            # Fat to lose to reach a healthy body fat while keeping today's lean mass.
            "fatToLoseKg": round(max(0.0, weight - lean / (1 - healthy / 100)), 1),
        })
    return result


def compute_targets(snapshot: Mapping[str, object]) -> dict[str, object]:
    """Daily targets for week 1, an analysis block, and per-week targets for longer plans.

    Without a BCA report the Mifflin-St Jeor equation is used; with one, lean mass sets the
    BMR (Katch-McArdle), protein and the size of the deficit. Weeks 3 and 4 of a monthly plan
    are recalculated for the weight expected by then, so the plan keeps pace with progress.
    """
    weight = float(snapshot["weightKg"])  # type: ignore[arg-type]
    bca = snapshot.get("bca") if isinstance(snapshot.get("bca"), Mapping) else None
    weeks_total = int(PLAN_KINDS[str(snapshot.get("planKind") or "weekly")]["weeks"])  # type: ignore[arg-type]
    base = _daily_targets(snapshot, weight, bca)  # type: ignore[arg-type]
    change = WEEKLY_CHANGE_KG[str(snapshot["goal"])]
    weeks = []
    for week in range(1, weeks_total + 1):
        if week <= 2 or not change:
            targets = base
            projected = weight
        else:
            projected = round(weight + change * 2, 1)
            adjusted = dict(bca) if bca else None
            if adjusted:
                lean = float(adjusted["fatFreeMassKg"])  # type: ignore[arg-type]
                if change > 0:
                    lean += change * 2 * 0.5  # about half of a lean gain is muscle
                adjusted["fatFreeMassKg"] = round(lean, 1)
            targets = _daily_targets(snapshot, projected, adjusted)
        weeks.append({
            "week": week,
            "projectedWeightKg": projected,
            **{key: targets[key] for key in ("calories", "proteinG", "carbsG", "fatG", "fibreG", "waterLitres")},
        })
    return {**base, "planKind": str(snapshot.get("planKind") or "weekly"), "weeks": weeks, "analysis": _analysis(snapshot, bca)}  # type: ignore[arg-type]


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
    if diet_type in {"vegetarian", "eggetarian", "vegan", "jain"}:
        lowered = re.sub(VEG_KEEMA, " ", lowered)
    if diet_type == "eggetarian":
        lowered = re.sub(EGG_KEEMA, " ", lowered)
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


GROCERY_CATEGORIES = ("Grains and millets", "Pulses and legumes", "Dairy and eggs", "Meat and fish", "Vegetables", "Fruit", "Nuts and seeds", "Oils and spices", "Other")


def _option(raw: object) -> dict[str, object] | None:
    if not isinstance(raw, Mapping):
        return None
    items = []
    for item in (raw.get("items") or [])[:8]:
        if isinstance(item, Mapping):
            food = _text(item.get("food"), 80)
            quantity = _text(item.get("quantity"), 40)
            if food and quantity:
                items.append({"food": food, "quantity": quantity})
    kcal = _whole(raw.get("approx_kcal"))
    protein = _whole(raw.get("approx_protein_g"))
    # The AI sometimes labels dishes itself ("A: Poha"); the page already shows Option A/B.
    title = re.sub(r"^(option\s*)?[AB]\s*[:.)-]\s*", "", _text(raw.get("title"), 80), flags=re.IGNORECASE)
    if not title or not items or kcal is None or protein is None or not 0 < kcal < 2000 or not 0 <= protein < 150:
        return None
    return {"title": title, "items": items, "kcal": kcal, "proteinG": protein}


def _strings(raw: object, count: int, limit: int) -> list[str]:
    return [_text(value, limit) for value in (raw or [])[:count] if _text(value, limit)] if isinstance(raw, list) else []  # type: ignore[union-attr]


def validate_week(
    raw: object, snapshot: Mapping[str, object], week_targets: Mapping[str, object], *, week: int, with_guides: bool
) -> dict[str, object]:
    """Check one week from the AI against the schema, the diet rules and that week's calorie target.

    Every meal has two complete options; option A sets the day total and option B must stay close
    to it, so either choice keeps the day on target. The first week also carries the plan-wide
    guides (swaps, hydration, eating out, notes).
    """
    issues: list[str] = []
    if not isinstance(raw, Mapping):
        raise PlanValidationError(["Plan is not an object"])
    terms = forbidden_terms(snapshot)
    diet_type = str(snapshot["dietType"])
    required = REQUIRED_SLOTS[int(snapshot["mealsPerDay"])]  # type: ignore[arg-type]
    target_kcal = int(week_targets["calories"])  # type: ignore[arg-type]
    target_protein = int(week_targets["proteinG"])  # type: ignore[arg-type]
    days_raw = raw.get("days")
    if not isinstance(days_raw, list) or len(days_raw) != 7:
        raise PlanValidationError(["The week must contain exactly 7 days"])
    days = []
    for index, day in enumerate(days_raw, start=1):
        if not isinstance(day, Mapping) or not isinstance(day.get("meals"), list):
            issues.append(f"Day {index} has no meals")
            continue
        meals = []
        slots_seen: list[str] = []
        for meal in day["meals"][:8]:
            if not isinstance(meal, Mapping):
                issues.append(f"Day {index} has an invalid meal")
                continue
            slot = meal.get("slot")
            if slot not in SLOTS or slot in slots_seen:
                issues.append(f"Day {index} has an invalid or repeated meal slot")
                continue
            slots_seen.append(str(slot))
            label = f"Day {index} {SLOT_LABELS[str(slot)]}"
            raw_options = meal.get("options")
            options = [_option(option) for option in raw_options[:2]] if isinstance(raw_options, list) else []
            if len(options) != 2 or any(option is None for option in options):
                issues.append(f"{label} needs two complete options")
                continue
            first, second = options[0], options[1]
            assert first is not None and second is not None
            if not 0.8 * int(first["kcal"]) <= int(second["kcal"]) <= 1.2 * int(first["kcal"]):  # type: ignore[arg-type]
                issues.append(f"{label} option B ({second['kcal']} kcal) is not within 20% of option A ({first['kcal']} kcal)")
            if first["title"].casefold() == second["title"].casefold():  # type: ignore[union-attr]
                issues.append(f"{label} option B must be a different dish")
            text = " ".join(
                [str(option["title"]) + " " + " ".join(f"{item['food']} {item['quantity']}" for item in option["items"]) for option in (first, second)]  # type: ignore[union-attr]
            )
            hits = find_forbidden(text, terms, diet_type)
            if hits:
                issues.append(f"{label} contains excluded food: {', '.join(hits[:3])}")
            meals.append({"slot": slot, "options": [first, second]})
        missing = [SLOT_LABELS[slot] for slot in required if slot not in slots_seen]
        if missing:
            issues.append(f"Day {index} is missing {', '.join(missing)}")
        meals.sort(key=lambda item: _slot_order(str(item["slot"])))
        total = sum(int(meal["options"][0]["kcal"]) for meal in meals)  # type: ignore[index]
        if meals and not 0.85 * target_kcal <= total <= 1.15 * target_kcal:
            issues.append(f"Day {index} totals {total} kcal against a {target_kcal} kcal target")
        protein = sum(int(meal["options"][0]["proteinG"]) for meal in meals)  # type: ignore[index]
        if meals and protein < 0.85 * target_protein:
            issues.append(f"Day {index} has {protein} g protein against a {target_protein} g target; add protein-rich foods")
        cost = _whole(day.get("approx_cost_inr"))
        days.append({
            "day": f"Day {index}",
            "meals": meals,
            "totalKcal": total,
            "totalProteinG": sum(int(meal["options"][0]["proteinG"]) for meal in meals),  # type: ignore[index]
            "approxCostInr": cost if cost is not None and 0 < cost < 5000 else None,
        })
    grocery = []
    for group in (raw.get("grocery_list") or [])[:12] if isinstance(raw.get("grocery_list"), list) else []:
        if not isinstance(group, Mapping):
            continue
        category = _text(group.get("category"), 40)
        items = []
        for item in (group.get("items") or [])[:20] if isinstance(group.get("items"), list) else []:
            if isinstance(item, Mapping):
                name = _text(item.get("item"), 60)
                quantity = _text(item.get("quantity"), 40)
                if name and quantity:
                    items.append({"item": name, "quantity": quantity})
        if category and items:
            grocery.append({"category": category, "items": items})
    if not grocery:
        issues.append("The week's grocery list is missing")
    elif find_forbidden(" ".join(item["item"] for group in grocery for item in group["items"]), terms, diet_type):  # type: ignore[union-attr]
        issues.append("The grocery list contains an excluded food")
    prep = [tip for tip in _strings(raw.get("prep_tips"), 6, 200) if not find_forbidden(tip, terms, diet_type)]
    theme = _text(raw.get("theme"), 160)
    if not theme:
        issues.append("The week theme is missing")
    result: dict[str, object] = {
        "week": week,
        "theme": theme,
        "targets": {key: week_targets[key] for key in ("calories", "proteinG", "carbsG", "fatG", "fibreG", "waterLitres")},
        "days": days,
        "groceryList": grocery,
        "prepTips": prep,
        "approxWeekCostInr": sum(int(day["approxCostInr"] or 0) for day in days) or None,  # type: ignore[arg-type]
    }
    if with_guides:
        # Tips are advice, not meals: one that names an excluded food (even to say the plan avoids it)
        # is dropped rather than failing a week whose meals are all fine.
        def clean(values: list[str]) -> list[str]:
            return [value for value in values if not find_forbidden(value, terms, diet_type)]

        substitutions = []
        for entry in (raw.get("substitutions") or [])[:12] if isinstance(raw.get("substitutions"), list) else []:
            if isinstance(entry, Mapping):
                instead = _text(entry.get("instead_of"), 60)
                use = _text(entry.get("use"), 100)
                if instead and use and not find_forbidden(f"{instead} {use}", terms, diet_type):
                    substitutions.append({"insteadOf": instead, "use": use})
        summary = _text(raw.get("summary"), 500)
        if summary and find_forbidden(summary, terms, diet_type):
            issues.append("The summary mentions an excluded food")
        guides = {
            "summary": summary,
            "substitutions": substitutions,
            "hydrationTips": clean(_strings(raw.get("hydration_tips"), 6, 160)),
            "eatingOut": clean(_strings(raw.get("eating_out_tips"), 6, 200)),
            "notes": clean(_strings(raw.get("notes"), 6, 200)),
        }
        if not guides["summary"]:
            issues.append("Plan summary is missing")
        if len(guides["eatingOut"]) < 2:  # type: ignore[arg-type]
            issues.append("Add at least two eating-out tips that do not name excluded foods")
        result["guides"] = guides
    if issues:
        raise PlanValidationError(issues)
    return result


def assemble_plan(kind: str, weeks: list[Mapping[str, object]]) -> dict[str, object]:
    """Join checked weeks into the stored plan; plan-wide guides come from week 1."""
    guides = dict(weeks[0].get("guides") or {}) if weeks else {}
    return {
        "version": 2,
        "kind": kind,
        "summary": guides.get("summary", ""),
        "weeks": [{key: value for key, value in week.items() if key != "guides"} for week in weeks],
        "substitutions": guides.get("substitutions", []),
        "hydrationTips": guides.get("hydrationTips", []),
        "eatingOut": guides.get("eatingOut", []),
        "notes": guides.get("notes", []),
    }


def normalize_plan(plan: Mapping[str, object]) -> dict[str, object]:
    """Return any stored plan in the version 2 shape; plans sold before options existed get one option per meal."""
    if plan.get("version") == 2:
        return dict(plan)
    days = []
    for day in plan.get("days") or []:  # type: ignore[union-attr]
        meals = []
        for meal in day.get("meals") or []:
            option = {"title": meal.get("title", ""), "items": meal.get("items", []), "kcal": meal.get("kcal", 0), "proteinG": meal.get("proteinG", 0)}
            meals.append({"slot": meal.get("slot"), "options": [option], **({"swap": meal["swap"]} if meal.get("swap") else {})})
        days.append({**day, "meals": meals})
    return {
        "version": 2,
        "kind": "weekly",
        "summary": plan.get("summary", ""),
        "weeks": [{"week": 1, "theme": "", "targets": None, "days": days, "groceryList": [], "prepTips": [], "approxWeekCostInr": None}],
        "substitutions": plan.get("substitutions", []),
        "hydrationTips": plan.get("hydrationTips", []),
        "eatingOut": [],
        "notes": plan.get("notes", []),
    }


def _slot_order(slot: str) -> int:
    order = ("breakfast", "mid_morning", "pre_workout", "lunch", "evening_snack", "post_workout", "dinner")
    return order.index(slot) if slot in order else len(order)
