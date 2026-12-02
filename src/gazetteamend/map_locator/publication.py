from collections import Counter, defaultdict
from heapq import heappop, heappush
from .contracts import outlet

def select_representatives(frame, versions):
    control = outlet(frame,versions)
    is_mandatory = control.fields.get('mandatory_group')
    priority = []
    for alternative in tuple(frame.located_figures.values()):
        if alternative.score >= control.min_score:
            first = bool(is_mandatory and alternative.group != is_mandatory)
            heappush(priority, (first,operational_priority(alternative,frame),alternative.ref))
        else:
            frame.reject(alternative.ref,'below_evidence_floor')
    picked = []
    counts = defaultdict(int)
    while priority and len(picked) < frame.demand.limit:
        _, _, ref = heappop(priority)
        row = frame.located_figures[ref]
        if counts[row.group] == control.group_cap:
            frame.reject(ref,'publication_group_limit')
            continue
        result = result_record(row,frame)
        if validate_proof(result,frame):
            picked.append(result)
            counts[row.group] += 1
        else:
            frame.reject(ref,'publication_evidence_missing')
    required = control.fields.get('minimum_choices') or 0
    if len(picked) < required or (is_mandatory and counts[is_mandatory]==0):
        frame.shelf_exclusions['coverage_below_publication_minimum'] += 1
    return finalize(frame,control,picked)


def operational_priority(option, frame):
    at = frame.demand.at
    request = frame.demand.folio_details
    return (abs(at - option.folio_details.get('edition_stamp', 0)), -option.score, option.ref)


def finalize(frame, proof, delivered):
    frame.shelf_links = delivered
    frame.shelf_trace['decision'] = 'locate-folio_ready' if delivered else 'locate-folio_no_action'
    frame.shelf_trace['publication'] = proof.ref
    attach_bundle(frame)
    publication_record(frame)


RESULT_KEYS = ('districts', 'folio', 'edition_stamp', 'itinerary', 'recall', 'criteria', 'source_trace')


def result_record(entry, frame):
    record = entry.deliver(RESULT_KEYS)
    record['shelf_locator'] = {'folio': entry.folio_details.get('folio'), 'figure': entry.ref, 'shelf_window': entry.folio_details.get('itinerary')}
    return record


KNOWN_CRITERIA = ('requested_scale', 'available_prints', 'walk_limit', 'queried_east_extent', 'minimum_geo_confidence', 'max_crossing_error', 'min_shoreline_span', 'min_source_sheets', 'max_revision_gap', 'requested_resolution', 'minimum_signed_links', 'requested_open_days', 'notice_lookback', 'max_retired_stock', 'max_display_delay', 'max_errata_pending', 'min_verified_plates', 'max_printing_offset', 'lookup_closeout')

def attach_bundle(frame):
    status = {'missing': [], 'applied': {}, 'active_release_profiles': len(frame.card_releases)}
    requested = [field for field in KNOWN_CRITERIA if field in frame.demand.folio_details]
    for field in requested:
        values = [item['criteria'][field] for item in frame.shelf_links if field in item.get('criteria', {})]
        if not values:
            status['missing'].append(field)
            continue
        readings = [proof['observed'] for proof in values]
        status['applied'][field] = {'stage': values[0]['stage'], 'min': min(readings), 'max': max(readings),
                                    'coverage': len(values), 'units': values[0]['units']}
    if requested:
        frame.shelf_trace['evidence'] = status


def validate_proof(packet, frame):
    locator = packet['shelf_locator']
    if locator['folio']:
        window = locator.get('shelf_window')
        if window and not window['start'] < window['finish'] <= window['deadline']:
            return False
        slug = f"{locator['folio']}/{locator['figure']}"
        packet['catalogue_mark'] = {'shelf_slug': slug, 'issuance': packet.get('edition_stamp'),
                                    'desk': frame.demand.scope}
    return True


from ..schema import checksum


def publication_record(frame):
    if not frame.shelf_links:
        return
    proof = [value['catalogue_mark'] for value in frame.shelf_links if 'catalogue_mark' in value]
    origin = {name: frame.card_releases[name] for name in ('placename_normalizer', 'map_cards', 'retraction_registry', 'map_locator') if name in frame.card_releases}
    packet = {'records': proof, 'catalogue': origin, 'scope': frame.demand.scope, 'time': frame.demand.at}
    if proof:
        frame.shelf_trace['map_locator_receipt'] = {'count': len(proof), 'digest': checksum(packet),
                                                         'versions': {key: value['version'] for key, value in origin.items()}}
