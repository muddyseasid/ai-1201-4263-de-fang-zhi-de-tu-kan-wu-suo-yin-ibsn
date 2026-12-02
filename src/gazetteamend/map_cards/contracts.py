from collections import defaultdict
from dataclasses import dataclass
from math import log1p

from ..schema import ContractError, amount, extract_measurements, instant, integer, key, number, phrase, strings, temporal, terms, text


@dataclass(frozen=True, slots=True)
class FolioCard:
    ref: str
    label: str
    group: str
    field: str
    keywords: tuple[str, ...]
    starts: int
    ends: int | None
    quality: float
    folio_details: dict

    @classmethod
    def parse(cls, row):
        row = append_supplier_record(row)
        unexpected = row.keys() - {'ref', 'label', 'group', 'field', 'keywords', 'starts', 'ends', 'quality'} - ROW_FIELDS.keys()
        if unexpected:
            raise ContractError('unknown_listing_field', min(unexpected))
        starts, ends = temporal(row)
        label = text(row.get('label'), 'label', 160)
        field = text(row.get('field', label), 'field', 700)
        keywords = strings(row.get('keywords', []), 'keywords', lambda v, n: phrase(text(v, n)))
        folio_details = {name: check(row[name], name) for name, check in ROW_FIELDS.items() if name in row}
        folio_details.update(extract_measurements(row))
        missing = REQUIRED - folio_details.keys()
        if missing:
            raise ContractError('missing_listing_field', min(missing))
        return cls(key(row.get('ref'), 'ref'), label, key(row.get('group'), 'group'), field, keywords,
                   starts, ends, number(row.get('quality', .5), 'quality', 0, 1), folio_details)

    def dump(self):
        return dict(ref=self.ref, label=self.label, group=self.group, field=self.field, keywords=list(self.keywords),
                    starts=self.starts, ends=self.ends, quality=self.quality, **self.folio_details)

    def token_weights(self):
        exact = terms(self.label)
        alias = {token for field in self.keywords for token in terms(field)}
        notes = set(terms(self.field))
        weighted = {token: .35 for token in notes}
        weighted.update({token: 1.15 for token in alias})
        weighted.update({token: 2.0 for token in exact})
        return weighted


def string_tags(value, name):
    return strings(value, name, lambda part, field: phrase(text(part, field, 72)))

ROW_FIELDS = {
    'source_trace': lambda value, name: validate_supplier_trace(value, name),
    'search_hint': string_tags,
    'location_code': key,
    'display_note': key,
    'queue_depth': lambda value, name: integer(value, name, 0, 86_400),
    'available_units': lambda value, name: integer(value, name, 0, 86_400),
    'received_at': instant,
    'source_marker': key,
    'secondary_aliases': string_tags,
    'districts': string_tags,
    'folio': key,
    'edition_at': instant,
    'shelf_from': instant,
    'shelf_until': instant,
    'folio_ratio': lambda value, name: number(value, name, 0, 1_000_000),
    'print_count': lambda value, name: number(value, name, 0, 1_000_000),
    'shelf_walk': lambda value, name: number(value, name, 0, 1_000_000),
    'east_extent': lambda value, name: number(value, name, 0, 1_000_000),
    'jurisdiction_score': lambda value, name: number(value, name, 0, 1_000_000),
    'crossing_error': lambda value, name: number(value, name, 0, 1_000_000),
    'shoreline_span': lambda value, name: number(value, name, 0, 1_000_000),
    'source_sheets': lambda value, name: number(value, name, 0, 1_000_000),
    'revision_gap': lambda value, name: number(value, name, 0, 1_000_000),
    'resolution_scale': lambda value, name: number(value, name, 0, 1_000_000),
    'notarized_links': lambda value, name: number(value, name, 0, 1_000_000),
    'archive_open_days': lambda value, name: number(value, name, 0, 1_000_000),
    'notice_days': lambda value, name: number(value, name, 0, 1_000_000),
    'retired_stock': lambda value, name: number(value, name, 0, 1_000_000),
    'display_delay': lambda value, name: number(value, name, 0, 1_000_000),
    'errata_pending': lambda value, name: number(value, name, 0, 1_000_000),
    'verified_plates': lambda value, name: number(value, name, 0, 1_000_000),
    'printing_offset': lambda value, name: number(value, name, 0, 1_000_000),
    'closeout_hours': lambda value, name: number(value, name, 0, 1_000_000),
}


