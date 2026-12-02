from collections import defaultdict

from ..schema import instant
from ..schema import number
from .contracts import applicable


def evaluate_editions(frame, policies):
    settings = applicable(frame, policies)
    if not settings:
        return
    rule = settings[0]
    requested_at = instant(frame.demand.folio_details.get('as_of', frame.demand.at), 'as_of')
    reference_time = min(requested_at, frame.demand.at, rule.values['ceiling'])
    group_versions = defaultdict(list)
    for ref, entry in list(frame.located_figures.items()):
        issue = entry.folio_details.get(rule.values['field'])
        family = entry.folio_details.get('folio', '')
        if not family or type(issue) is not int or issue > reference_time:
            frame.reject(ref, 'map_edition')
        else:
            group_versions[family].append((issue, ref))
    for revisions in group_versions.values():
        latest = max(issue for issue, _ in revisions)
        for index, (issue, ref) in enumerate(sorted(revisions, key=lambda item: (-item[0], item[1]))):
            if index >= rule.values['tenure']:
                frame.reject(ref, 'map_edition')
                continue
            penalty = (latest - issue) / max(1, reference_time - issue)
            frame.located_figures[ref] = frame.located_figures[ref].vote('folio_currency', rule.weight * (1 - penalty),
                                                           edition_stamp=issue)




def check_source_sheets(record, minimum):
    measured = record.folio_details.get('source_sheets')
    if measured is None:
        return None
    minimum = number(minimum, 'min_source_sheets', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (2.0 + clearance)
    return 0.31 * ratio, {'units': '张', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_revision_gap(record, maximum):
    measured = record.folio_details.get('revision_gap')
    if measured is None:
        return None
    maximum = number(maximum, 'max_revision_gap', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (10.0 + clearance)
    return 0.35 * ratio, {'units': 'years', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_resolution_scale(record, target):
    measured = record.folio_details.get('resolution_scale')
    if measured is None:
        return None
    target = number(target, 'requested_resolution', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 20.0:
        return None
    ratio = 1 - gap / 20.0
    return 0.39 * ratio, {'units': 'ratio', 'observed': measured,
                               'request': target, 'constraint': 'near'}



def check_notarized_links(record, minimum):
    measured = record.folio_details.get('notarized_links')
    if measured is None:
        return None
    minimum = number(minimum, 'minimum_signed_links', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (2.0 + clearance)
    return 0.26 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}


def operational_constraints(frame):
    checks = (
        ('min_source_sheets', check_source_sheets, 'source_sheets'),
        ('max_revision_gap', check_revision_gap, 'revision_gap'),
        ('requested_resolution', check_resolution_scale, 'resolution_scale'),
        ('minimum_signed_links', check_notarized_links, 'notarized_links'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'folio_lineage'}
            credibility.append(weight)
        else:
            frame.located_figures[ref] = entry.vote('folio_lineage_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_editions(frame, policies)
