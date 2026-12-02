from dataclasses import dataclass

from ..schema import ContractError, active, boolean, choices, instant, integer, key, number, phrase, strings, temporal, text


@dataclass(frozen=True, slots=True)
class ProofWithdrawal:
    ref: str
    lane: str
    weight: float
    starts: int
    ends: int | None
    values: dict

    @classmethod
    def parse(cls, row):
        unknown = row.keys() - {'ref', 'lane', 'weight', 'starts', 'ends'} - FIELDS.keys()
        if unknown:
            raise ContractError('unknown_policy_field', min(unknown))
        values = {field: check(row[field], field) for field, check in FIELDS.items() if field in row}
        for missing in sorted(REQUIRED - values.keys()):
            raise ContractError('missing_policy_field', missing)
        begin, end = temporal(row)
        return cls(key(row.get('ref'), 'ref'), key(row.get('lane', 'global'), 'lane'),
                   number(row.get('weight', 1), 'weight', -10, 10), begin, end, values)

    def dump(self):
        return dict(ref=self.ref, lane=self.lane, weight=self.weight, starts=self.starts, ends=self.ends, **self.values)


def applicable(frame, rows):
    lanes = {'global', frame.demand.scope}
    shelf_links = [row for row in rows if active(row, frame.demand.at) and row.lane in lanes]
    return sorted(shelf_links, key=lambda row: (row.lane != frame.demand.scope, -row.starts, row.ref))




FIELDS = {
    'target': key,
    'mode': lambda value, name: choices(value, name, ('allow', 'deny')),
    'why': key,
}

REQUIRED = frozenset(('target', 'mode', 'why'))

def verify(row, existing):
    values = row.values
    for ref, preceding_folio in existing.items():
        overlap = (preceding_folio.get('ends') is None or row.starts < preceding_folio['ends']) and (row.ends is None or preceding_folio.get('starts', 0) < row.ends)
        same_scope = preceding_folio.get('lane', 'global') == row.lane and preceding_folio.get('target') == values['target'] and preceding_folio.get('mode') == values['mode']
        if ref != row.ref and overlap and same_scope:
            raise ContractError('overlapping_policy', ref)
