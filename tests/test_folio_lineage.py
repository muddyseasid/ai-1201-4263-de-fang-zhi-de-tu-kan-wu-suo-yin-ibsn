import json
from pathlib import Path
from unittest import TestCase

from gazetteamend.schema import FolioInquiry, CatalogueFigure, ShelfReview
from gazetteamend.folio_lineage import service
from gazetteamend.folio_lineage import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'gazette_shelf.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['folio_lineage']
BASE_FACTS = ('district', 'folio_hint', 'as_of', 'year_at')
CLOCK = DATA['demand']['at']


def incoming(at=CLOCK, **folio_details):
    request = DATA['demand'] | {'at': at, 'facts': {name: value for name, value in DATA['demand']['facts'].items()
                                                    if name in BASE_FACTS} | folio_details}
    return ShelfReview(FolioInquiry.parse(request))



def ready(values, **request):
    frame = incoming(**request)
    frame.located_figures['option'] = CatalogueFigure('option','candidate','north',values)
    return frame


class TestBusinessRules(TestCase):
    def test_reject_duplicate_references(self):
        # TRAP-14: same sheet has two competing updates for a single business key.
        updates = [ROWS[0], ROWS[0]]
        stored, denied = service.apply_patch([], updates, 1)
        self.assertEqual(stored, [])
        self.assertEqual([row['code'] for row in denied], ['duplicate_patch_key'] * 2)

    def test_all_supplied_rows_round_trip(self):
        stored, denied = service.apply_patch([], ROWS, 1)
        self.assertEqual(denied, [])
        self.assertEqual(len(stored), len(ROWS))
        actual = [type(row['ref']) for row in stored]
        self.assertEqual(actual, [str] * len(ROWS))

    def test_tombstone_writes_one_record(self):
        stored, _ = service.apply_patch([], ROWS, 1)
        after, denied = service.apply_patch(stored, [{'ref': ROWS[0]['ref'], 'delete': True}], 2)
        self.assertEqual(denied, [])
        self.assertEqual(len(after), len(stored) - 1)
        self.assertNotIn(ROWS[0]['ref'], {row['ref'] for row in after})


    def test_blocks_future_edition(self):
        field = ROWS[0]['field']
        future = ready({'folio': 'series', field: CLOCK+1})
        service.evaluate(future, ROWS)
        self.assertEqual(future.shelf_exclusions['map_edition'], 1)

    def test_selects_newest_for_family(self):
        field = ROWS[0]['field']
        trial = ready({'folio': 'series', field: CLOCK-1})
        for ref in ('old', 'earlier'):
            trial.located_figures[ref] = CatalogueFigure(ref, 'old', 'north', {'folio':'series', field:CLOCK-30})
        service.evaluate(trial, ROWS)
        self.assertEqual(trial.located_figures['option'].folio_details['edition_stamp'], CLOCK-1)
        self.assertEqual(len(trial.located_figures), ROWS[0]['tenure'])

    def test_plain_query_cannot_read_ahead(self):
        field = ROWS[0]['field']
        too_soon = ready({'folio':'series', field:CLOCK+2}, **{'as_of': CLOCK+300})
        service.evaluate(too_soon, ROWS)
        self.assertNotIn('option', too_soon.located_figures)
