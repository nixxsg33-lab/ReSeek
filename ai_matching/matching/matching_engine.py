
import re

from ai_matching.matching.similarity import cosine_similarity
from ai_matching.matching.location_matcher import compare_locations
from ai_matching.matching.date_matcher import date_context
from ai_matching.matching.attributes import compare_attributes
from reports.item_names import event_dates_compatible, item_types_match


WEIGHTS = {
    'image': 0.40,
    'text': 0.40,
    'location': 0.20,
}

MIN_SIGNALS = 2
MIN_MATCH_SCORE = 0.55

# Item type conflicts are a strong warning, but not an automatic rejection.
ITEM_TYPE_CONFLICT_PENALTY = 0.65


def _normalized_serial(value):
    return re.sub(r'[^a-z0-9]', '', (value or '').casefold())


def compare_report_data(
    lost,
    found,
    lost_text_vector=None,
    found_text_vector=None,
    lost_image_vectors=None,
    found_image_vectors=None
):
    if lost.kind != 'lost' or found.kind != 'found':
        raise ValueError(
            'The engine expects one Lost report and one Found report.'
        )

    if not item_types_match(lost, found):
        return {
            'final_score': 0.0,
            'percentage': 0.0,
            'individual_scores': {},
            'matched_details': [],
            'conflicting_details': [],
            'missing_details': [],
            'warnings': ['Item types or names identify different items.'],
            'status': 'item_type_mismatch',
            'score_note': (
                'Similarity score is a ranking signal, '
                'not a probability or proof of identity.'
            ),
        }

    if not event_dates_compatible(lost, found):
        return {
            'final_score': 0.0,
            'percentage': 0.0,
            'individual_scores': {},
            'matched_details': [],
            'conflicting_details': [],
            'missing_details': [],
            'warnings': ['The found date is more than one day before the lost date.'],
            'status': 'event_date_mismatch',
            'score_note': (
                'Similarity score is a ranking signal, '
                'not a probability or proof of identity.'
            ),
        }

    lost_serial = _normalized_serial(lost.serial_number)
    found_serial = _normalized_serial(found.serial_number)
    same_serial = bool(lost_serial and found_serial and lost_serial == found_serial)
    different_serials = bool(
        lost_serial and found_serial and lost_serial != found_serial
    )

    scores = {}
    matched = []
    conflicts = []
    missing = []
    warnings = []

    # 1. Text similarity
    if lost_text_vector is not None and found_text_vector is not None:
        scores['text'] = max(
            0.0,
            cosine_similarity(lost_text_vector, found_text_vector)
        )
    else:
        missing.append('Text embedding comparison unavailable')

    # 2. Image similarity
    li = lost_image_vectors or []
    fi = found_image_vectors or []

    if li and fi:
        scores['image'] = max(
            max(0.0, cosine_similarity(a, b))
            for a in li
            for b in fi
        )
    else:
        missing.append('Image comparison unavailable')

    # 3. Location similarity
    location = compare_locations(
        lost.location_data,
        found.location_data
    )

    if location['score'] is not None:
        scores['location'] = location['score']

        matched.extend(
            f'Location: {x}'
            for x in location['matched']
        )

        conflicts.extend(
            f'Location differs: {x}'
            for x in location['conflicts']
        )

        missing.extend(
            f'Location missing: {x}'
            for x in location['missing']
        )
    else:
        missing.append('Location comparison unavailable')

    # 4. Structured attribute comparison
    attr_match, attr_conflicts, attr_missing = compare_attributes(
        lost,
        found
    )

    matched.extend(attr_match)
    conflicts.extend(attr_conflicts)
    missing.extend(attr_missing)

    # 5. Calculate weighted similarity
    available_weight = sum(
        WEIGHTS[key]
        for key in scores
    )

    if available_weight:
        final_score = sum(
            scores[key] * WEIGHTS[key]
            for key in scores
        ) / available_weight
    else:
        final_score = 0.0

    # 6. Apply structured type and serial-number evidence.
    item_type_conflict = any(
        'item type:' in conflict.lower()
        for conflict in attr_conflicts
    )

    if item_type_conflict:
        final_score *= ITEM_TYPE_CONFLICT_PENALTY

        warnings.append(
            'Item types conflict. The similarity score '
            'has been reduced; verify the reports carefully.'
        )

    if same_serial:
        final_score = max(final_score, 0.95)
    elif different_serials:
        final_score *= 0.5

    # 7. Event date is contextual after the eligibility cutoff.
    date_info = date_context(
        lost.event_date,
        found.event_date
    )

    if date_info['warning']:
        warnings.append(date_info['warning'])

    if date_info['difference_days'] is not None:
        warnings.append(
            f'Event dates differ by '
            f'{date_info["difference_days"]} day(s). '
            'Date is contextual only and does not affect the score.'
        )

    # 8. Decide whether this is a potential match
    semantic_signals = [
        key for key in ('text', 'image')
        if key in scores
    ]

    enough_signals = (
        same_serial
        or (
            len(scores) >= MIN_SIGNALS
            and len(semantic_signals) >= 1
        )
    )

    status = (
        'potential_match'
        if enough_signals and final_score >= MIN_MATCH_SCORE
        else 'insufficient_information'
    )

    if conflicts and not item_type_conflict:
        warnings.append(
            'Some report details conflict. '
            'Users should verify privately.'
        )

    return {
        'final_score': round(final_score, 4),
        'percentage': round(final_score * 100, 2),
        'individual_scores': {
            key: round(value, 4)
            for key, value in scores.items()
        },
        'matched_details': matched,
        'conflicting_details': conflicts,
        'missing_details': missing,
        'warnings': warnings,
        'status': status,
        'score_note': (
            'Similarity score is a ranking signal, '
            'not a probability or proof of identity.'
        )
    }

