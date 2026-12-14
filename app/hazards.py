"""Special hazards inside an emergency report (a fallen power pole, a gas smell, a burst water main...).

The incident category says *what happened* (road accident, fire...). A hazard says *what else is dangerous at the
scene* and therefore which extra protection and which other city sector is needed. One report can carry several
hazards: "a car hit an electricity pole and it fell" is a road accident with an electrical hazard.

C1 detects hazards from the report text (keyword rules in Arabic and English, plus the AI model when it is on;
the AI can add hazards but never remove one found by the rules). C2 adds the matching secondary risks, C3 adds the
response actions, C5 adds the safety line to the public warning, and the citizen app shows the safety tips.

``sector`` is the city module that should act. ``contract`` is the Integration Pack V3.0 message we may send for
it, or None when the shared contract has no message for this hazard yet: then C3 reports the need to the platform
(agent_activity) and the app shows it, without inventing a message the partner team cannot read.
"""

from __future__ import annotations

import re

HAZARDS: dict[str, dict] = {
    "electrical": {
        "label": "Fallen power pole or live wires",
        "sector": "energy",
        "contract": "energy.isolation.request",   # only for a known facility (facility_id); line faults have no message
        "en": ["power line", "powerline", "power pole", "electric pole", "electricity pole", "utility pole", "light pole",
               "lamp post", "live wire", "wires down", "downed wire", "downed line", "fallen wire", "fallen cable",
               "electric cable", "sparks", "sparking", "electrocuted", "electrocution", "electric shock", "transformer", "high voltage",
               "electricity"],
        "ar": ["كهرب", "عمود", "اعمده", "اسلاك", "سلك", "كابل", "محول", "شرار", "صعق", "ضغط عالي", "تيار"],
        "risks": [
            ("Electrocution from fallen live wires", 0.7, "high", "Report mentions a damaged power pole or wires",
             "Keep everyone at least 10 m away; ask Energy to cut the line before crews touch the pole"),
            ("Power outage for nearby buildings", 0.6, "medium", "A damaged pole usually cuts the local line",
             "Check hospitals and vulnerable residents in the area"),
        ],
        "warning": ("ابتعدوا 10 أمتار على الأقل عن أعمدة الكهرباء والأسلاك الساقطة ولا تلمسوها.",
                    "Stay at least 10 m away from fallen power poles and wires and do not touch them."),
        "tips": ["Stay at least 10 m away from the fallen pole and any wires.",
                 "Do not touch the car or anyone in contact with a wire.",
                 "Treat every wire as live until the power company says it is off."],
        "crew_note": "Electrical hazard: wait for the line to be cut before touching the pole or wires.",
    },
    "gas_leak": {
        "label": "Gas leak",
        "sector": None,
        "contract": None,
        "en": ["gas leak", "smell of gas", "gas smell", "smells of gas", "gas cylinder", "propane", "leaking gas"],
        "ar": ["تسرب غاز", "رائحه غاز", "ريحه غاز", "جره غاز", "اسطوانه غاز", "غاز"],
        "risks": [("Gas ignition or explosion", 0.5, "high", "Report mentions gas",
                   "No flames or switches nearby; keep people away and ventilate if safe")],
        "warning": ("لا تشعلوا نارًا ولا تشغّلوا مفاتيح الكهرباء قرب المكان، وابتعدوا عنه.",
                    "Do not light flames or use electrical switches near the area, and keep away."),
        "tips": ["Do not light a flame, smoke or switch lights on or off.", "Leave the area and keep others away."],
        "crew_note": "Gas hazard: no ignition sources.",
    },
    "water_main": {
        "label": "Burst water main",
        "sector": "water",
        "contract": None,   # R20 only lets us ask for hydrant readings; there is no 'isolate this main' message
        "en": ["burst pipe", "pipe burst", "water main", "broken pipe", "water pipe", "pipe broke"],
        "ar": ["ماسوره", "مواسير", "خط مياه", "خط ميه", "خط المياه", "انفجار مياه", "تسرب مياه"],
        "risks": [("Flooding and damage to the road surface", 0.5, "medium", "Report mentions a broken water pipe",
                   "Ask Water to close the main; warn drivers")],
        "warning": ("تجنّبوا الطريق المغمور بالمياه، فقد يكون سطح الشارع متضررًا.",
                    "Avoid the flooded road; the road surface may be damaged."),
        "tips": ["Do not walk or drive through the water.", "Keep away from any wet electrical equipment."],
        "crew_note": "Water main damage: road surface may be weak.",
    },
    "structural": {
        "label": "Structural collapse",
        "sector": None,
        "contract": None,
        "en": ["collapse", "collapsed", "wall fell", "roof fell", "ceiling fell", "building fell", "cracks in the building"],
        "ar": ["انهيار", "انهار", "سقوط جدار", "سقط جدار", "سقط سقف", "سقوط سقف", "تشقق"],
        "risks": [("Further collapse of the damaged structure", 0.5, "high", "Report mentions a collapse",
                   "Keep people out of the building and away from walls")],
        "warning": ("ابتعدوا عن المبنى المتضرر ولا تدخلوه.", "Keep away from the damaged building and do not enter it."),
        "tips": ["Do not enter the damaged building.", "Keep away from walls and windows that could fall."],
        "crew_note": "Structural hazard: secure the building before entering.",
    },
    "fuel_spill": {
        "label": "Fuel spill",
        "sector": None,
        "contract": None,
        "en": ["fuel", "petrol", "diesel", "gasoline", "oil spill", "leaking oil"],
        "ar": ["بنزين", "سولار", "وقود", "ديزل", "تسرب زيت"],
        "risks": [("Fuel ignition at the scene", 0.4, "high", "Report mentions fuel", "No smoking or flames; fire crew on standby")],
        "warning": ("لا تدخّنوا ولا تشعلوا نارًا قرب مكان الحادث بسبب تسرّب الوقود.",
                    "Do not smoke or light flames near the scene because of the fuel spill."),
        "tips": ["Do not smoke or use flames near the spill.", "Keep away from the leaking vehicle."],
        "crew_note": "Fuel on the road: ignition risk.",
    },
    "road_blocked": {
        "label": "Road blocked",
        "sector": "transportation",
        "contract": "transportation.route.plan",  # routes for our crews; closures themselves are published by Transportation
        "en": ["road blocked", "blocking the road", "blocks the road", "blocked the road", "road closed", "fallen tree", "tree fell"],
        "ar": ["سد الطريق", "سكر الطريق", "سكر الشارع", "الطريق مغلق", "الشارع مغلق", "اغلق الطريق", "شجره"],
        "risks": [("Traffic backing up behind the blockage", 0.5, "medium", "Report says the road is blocked",
                   "Crews use an alternative route from Transportation")],
        "warning": ("الطريق مغلق، استخدموا طريقًا بديلًا.", "The road is blocked; use another route."),
        "tips": ["Use another route.", "Keep the remaining lane free for emergency vehicles."],
        "crew_note": "Road blocked: approach from the other side.",
    },
}

