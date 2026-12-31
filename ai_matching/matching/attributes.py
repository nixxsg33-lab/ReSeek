def norm(value):
    return ' '.join((value or '').casefold().strip().split())

def compare_attributes(lost, found):
    matched, conflicts, missing = [], [], []
    for field, label in [('item_type', 'item type'), ('colour', 'colour'), ('brand', 'brand')]:
        a, b = norm(getattr(lost, field, '')), norm(getattr(found, field, ''))
        if not a or not b:
            missing.append(label)
        elif a == b:
            matched.append(label)
        elif field == 'item_type' and 'other' in (a, b):
            missing.append(label)
        else:
            conflicts.append(f'{label}: {getattr(lost, field)} vs {getattr(found, field)}')
    return matched, conflicts, missing