def supplier_value(value, label):
    if not isinstance(value,dict) or value.keys() != {'quantity','unit'}:
        raise ContractError('invalid_supplier_observation', label)
    quantity = number(value['quantity'], label, 0, 1_000_000)
    unit = text(value['unit'], label, 24)
    return quantity, unit


def decode_folio_ratio(panel):
    folio_ratio_series = panel.get('GZT:folio-ratio')
    if folio_ratio_series is None:
        return ()
    reported_folio_ratio, declared_unit = supplier_value(folio_ratio_series, 'GZT:folio-ratio')
    if declared_unit == 'ratio':
        converted = reported_folio_ratio
    elif declared_unit == 'ratio':
        converted = round(reported_folio_ratio * 1, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:folio-ratio')
    indexed_folio_ratio = amount(converted, 'folio_ratio', 0, 1000000, 3)
    return ('folio_ratio', indexed_folio_ratio, 'ratio')



def decode_print_count(panel):
    print_count_series = panel.get('GZT:print-count')
    if print_count_series is None:
        return ()
    reported_print_count, declared_unit = supplier_value(print_count_series, 'GZT:print-count')
    if declared_unit == '册':
        converted = reported_print_count
    elif declared_unit == '册':
        converted = round(reported_print_count * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:print-count')
    indexed_print_count = amount(converted, 'print_count', 0, 10000, 0)
    return ('print_count', indexed_print_count, '册')



def decode_shelf_walk(panel):
    shelf_walk_series = panel.get('GZT:shelf-walk')
    if shelf_walk_series is None:
        return ()
    reported_shelf_walk, declared_unit = supplier_value(shelf_walk_series, 'GZT:shelf-walk')
    if declared_unit == 'm':
        converted = reported_shelf_walk
    elif declared_unit == 'cm':
        converted = round(reported_shelf_walk * 0.01, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:shelf-walk')
    indexed_shelf_walk = amount(converted, 'shelf_walk', 0, 25000, 3)
    return ('shelf_walk', indexed_shelf_walk, 'm')



def decode_east_extent(panel):
    east_extent_series = panel.get('GZT:east-extent')
    if east_extent_series is None:
        return ()
    reported_east_extent, declared_unit = supplier_value(east_extent_series, 'GZT:east-extent')
    if declared_unit == 'km':
        converted = reported_east_extent
    elif declared_unit == 'm':
        converted = round(reported_east_extent * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:east-extent')
    indexed_east_extent = amount(converted, 'east_extent', 0, 25000, 3)
    return ('east_extent', indexed_east_extent, 'km')



def decode_jurisdiction_score(panel):
    jurisdiction_score_series = panel.get('GZT:jurisdiction-score')
    if jurisdiction_score_series is None:
        return ()
    reported_jurisdiction_score, declared_unit = supplier_value(jurisdiction_score_series, 'GZT:jurisdiction-score')
    if declared_unit == 'percent':
        converted = reported_jurisdiction_score
    elif declared_unit == 'fraction':
        converted = round(reported_jurisdiction_score * 100, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:jurisdiction-score')
    indexed_jurisdiction_score = amount(converted, 'jurisdiction_score', 0, 100, 3)
    return ('jurisdiction_score', indexed_jurisdiction_score, 'percent')



def decode_crossing_error(panel):
    crossing_error_series = panel.get('GZT:crossing-error')
    if crossing_error_series is None:
        return ()
    reported_crossing_error, declared_unit = supplier_value(crossing_error_series, 'GZT:crossing-error')
    if declared_unit == 'km':
        converted = reported_crossing_error
    elif declared_unit == 'm':
        converted = round(reported_crossing_error * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:crossing-error')
    indexed_crossing_error = amount(converted, 'crossing_error', 0, 25000, 3)
    return ('crossing_error', indexed_crossing_error, 'km')



def decode_shoreline_span(panel):
    shoreline_span_series = panel.get('GZT:shoreline-span')
    if shoreline_span_series is None:
        return ()
    reported_shoreline_span, declared_unit = supplier_value(shoreline_span_series, 'GZT:shoreline-span')
    if declared_unit == 'km':
        converted = reported_shoreline_span
    elif declared_unit == 'm':
        converted = round(reported_shoreline_span * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:shoreline-span')
    indexed_shoreline_span = amount(converted, 'shoreline_span', 0, 25000, 3)
    return ('shoreline_span', indexed_shoreline_span, 'km')



def decode_source_sheets(panel):
    source_sheets_series = panel.get('GZT:source-sheets')
    if source_sheets_series is None:
        return ()
    reported_source_sheets, declared_unit = supplier_value(source_sheets_series, 'GZT:source-sheets')
    if declared_unit == '张':
        converted = reported_source_sheets
    elif declared_unit == '张':
        converted = round(reported_source_sheets * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:source-sheets')
    indexed_source_sheets = amount(converted, 'source_sheets', 0, 10000, 0)
    return ('source_sheets', indexed_source_sheets, '张')



def decode_revision_gap(panel):
    revision_gap_series = panel.get('GZT:revision-gap')
    if revision_gap_series is None:
        return ()
    reported_revision_gap, declared_unit = supplier_value(revision_gap_series, 'GZT:revision-gap')
    if declared_unit == 'years':
        converted = reported_revision_gap
    elif declared_unit == 'decades':
        converted = round(reported_revision_gap * 10, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:revision-gap')
    indexed_revision_gap = amount(converted, 'revision_gap', 0, 100, 0)
    return ('revision_gap', indexed_revision_gap, 'years')



def decode_resolution_scale(panel):
    resolution_scale_series = panel.get('GZT:resolution-scale')
    if resolution_scale_series is None:
        return ()
    reported_resolution_scale, declared_unit = supplier_value(resolution_scale_series, 'GZT:resolution-scale')
    if declared_unit == 'ratio':
        converted = reported_resolution_scale
    elif declared_unit == 'ratio':
        converted = round(reported_resolution_scale * 1, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:resolution-scale')
    indexed_resolution_scale = amount(converted, 'resolution_scale', 0, 1000000, 3)
    return ('resolution_scale', indexed_resolution_scale, 'ratio')



def decode_notarized_links(panel):
    notarized_links_series = panel.get('GZT:notarized-links')
    if notarized_links_series is None:
        return ()
    reported_notarized_links, declared_unit = supplier_value(notarized_links_series, 'GZT:notarized-links')
    if declared_unit == 'count':
        converted = reported_notarized_links
    elif declared_unit == 'count':
        converted = round(reported_notarized_links * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:notarized-links')
    indexed_notarized_links = amount(converted, 'notarized_links', 0, 10000, 0)
    return ('notarized_links', indexed_notarized_links, 'count')



def decode_archive_open_days(panel):
    archive_open_days_series = panel.get('GZT:archive-open-days')
    if archive_open_days_series is None:
        return ()
    reported_archive_open_days, declared_unit = supplier_value(archive_open_days_series, 'GZT:archive-open-days')
    if declared_unit == 'days':
        converted = reported_archive_open_days
    elif declared_unit == 'weeks':
        converted = round(reported_archive_open_days * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:archive-open-days')
    indexed_archive_open_days = amount(converted, 'archive_open_days', 0, 18250, 0)
    return ('archive_open_days', indexed_archive_open_days, 'days')



def decode_notice_days(panel):
    notice_days_series = panel.get('GZT:notice-days')
    if notice_days_series is None:
        return ()
    reported_notice_days, declared_unit = supplier_value(notice_days_series, 'GZT:notice-days')
    if declared_unit == 'days':
        converted = reported_notice_days
    elif declared_unit == 'weeks':
        converted = round(reported_notice_days * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:notice-days')
    indexed_notice_days = amount(converted, 'notice_days', 0, 18250, 0)
    return ('notice_days', indexed_notice_days, 'days')



def decode_retired_stock(panel):
    retired_stock_series = panel.get('GZT:retired-stock')
    if retired_stock_series is None:
        return ()
    reported_retired_stock, declared_unit = supplier_value(retired_stock_series, 'GZT:retired-stock')
    if declared_unit == '册':
        converted = reported_retired_stock
    elif declared_unit == '册':
        converted = round(reported_retired_stock * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:retired-stock')
    indexed_retired_stock = amount(converted, 'retired_stock', 0, 10000, 0)
    return ('retired_stock', indexed_retired_stock, '册')



def decode_display_delay(panel):
    display_delay_series = panel.get('GZT:display-delay')
    if display_delay_series is None:
        return ()
    reported_display_delay, declared_unit = supplier_value(display_delay_series, 'GZT:display-delay')
    if declared_unit == 'days':
        converted = reported_display_delay
    elif declared_unit == 'weeks':
        converted = round(reported_display_delay * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:display-delay')
    indexed_display_delay = amount(converted, 'display_delay', 0, 18250, 0)
    return ('display_delay', indexed_display_delay, 'days')



def decode_errata_pending(panel):
    errata_pending_series = panel.get('GZT:errata-pending')
    if errata_pending_series is None:
        return ()
    reported_errata_pending, declared_unit = supplier_value(errata_pending_series, 'GZT:errata-pending')
    if declared_unit == 'count':
        converted = reported_errata_pending
    elif declared_unit == 'count':
        converted = round(reported_errata_pending * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:errata-pending')
    indexed_errata_pending = amount(converted, 'errata_pending', 0, 10000, 0)
    return ('errata_pending', indexed_errata_pending, 'count')



def decode_verified_plates(panel):
    verified_plates_series = panel.get('GZT:verified-plates')
    if verified_plates_series is None:
        return ()
    reported_verified_plates, declared_unit = supplier_value(verified_plates_series, 'GZT:verified-plates')
    if declared_unit == '张':
        converted = reported_verified_plates
    elif declared_unit == '张':
        converted = round(reported_verified_plates * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:verified-plates')
    indexed_verified_plates = amount(converted, 'verified_plates', 0, 10000, 0)
    return ('verified_plates', indexed_verified_plates, '张')



def decode_printing_offset(panel):
    printing_offset_series = panel.get('GZT:printing-offset')
    if printing_offset_series is None:
        return ()
    reported_printing_offset, declared_unit = supplier_value(printing_offset_series, 'GZT:printing-offset')
    if declared_unit == 'mm':
        converted = reported_printing_offset
    elif declared_unit == 'cm':
        converted = round(reported_printing_offset * 10, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:printing-offset')
    indexed_printing_offset = amount(converted, 'printing_offset', 0, 3000, 3)
    return ('printing_offset', indexed_printing_offset, 'mm')



def decode_closeout_hours(panel):
    closeout_hours_series = panel.get('GZT:closeout-hours')
    if closeout_hours_series is None:
        return ()
    reported_closeout_hours, declared_unit = supplier_value(closeout_hours_series, 'GZT:closeout-hours')
    if declared_unit == 'h':
        converted = reported_closeout_hours
    elif declared_unit == 'minutes':
        converted = round(reported_closeout_hours * 0.016666666666666666, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'GZT:closeout-hours')
    indexed_closeout_hours = amount(converted, 'closeout_hours', 0, 3000, 3)
    return ('closeout_hours', indexed_closeout_hours, 'h')


WORKSHEET_NAME = 'printroom_ticket'


def append_supplier_record(row):
    shipment = row.get(WORKSHEET_NAME)
    if shipment is None:
        return row
    if not isinstance(shipment,dict) or shipment.keys() != {'sheet_batch','signed_at','observations'}:
        raise ContractError('invalid_supplier_document', WORKSHEET_NAME)
    signer = key(shipment['sheet_batch'], 'sheet_batch')
    signed = instant(shipment['signed_at'], 'signed_at')
    panel = shipment['observations']
    if isinstance(panel,dict) is False or not panel:
        raise ContractError('empty_supplier_observations', WORKSHEET_NAME)
    previous_stamp = row.get('received_at', signed)
    if instant(previous_stamp, 'received_at') < signed:
        raise ContractError('future_supplier_document', signer)
    raw = {key: value for key, value in row.items() if key!=WORKSHEET_NAME}
    converters = (
        ('GZT:folio-ratio', decode_folio_ratio),
        ('GZT:print-count', decode_print_count),
        ('GZT:shelf-walk', decode_shelf_walk),
        ('GZT:east-extent', decode_east_extent),
        ('GZT:jurisdiction-score', decode_jurisdiction_score),
        ('GZT:crossing-error', decode_crossing_error),
        ('GZT:shoreline-span', decode_shoreline_span),
        ('GZT:source-sheets', decode_source_sheets),
        ('GZT:revision-gap', decode_revision_gap),
        ('GZT:resolution-scale', decode_resolution_scale),
        ('GZT:notarized-links', decode_notarized_links),
        ('GZT:archive-open-days', decode_archive_open_days),
        ('GZT:notice-days', decode_notice_days),
        ('GZT:retired-stock', decode_retired_stock),
        ('GZT:display-delay', decode_display_delay),
        ('GZT:errata-pending', decode_errata_pending),
        ('GZT:verified-plates', decode_verified_plates),
        ('GZT:printing-offset', decode_printing_offset),
        ('GZT:closeout-hours', decode_closeout_hours),
    )
    roster = {name for name,_ in converters}
    invalid = panel.keys() - roster
    if invalid:
        raise ContractError('unknown_supplier_metric', min(invalid))
    worksheet = {'batch':signer,'signed_at':signed,'unit_map':{},'kind':'edition_proof'}
    for header, decoder in converters:
        verified = decoder(panel)
        if not verified:
            continue
        measurement, net_value, unit = verified
        if measurement in raw and raw[measurement] != net_value:
            raise ContractError('supplier_value_disagrees', header)
        raw[measurement] = net_value
        worksheet['unit_map'][measurement] = unit
    raw['source_trace'] = worksheet
    raw['received_at'] = previous_stamp
    return raw


def validate_supplier_trace(published, name):
    if not isinstance(published,dict) or published.keys() != {'batch','signed_at','unit_map','kind'}:
        raise ContractError('invalid_supplier_trace',name)
    if published['kind'] != 'edition_proof':
        raise ContractError('unexpected_supplier_source',name)
    units = published['unit_map']
    unit_reference = {'folio_ratio': 'ratio', 'print_count': '册', 'shelf_walk': 'm', 'east_extent': 'km', 'jurisdiction_score': 'percent', 'crossing_error': 'km', 'shoreline_span': 'km', 'source_sheets': '张', 'revision_gap': 'years', 'resolution_scale': 'ratio', 'notarized_links': 'count', 'archive_open_days': 'days', 'notice_days': 'days', 'retired_stock': '册', 'display_delay': 'days', 'errata_pending': 'count', 'verified_plates': '张', 'printing_offset': 'mm', 'closeout_hours': 'h'}
    if not isinstance(units,dict) or not units or any(unit_reference.get(field) != unit for field,unit in units.items()):
        raise ContractError('unmapped_supplier_trace',name)
    return {'batch':key(published['batch']), 'signed_at':instant(published['signed_at'],name),
             'unit_map':units, 'kind':'edition_proof'}

REQUIRED = frozenset(())


def verify(row, existing):
    for starts, stops in (('shelf_from', 'shelf_until'),):
        begin, end = row.folio_details.get(starts), row.folio_details.get(stops)
        if (begin is None) != (end is None) or (begin is not None and begin >= end):
            raise ContractError('invalid_listing_window', row.ref)
    if not row.token_weights():
        raise ContractError('empty_search_index', row.ref)
    earlier = existing.get(row.ref)
    observed = row.folio_details.get('received_at')
    if earlier and observed is not None and earlier.get('received_at', 0) > observed:
        raise ContractError('late_listing_update', row.ref)
