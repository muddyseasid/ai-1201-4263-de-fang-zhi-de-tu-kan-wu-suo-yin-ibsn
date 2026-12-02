from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import re
import time
import unicodedata


class ContractError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def checksum(value):
    return hashlib.sha256(encode(value).encode('utf-8')).hexdigest()


def phrase(value):
    normalized = unicodedata.normalize('NFKC', value).casefold()
    return ' '.join(normalized.split())


def terms(value):
    return tuple(dict.fromkeys(re.findall(r'[^\W_]+', phrase(value))))


def text(value, field, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ContractError('invalid_text', field)
    if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ContractError('invalid_text', field)
    return value.strip()


def key(value, name='key'):
    value = text(value, name, 96)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,95}', value):
        raise ContractError('invalid_key', name)
    return value


def integer(value, name, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ContractError('invalid_integer', name)
    return value


def number(value, name, lower, upper):
    if type(value) not in (float, int) or not lower <= value <= upper:
        raise ContractError('invalid_number', name)
    return float(value)


def choices(value, name, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ContractError('invalid_choice', name)
    return value


def boolean(value, name):
    if type(value) is not bool:
        raise ContractError('invalid_boolean', name)
    return value


def strings(value, name, normalizer=text):
    if not isinstance(value, (list, tuple)) or len(value) > 32:
        raise ContractError('invalid_list', name)
    return tuple(dict.fromkeys(normalizer(item, name) for item in value))


def instant(value, name):
    return integer(value, name, 0, 32_503_680_000)


def temporal(row):
    begin = instant(row.get('starts', 0), 'starts')
    end = row.get('ends')
    if end is not None and instant(end, 'ends') <= begin:
        raise ContractError('invalid_window', 'ends must be strictly later than starts')
    return begin, end


@dataclass(frozen=True, slots=True)
class FolioInquiry:
    query: str
    at: int
    actor: str
    scope: str
    limit: int
    folio_details: dict
    thread: str | None

    @classmethod
    def parse(cls, raw, actor=None):
        unknown = raw.keys() - {'query', 'at', 'actor', 'scope', 'limit', 'facts', 'thread'}
        if unknown:
            raise ContractError('unknown_request_field', min(unknown))
        folio_details = raw.get('facts', {})
        if not isinstance(folio_details, dict) or len(folio_details) > 24:
            raise ContractError('invalid_facts', 'facts must be an object with at most 24 fields')
        claimed_actor = raw.get('actor', actor or 'operator')
        if actor is not None and claimed_actor != actor:
            raise ContractError('actor_mismatch', 'the request actor is determined by the gateway')
        return cls(
            text(raw.get('query'), 'query', 480),
            instant(raw.get('at', int(time.time())), 'at'),
            key(claimed_actor, 'actor'),
            key(raw.get('scope', 'desk'), 'scope'),
            integer(raw.get('limit', 5), 'limit', 1, 20),
            validate_request_filters(folio_details),
            key(raw['thread'], 'thread') if raw.get('thread') is not None else None,
        )


@dataclass(frozen=True, slots=True)
class CatalogueFigure:
    ref: str
    label: str
    group: str
    folio_details: dict
    votes: tuple[tuple[str, float], ...] = ()

    @property
    def score(self):
        return math.fsum(weight for _, weight in self.votes)

    def vote(self, name, amount, **updates):
        return replace(self, votes=(*self.votes, (name, amount)), folio_details=self.folio_details | updates)

    def deliver(self, fields):
        result = {'ref': self.ref, 'label': self.label, 'group': self.group, 'score': round(self.score, 8),
                  'signals': {key: round(weight, 8) for key, weight in self.votes}}
        result.update({name: self.folio_details[name] for name in fields if name in self.folio_details})
        return result


@dataclass(slots=True)
class ShelfReview:
    demand: FolioInquiry
    district_terms: tuple[str, ...] = ()
    located_figures: dict[str, CatalogueFigure] = field(default_factory=dict)
    shelf_exclusions: Counter = field(default_factory=Counter)
    card_releases: dict = field(default_factory=dict)
    preceding_folio: dict = field(default_factory=dict)
    feedback: dict = field(default_factory=dict)
    internal: dict = field(default_factory=dict)
    indexed: set[str] | None = None
    withdrawn: set[str] = field(default_factory=set)
    shelf_trace: dict = field(default_factory=dict)
    shelf_links: list[dict] = field(default_factory=list)
    rejected: dict[str, str] = field(default_factory=dict)
    errata_pairs: list[dict] = field(default_factory=list)

    def __post_init__(self):
        self.district_terms = self.district_terms or terms(self.demand.query)

    def reject(self, reference, reason):
        if self.located_figures.pop(reference, None) is not None:
            self.shelf_exclusions[reason] += 1
            self.rejected[reference] = reason

    def ordered(self):
        return sorted(self.located_figures.values(), key=lambda entry: (-entry.score, entry.ref))


def active(row, at):
    return row.starts <= at and (row.ends is None or at < row.ends)



def amount(raw, label, minimum, maximum, precision):
    measurement = number(raw, label, minimum, maximum)
    quantized = round(measurement, precision)
    if abs(quantized - measurement) > 1e-9:
        raise ContractError('invalid_precision', label)
    return quantized


def measurements(raw, name):
    if not isinstance(raw, (list,tuple)) or len(raw) != 3:
        raise ContractError('invalid_dimensions', name)
    return tuple(amount(edge, name, .1, 2000, 2) for edge in raw)


def validate_request_filters(submitted):
    checked = {}
    if 'district' in submitted:
        district = submitted['district']
        checked['district'] = (text(district, 'district', 96) if isinstance(district, str) else strings(district, 'district'))
    if 'folio_hint' in submitted:
        folio_hint = submitted['folio_hint']
        checked['folio_hint'] = text(folio_hint, 'folio_hint', 120)
    if 'named_edition' in submitted:
        # 馆员点名要对勘的版次：ref、题名或 edition_at 戳记；缺失/未来不得用邻近版凑数。
        checked['named_edition'] = text(submitted['named_edition'], 'named_edition', 120)
    if 'as_of' in submitted:
        as_of = submitted['as_of']
        checked['as_of'] = instant(as_of, 'as_of')
    if 'year_at' in submitted:
        year_at = submitted['year_at']
        checked['year_at'] = instant(year_at, 'year_at')
    if 'map_series' in submitted:
        map_series = submitted['map_series']
        checked['map_series'] = text(map_series, 'map_series', 120)
    if 'requested_scale' in submitted:
        requested_scale = submitted['requested_scale']
        checked['requested_scale'] = amount(requested_scale, 'requested_scale', 0, 1000000, 3)
    if 'available_prints' in submitted:
        available_prints = submitted['available_prints']
        checked['available_prints'] = amount(available_prints, 'available_prints', 0, 10000, 0)
    if 'walk_limit' in submitted:
        walk_limit = submitted['walk_limit']
        checked['walk_limit'] = amount(walk_limit, 'walk_limit', 0, 25000, 3)
    if 'queried_east_extent' in submitted:
        queried_east_extent = submitted['queried_east_extent']
        checked['queried_east_extent'] = amount(queried_east_extent, 'queried_east_extent', 0, 25000, 3)
    if 'minimum_geo_confidence' in submitted:
        minimum_geo_confidence = submitted['minimum_geo_confidence']
        checked['minimum_geo_confidence'] = amount(minimum_geo_confidence, 'minimum_geo_confidence', 0, 100, 3)
    if 'max_crossing_error' in submitted:
        max_crossing_error = submitted['max_crossing_error']
        checked['max_crossing_error'] = amount(max_crossing_error, 'max_crossing_error', 0, 25000, 3)
    if 'min_shoreline_span' in submitted:
        min_shoreline_span = submitted['min_shoreline_span']
        checked['min_shoreline_span'] = amount(min_shoreline_span, 'min_shoreline_span', 0, 25000, 3)
    if 'min_source_sheets' in submitted:
        min_source_sheets = submitted['min_source_sheets']
        checked['min_source_sheets'] = amount(min_source_sheets, 'min_source_sheets', 0, 10000, 0)
    if 'max_revision_gap' in submitted:
        max_revision_gap = submitted['max_revision_gap']
        checked['max_revision_gap'] = amount(max_revision_gap, 'max_revision_gap', 0, 100, 0)
    if 'requested_resolution' in submitted:
        requested_resolution = submitted['requested_resolution']
        checked['requested_resolution'] = amount(requested_resolution, 'requested_resolution', 0, 1000000, 3)
    if 'minimum_signed_links' in submitted:
        minimum_signed_links = submitted['minimum_signed_links']
        checked['minimum_signed_links'] = amount(minimum_signed_links, 'minimum_signed_links', 0, 10000, 0)
    if 'requested_open_days' in submitted:
        requested_open_days = submitted['requested_open_days']
        checked['requested_open_days'] = amount(requested_open_days, 'requested_open_days', 0, 18250, 0)
    if 'notice_lookback' in submitted:
        notice_lookback = submitted['notice_lookback']
        checked['notice_lookback'] = amount(notice_lookback, 'notice_lookback', 0, 18250, 0)
    if 'max_retired_stock' in submitted:
        max_retired_stock = submitted['max_retired_stock']
        checked['max_retired_stock'] = amount(max_retired_stock, 'max_retired_stock', 0, 10000, 0)
    if 'max_display_delay' in submitted:
        max_display_delay = submitted['max_display_delay']
        checked['max_display_delay'] = amount(max_display_delay, 'max_display_delay', 0, 18250, 0)
    if 'max_errata_pending' in submitted:
        max_errata_pending = submitted['max_errata_pending']
        checked['max_errata_pending'] = amount(max_errata_pending, 'max_errata_pending', 0, 10000, 0)
    if 'min_verified_plates' in submitted:
        min_verified_plates = submitted['min_verified_plates']
        checked['min_verified_plates'] = amount(min_verified_plates, 'min_verified_plates', 0, 10000, 0)
    if 'max_printing_offset' in submitted:
        max_printing_offset = submitted['max_printing_offset']
        checked['max_printing_offset'] = amount(max_printing_offset, 'max_printing_offset', 0, 3000, 3)
    if 'lookup_closeout' in submitted:
        lookup_closeout = submitted['lookup_closeout']
        checked['lookup_closeout'] = amount(lookup_closeout, 'lookup_closeout', 0, 3000, 3)
    extras = submitted.keys() - checked.keys()
    if extras:
        raise ContractError('unknown_business_field', min(extras))
    return checked

def extract_measurements(row):
    resolved = {}
    if 'folio_ratio' in row:
        folio_ratio = row['folio_ratio']
        resolved['folio_ratio'] = amount(folio_ratio, 'folio_ratio', 0, 1000000, 3)
    if 'print_count' in row:
        print_count = row['print_count']
        resolved['print_count'] = amount(print_count, 'print_count', 0, 10000, 0)
    if 'shelf_walk' in row:
        shelf_walk = row['shelf_walk']
        resolved['shelf_walk'] = amount(shelf_walk, 'shelf_walk', 0, 25000, 3)
    if 'east_extent' in row:
        east_extent = row['east_extent']
        resolved['east_extent'] = amount(east_extent, 'east_extent', 0, 25000, 3)
    if 'jurisdiction_score' in row:
        jurisdiction_score = row['jurisdiction_score']
        resolved['jurisdiction_score'] = amount(jurisdiction_score, 'jurisdiction_score', 0, 100, 3)
    if 'crossing_error' in row:
        crossing_error = row['crossing_error']
        resolved['crossing_error'] = amount(crossing_error, 'crossing_error', 0, 25000, 3)
    if 'shoreline_span' in row:
        shoreline_span = row['shoreline_span']
        resolved['shoreline_span'] = amount(shoreline_span, 'shoreline_span', 0, 25000, 3)
    if 'source_sheets' in row:
        source_sheets = row['source_sheets']
        resolved['source_sheets'] = amount(source_sheets, 'source_sheets', 0, 10000, 0)
    if 'revision_gap' in row:
        revision_gap = row['revision_gap']
        resolved['revision_gap'] = amount(revision_gap, 'revision_gap', 0, 100, 0)
    if 'resolution_scale' in row:
        resolution_scale = row['resolution_scale']
        resolved['resolution_scale'] = amount(resolution_scale, 'resolution_scale', 0, 1000000, 3)
    if 'notarized_links' in row:
        notarized_links = row['notarized_links']
        resolved['notarized_links'] = amount(notarized_links, 'notarized_links', 0, 10000, 0)
    if 'archive_open_days' in row:
        archive_open_days = row['archive_open_days']
        resolved['archive_open_days'] = amount(archive_open_days, 'archive_open_days', 0, 18250, 0)
    if 'notice_days' in row:
        notice_days = row['notice_days']
        resolved['notice_days'] = amount(notice_days, 'notice_days', 0, 18250, 0)
    if 'retired_stock' in row:
        retired_stock = row['retired_stock']
        resolved['retired_stock'] = amount(retired_stock, 'retired_stock', 0, 10000, 0)
    if 'display_delay' in row:
        display_delay = row['display_delay']
        resolved['display_delay'] = amount(display_delay, 'display_delay', 0, 18250, 0)
    if 'errata_pending' in row:
        errata_pending = row['errata_pending']
        resolved['errata_pending'] = amount(errata_pending, 'errata_pending', 0, 10000, 0)
    if 'verified_plates' in row:
        verified_plates = row['verified_plates']
        resolved['verified_plates'] = amount(verified_plates, 'verified_plates', 0, 10000, 0)
    if 'printing_offset' in row:
        printing_offset = row['printing_offset']
        resolved['printing_offset'] = amount(printing_offset, 'printing_offset', 0, 3000, 3)
    if 'closeout_hours' in row:
        closeout_hours = row['closeout_hours']
        resolved['closeout_hours'] = amount(closeout_hours, 'closeout_hours', 0, 3000, 3)
    return resolved
