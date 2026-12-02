from collections import Counter, defaultdict
from math import log1p
import re

from ..schema import CatalogueFigure, active, instant, number, phrase, terms

class Shelf:
    def __init__(self, listings):
        self.listings = tuple(listings)

    @staticmethod
    def relevance(wanted, record, table):
        shelf_links = {term:value for term,value in table.items() if term in wanted}
        if not shelf_links:
            return 0., shelf_links
        count = len(shelf_links)
        left = len(wanted) - count
        right = len(table) - count
        denominator = count + .8 * left + .04 * right
        tversky = count / denominator
        anchors = sum(1 for term in shelf_links if term.isascii() and len(term)>2)
        relevance = tversky * (1 + max(shelf_links.values())) + min(.5, anchors / 5)
        return relevance * (.9 + record.quality/5), shelf_links

    def lexical(self, frame, eligible):
        wanted = set(frame.district_terms)
        refs = frame.indexed if frame.indexed is not None else eligible
        for ref in refs:
            record = eligible.get(ref)
            if not record:
                continue
            value, terms_found = self.relevance(wanted,record,record.token_weights())
            if terms_found:
                yield record, value, terms_found


def lexical_candidates(frame, rows):
    shelf = Shelf(rows)
    visible = {}
    for row in shelf.listings:
        if row.ref in frame.withdrawn or not active(row, frame.demand.at):
            continue
        if permitted(frame, row):
            visible[row.ref] = row
    scores = list(shelf.lexical(frame, visible))
    for row, weight, hits in scores:
        folio_details = row.folio_details | {'starts': row.starts, 'ends': row.ends, 'field': row.field,
                             'keywords': row.keywords, 'matched': sorted(hits)}
        frame.located_figures[row.ref] = CatalogueFigure(row.ref, row.label, row.group, folio_details).vote('lexical', weight)
    augment(frame, visible)
    operational_constraints(frame)


def permitted(frame, row):
    return True
RRF_OFFSET = 10
LEXICAL_WEIGHT = 1.3
DOMAIN_WEIGHT = 0.65
LINEAGE_WEIGHT = 0.5
DOMAIN_LABEL = 'district_boundaries'
LINEAGE_LABEL = 'errata_lineage'

def domain_lane(frame, inventory):
    # A shelf-mark lookup is exact and independent of whether a migration renamed the place.
    number = frame.demand.folio_details.get('folio_hint')
    if not isinstance(number, str) or not number.strip():
        return ()
    return tuple(ref for ref, entry in sorted(inventory.items()) if entry.folio_details.get('folio') == number)


def lineage_link_weight(a, b):
    # One-hop catalogue lineage between two图签：题名改了也能沿受控关键词/别名/图号找回。
    left, right = a.folio_details, b.folio_details
    weight = 0.0
    if left.get('folio') and left.get('folio') == right.get('folio'):
        weight += 2.0
    if left.get('location_code') and left.get('location_code') == right.get('location_code'):
        weight += 1.0
    weight += 0.5 * len(set(a.keywords) & set(b.keywords))
    weight += 1.5 * len(set(left.get('secondary_aliases', ())) & set(right.get('secondary_aliases', ())))
    trace_a = left.get('source_trace') if isinstance(left.get('source_trace'), dict) else None
    trace_b = right.get('source_trace') if isinstance(right.get('source_trace'), dict) else None
    if trace_a and trace_b and trace_a.get('batch') and trace_a.get('batch') == trace_b.get('batch'):
        weight += 2.0
    return weight


def lineage_lane(frame, visible, seeds):
    # 旧题名只召回一版时，从已召回的图签沿馆藏血缘扩展一跳，找回改了题名的勘误另一版。
    seed_set = set(seeds)
    scored = []
    for ref, record in visible.items():
        if ref in seed_set:
            continue
        best = 0.0
        for seed_ref in seed_set:
            seed = visible.get(seed_ref)
            if seed is None:
                continue
            best = max(best, lineage_link_weight(seed, record))
        if best > 0:
            scored.append((best, ref))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return tuple(ref for _, ref in scored[:20])


def ordered(scored):
    above_zero = (pair for pair in scored if pair[0] > 0)
    return tuple(ref for _, ref in sorted(above_zero, key=lambda pair: (-pair[0], pair[1]))[:120])


def reciprocal(lanes):
    sums = defaultdict(float)
    for weight, ranking in lanes:
        for position, ref in enumerate(dict.fromkeys(ranking), 1):
            sums[ref] += weight / (RRF_OFFSET + position)
    return dict(sums)


def augment(frame, visible):
    rank_based = tuple(item.ref for item in frame.ordered())
    policy_based = domain_lane(frame, visible)
    lineage_based = lineage_lane(frame, visible, set(rank_based) | set(policy_based))
    fused = reciprocal(((LEXICAL_WEIGHT, rank_based), (DOMAIN_WEIGHT, policy_based), (LINEAGE_WEIGHT, lineage_based)))
    for ref, normal in fused.items():
        previous = frame.located_figures.get(ref)
        listing = visible[ref]
        if previous is None:
            folio_details = listing.folio_details | {'starts': listing.starts, 'ends': listing.ends, 'field': listing.field,
                                     'keywords': listing.keywords, 'matched': []}
        else:
            folio_details = previous.folio_details
        methods = tuple(method for method, ordering in (('term', rank_based), (DOMAIN_LABEL, policy_based),
                                                        (LINEAGE_LABEL, lineage_based)) if ref in ordering)
        frame.located_figures[ref] = CatalogueFigure(ref, listing.label, listing.group, folio_details | {'recall': methods}).vote('rank_fusion', normal * RRF_OFFSET)
    frame.shelf_trace['recall'] = {'terms': len(rank_based), DOMAIN_LABEL: len(policy_based),
                                   LINEAGE_LABEL: len(lineage_based)}


def check_folio_ratio(record, target):
    measured = record.folio_details.get('folio_ratio')
    if measured is None:
        return None
    target = number(target, 'requested_scale', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 90.0:
        return None
    ratio = 1 - gap / 90.0
    return 0.32 * ratio, {'units': 'ratio', 'observed': measured,
                               'request': target, 'constraint': 'near'}



def check_print_count(record, minimum):
    measured = record.folio_details.get('print_count')
    if measured is None:
        return None
    minimum = number(minimum, 'available_prints', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (3.0 + clearance)
    return 0.32 * ratio, {'units': '册', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_shelf_walk(record, maximum):
    measured = record.folio_details.get('shelf_walk')
    if measured is None:
        return None
    maximum = number(maximum, 'walk_limit', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (8.0 + clearance)
    return 0.38 * ratio, {'units': 'm', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('requested_scale', check_folio_ratio, 'folio_ratio'),
        ('available_prints', check_print_count, 'print_count'),
        ('walk_limit', check_shelf_walk, 'shelf_walk'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'map_cards'}
            credibility.append(weight)
        else:
            frame.located_figures[ref] = entry.vote('map_cards_measurements', sum(credibility), criteria=explanations)
