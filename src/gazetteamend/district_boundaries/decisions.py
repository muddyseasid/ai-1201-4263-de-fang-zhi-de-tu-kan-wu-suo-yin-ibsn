from ..schema import phrase, strings, text
from ..schema import number
from .contracts import applicable


def evaluate_eligibility(frame, policies):
    settings = applicable(frame, policies)
    if not settings:
        return
    shelf_links = settings[0]
    for reference, entry in list(frame.located_figures.items()):
        offered = set(shelf_links.values['offers'])
        defaults = shelf_links.values['requires']
        requested = frame.demand.folio_details.get('district', defaults)
        if isinstance(requested, str):
            requested = (requested,)
        needed = set(strings(requested, 'district', lambda value, name: phrase(text(value, name))))
        supported = set(entry.folio_details.get('districts', ())) & offered
        absent = sorted(needed - supported)
        if absent:
            if supported or not shelf_links.values['unknown']:
                frame.reject(reference, 'district_mismatch')
                continue
            frame.shelf_exclusions['unverified_capability'] += 1
        points = len(needed & supported) / max(1, len(needed))
        frame.located_figures[reference] = entry.vote('district_match', points * shelf_links.weight,
                                              eligibility=sorted(needed & supported))




def check_east_extent(record, target):
    measured = record.folio_details.get('east_extent')
    if measured is None:
        return None
    target = number(target, 'queried_east_extent', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 4.0:
        return None
    ratio = 1 - gap / 4.0
    return 0.33 * ratio, {'units': 'km', 'observed': measured,
                               'request': target, 'constraint': 'near'}



def check_jurisdiction_score(record, minimum):
    measured = record.folio_details.get('jurisdiction_score')
    if measured is None:
        return None
    minimum = number(minimum, 'minimum_geo_confidence', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (25.0 + clearance)
    return 0.38 * ratio, {'units': 'percent', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_crossing_error(record, maximum):
    measured = record.folio_details.get('crossing_error')
    if measured is None:
        return None
    maximum = number(maximum, 'max_crossing_error', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (2.0 + clearance)
    return 0.27 * ratio, {'units': 'km', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_shoreline_span(record, minimum):
    measured = record.folio_details.get('shoreline_span')
    if measured is None:
        return None
    minimum = number(minimum, 'min_shoreline_span', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (6.0 + clearance)
    return 0.27 * ratio, {'units': 'km', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}


def operational_constraints(frame):
    checks = (
        ('queried_east_extent', check_east_extent, 'east_extent'),
        ('minimum_geo_confidence', check_jurisdiction_score, 'jurisdiction_score'),
        ('max_crossing_error', check_crossing_error, 'crossing_error'),
        ('min_shoreline_span', check_shoreline_span, 'shoreline_span'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'district_boundaries'}
            credibility.append(weight)
        else:
            frame.located_figures[ref] = entry.vote('district_boundaries_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_eligibility(frame, policies)
