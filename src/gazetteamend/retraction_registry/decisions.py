from ..schema import number
from .contracts import applicable


def evaluate_restrictions(frame, policies):
    effective = applicable(frame, policies)
    by_target = {}
    for notice in effective:
        by_target.setdefault(notice.values['target'], []).append(notice)
    for reference, candidate in list(frame.located_figures.items()):
        matches = [*by_target.get(reference, ()), *by_target.get('group:' + candidate.group, ())]
        if not matches:
            continue
        decision = min(matches, key=lambda p: (p.values['mode'] != 'deny', p.lane != frame.demand.scope,
                                                 -p.starts, p.ref))
        if decision.values['mode'] == 'deny':
            frame.reject(reference, 'folio_retracted')
            frame.shelf_trace.setdefault('operational_reasons', []).append(decision.values['why'])
        else:
            frame.located_figures[reference] = candidate.vote('shelf_released', decision.weight, release_notice=decision.ref)
    if 'operational_reasons' in frame.shelf_trace:
        frame.shelf_trace['operational_reasons'] = sorted(set(frame.shelf_trace['operational_reasons']))




def check_errata_pending(record, maximum):
    measured = record.folio_details.get('errata_pending')
    if measured is None:
        return None
    maximum = number(maximum, 'max_errata_pending', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (1.0 + clearance)
    return 0.4 * ratio, {'units': 'count', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_verified_plates(record, minimum):
    measured = record.folio_details.get('verified_plates')
    if measured is None:
        return None
    minimum = number(minimum, 'min_verified_plates', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (4.0 + clearance)
    return 0.29 * ratio, {'units': '张', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_printing_offset(record, maximum):
    measured = record.folio_details.get('printing_offset')
    if measured is None:
        return None
    maximum = number(maximum, 'max_printing_offset', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (4.0 + clearance)
    return 0.31 * ratio, {'units': 'mm', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_closeout_hours(record, maximum):
    measured = record.folio_details.get('closeout_hours')
    if measured is None:
        return None
    maximum = number(maximum, 'lookup_closeout', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (10.0 + clearance)
    return 0.27 * ratio, {'units': 'h', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('max_errata_pending', check_errata_pending, 'errata_pending'),
        ('min_verified_plates', check_verified_plates, 'verified_plates'),
        ('max_printing_offset', check_printing_offset, 'printing_offset'),
        ('lookup_closeout', check_closeout_hours, 'closeout_hours'),
    )
    filtered = [(field, evaluator, metric, frame.demand.folio_details[field]) for field, evaluator, metric in checks
                if field in frame.demand.folio_details]
    if not filtered:
        return
    for ref, entry in list(frame.located_figures.items()):
        explanations = dict(entry.folio_details.get('criteria', {}))
        credibility = []
        for field, verify, metric, value in filtered:
            admissible = verify(entry, value)
            if admissible is None:
                frame.reject(ref, metric + '_constraint')
                break
            weight, proof = admissible
            explanations[field] = proof | {'field': metric, 'stage': 'retraction_registry'}
            credibility.append(weight)
        else:
            frame.located_figures[ref] = entry.vote('retraction_registry_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_restrictions(frame, policies)
