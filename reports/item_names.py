import re
from datetime import timedelta


ITEM_NAME_SYNONYMS = {
    'mobile': 'phone',
    'purse': 'wallet',
    'chain': 'necklace',
}


def _singularize(word):
    if word.endswith('ies') and len(word) > 3:
        return word[:-3] + 'y'
    if word.endswith(('ches', 'shes', 'xes', 'zes', 'sses')):
        return word[:-2]
    if word.endswith('s') and len(word) > 3 and not word.endswith(('ss', 'us', 'is')):
        return word[:-1]
    return word


def normalize_item_name(value):
    words = re.findall(r'[^\W_]+', (value or '').casefold(), flags=re.UNICODE)
    return tuple(
        ITEM_NAME_SYNONYMS.get(_singularize(word), _singularize(word))
        for word in words
    )


def item_names_match(first, second):
    first_words = normalize_item_name(first)
    return bool(first_words) and first_words == normalize_item_name(second)


def item_types_match(first_report, second_report):
    first_type = str(
        getattr(first_report, 'item_type', getattr(first_report, 'category', ''))
        or ''
    ).strip().casefold()
    second_type = str(
        getattr(second_report, 'item_type', getattr(second_report, 'category', ''))
        or ''
    ).strip().casefold()

    if not first_type or not second_type or 'other' in (first_type, second_type):
        return item_names_match(first_report.item_name, second_report.item_name)
    return first_type == second_type


def event_dates_compatible(lost_report, found_report):
    lost_date = lost_report.event_date
    found_date = found_report.event_date
    if not lost_date or not found_date:
        return True
    return found_date >= lost_date - timedelta(days=1)


def reports_compatible(lost_report, found_report):
    return (
        item_types_match(lost_report, found_report)
        and event_dates_compatible(lost_report, found_report)
    )
