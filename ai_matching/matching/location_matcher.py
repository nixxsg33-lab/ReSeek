import re
from difflib import SequenceMatcher

LOCATION_WEIGHTS = {'country': .05, 'state': .30, 'district': .25, 'city': .20, 'area': .12, 'landmark': .08}

def normalize(value):
    value = (value or '').lower().strip()
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s]', ' ', value))

def compare_field(a, b):
    a, b = normalize(a), normalize(b)
    if not a or not b:
        return None
    if a == b:
        return 1.0
    ratio = SequenceMatcher(None, a, b).ratio()
    return ratio if ratio >= .85 else 0.0

def compare_locations(a, b):
    scores, matched, conflicts, missing = {}, [], [], []
    for field, weight in LOCATION_WEIGHTS.items():
        score = compare_field(a.get(field), b.get(field))
        if score is None:
            missing.append(field)
            continue
        scores[field] = score
        if score >= .85:
            matched.append(field)
        elif score == 0:
            conflicts.append(field)
    weight_total = sum(LOCATION_WEIGHTS[k] for k in scores)
    overall = sum(scores[k] * LOCATION_WEIGHTS[k] for k in scores) / weight_total if weight_total else None
    return {'score': overall, 'field_scores': scores, 'matched': matched, 'conflicts': conflicts, 'missing': missing}