ALLOWED = set(HAZARDS)
_AR_NORM = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي", "ـ": None})
_TASHKEEL = re.compile(r"[ً-ْ]")


def normalize(text: str) -> str:
    return _TASHKEEL.sub("", (text or "").lower()).translate(_AR_NORM)


def _has(text: str, word: str, english: bool) -> bool:
    w = normalize(word)
    if english:  # whole words, so "gas" never matches "gasoline"
        return re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", text) is not None
    return w in text  # Arabic: stems such as "كهرب" cover كهرباء / كهربا / كهربائي


def detect(text: str) -> list[str]:
    """Keyword rules (always on). Returns hazard keys in a stable order."""
    t = normalize(text)
    return [key for key, h in HAZARDS.items()
            if any(_has(t, w, True) for w in h["en"]) or any(_has(t, w, False) for w in h["ar"])]


def clean(values, rule_hazards: list[str]) -> list[str]:
    """Hazards from the AI model are accepted only from the allowed list, and never remove rule hazards."""
    extra = [v for v in values if isinstance(v, str) and v in ALLOWED] if isinstance(values, list) else []
    return list(dict.fromkeys(rule_hazards + extra))


def risks_for(hazards: list[str]) -> list[dict]:
    return [{"risk": r, "likelihood": l, "impact": i, "evidence": e, "suggested_mitigation": m, "hazard": h}
            for h in hazards for r, l, i, e, m in HAZARDS[h]["risks"]]


def warning_lines(hazards: list[str]) -> tuple[str, str]:
    ar = " ".join(HAZARDS[h]["warning"][0] for h in hazards if h in HAZARDS)
    en = " ".join(HAZARDS[h]["warning"][1] for h in hazards if h in HAZARDS)
    return ar, en


def public(hazards: list[str]) -> list[dict]:
    """What the citizen app and admin panel show."""
    return [{"key": h, "label": HAZARDS[h]["label"], "sector": HAZARDS[h]["sector"], "tips": HAZARDS[h]["tips"]}
            for h in hazards if h in HAZARDS]
