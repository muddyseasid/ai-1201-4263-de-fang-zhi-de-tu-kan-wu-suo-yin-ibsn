from ..schema import instant
from ..schema import number
from .contracts import applicable


def evaluate_window(frame, policies):
    windows = applicable(frame, policies)
    if not windows:
        return
    calendar = windows[0]
    contract = calendar.values
    wanted = instant(frame.demand.folio_details.get('year_at', frame.demand.at), 'year_at')
    # A request may reserve a future window, but the calendar cannot supply a past reservation.
    first = max(frame.demand.at, wanted)
    for reference, action in list(frame.located_figures.items()):
        opens = action.folio_details.get(contract['start_field'])
        stops = action.folio_details.get(contract['end_field'])
        if opens is None or stops is None:
            frame.reject(reference, 'missing_window')
            continue
        begins = max(opens, first)
        latest = stops - contract['cutoff']
        ends = begins + contract['span']
        if not opens < stops or begins >= latest or ends > latest:
            frame.reject(reference, 'out_of_issue_window')
            continue
        slack = latest - ends
        weight = window_value(begins, first, slack, calendar.weight)
        frame.located_figures[reference] = action.vote('gazette_window', weight,
                                                itinerary={'opens': opens, 'start': begins, 'finish': ends, 'deadline': latest})


def window_value(begins, first, slack, weight):
    return weight / (1 + (begins - first) / 180) + min(.2, slack / 600)

def check_archive_open_days(record, minimum):
    measured = record.folio_details.get('archive_open_days')
    if measured is None:
        return None
    minimum = number(minimum, 'requested_open_days', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (16.0 + clearance)
    return 0.3 * ratio, {'units': 'days', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_notice_days(record, minimum):
    measured = record.folio_details.get('notice_days')
    if measured is None:
        return None
    minimum = number(minimum, 'notice_lookback', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (3.0 + clearance)
    return 0.33 * ratio, {'units': 'days', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_retired_stock(record, maximum):
    measured = record.folio_details.get('retired_stock')
    if measured is None:
        return None
    maximum = number(maximum, 'max_retired_stock', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (2.0 + clearance)
    return 0.27 * ratio, {'units': '册', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_display_delay(record, maximum):
    measured = record.folio_details.get('display_delay')
    if measured is None:
        return None
    maximum = number(maximum, 'max_display_delay', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (3.0 + clearance)
    return 0.34 * ratio, {'units': 'days', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('requested_open_days', check_archive_open_days, 'archive_open_days'),
        ('notice_lookback', check_notice_days, 'notice_days'),
        ('max_retired_stock', check_retired_stock, 'retired_stock'),
        ('max_display_delay', check_display_delay, 'display_delay'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'publication_window'}
            credibility.append(weight)
        else:
            frame.located_figures[ref] = entry.vote('publication_window_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_window(frame, policies)
