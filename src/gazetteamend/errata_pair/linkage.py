"""勘误对装配：血缘证据、同图号附页甄别、版次时钟与整对失效裁决。

本模块是纯读模型：不写台账、不修改既有 ``result`` 排序，只读取同一发布版本的
map_cards 全量记录与各规则模块跑完后的 ``ShelfReview`` 状态，产出配对报告。
"""

from collections import Counter, defaultdict

from ..schema import terms
from .contracts import (
    KIND_ERRATA_PAIR,
    KIND_NUMBER_REVIEW,
    PAIR_MISSING,
    PAIR_PENDING,
    PAIR_READY,
    REASON_ATTACHED,
    REASON_COUNTERPART_MISSING,
    REASON_EDITION_FUTURE,
    REASON_EDITION_MISSING,
    REASON_MEMBER_UNAVAILABLE,
    REASON_NOT_DELIVERED,
    REASON_PAGE_MISMATCH,
    REASON_SAME_NUMBER_ONLY,
    REASON_WITHDRAWN,
    ROLE_ANCHOR,
    ROLE_ATTACHED,
    ROLE_NAMED,
    ROLE_PRE,
    ROLE_POST,
    VERDICT_TEXT,
    PairView,
)


def reference_clock(frame):
    """裁决版次的查询时钟：请求时刻与显式 as_of/year_at 取最早，和 M4 一致。"""
    facts = frame.demand.folio_details
    return min(frame.demand.at, facts.get('as_of', frame.demand.at), facts.get('year_at', frame.demand.at))


def cjk_bigram_count(left, right):
    def chars(text):
        return [ch for ch in str(text) if '一' <= ch <= '鿿']

    left_chars, right_chars = chars(left), chars(right)
    left_bigrams = {left_chars[i] + left_chars[i + 1] for i in range(len(left_chars) - 1)}
    right_bigrams = {right_chars[i] + right_chars[i + 1] for i in range(len(right_chars) - 1)}
    return len(left_bigrams & right_bigrams)


def lineage_evidence(anchor, candidate):
    """两条图签属于同一幅地图/同一图页的血缘证据（可解释、可测试）。"""
    signals = {}
    weight = 0.0
    shared_keywords = sorted(set(anchor.keywords) & set(candidate.keywords))
    if shared_keywords:
        signals['shared_keywords'] = shared_keywords
        weight += 0.5 * len(shared_keywords)
    shared_aliases = sorted(set(anchor.aliases) & set(candidate.aliases))
    if shared_aliases:
        signals['shared_aliases'] = shared_aliases
        weight += 1.5 * len(shared_aliases)
    if anchor.folio and anchor.folio == candidate.folio:
        signals['shared_map_number'] = anchor.folio
        weight += 2.0
    if anchor.location_code and anchor.location_code == candidate.location_code:
        signals['shared_location_code'] = anchor.location_code
        weight += 1.0
    if anchor.batch and anchor.batch == candidate.batch:
        signals['shared_print_batch'] = anchor.batch
        weight += 2.0
    shared_districts = sorted(set(anchor.districts) & set(candidate.districts))
    if shared_districts:
        signals['shared_districts'] = shared_districts
        weight += 0.5 * len(shared_districts)
    bigrams = cjk_bigram_count(anchor.label, candidate.label)
    if bigrams:
        signals['label_bigram_overlap'] = bigrams
        weight += min(1.0, 0.25 * bigrams)
    return {'weight': round(weight, 6), 'signals': signals}


def page_compatibility(view, facts):
    """用请求给出的同图页度量口径核对图页；任一硬口径不符即缺少同一图页证据。"""
    checks = []
    gaps = []
    details = view.details

    def near(field, metric, observed, requested, gate, unit):
        ok = observed is not None and abs(observed - requested) <= gate
        checks.append({'field': field, 'metric': metric, 'observed': observed,
                       'request': requested, 'unit': unit, 'ok': bool(ok)})
        if not ok:
            gaps.append(f'{metric}={observed}{unit} 与请求 {requested}{unit} 偏差超出 {gate}{unit}')

    if 'requested_scale' in facts and details.get('folio_ratio') is not None:
        near('requested_scale', 'folio_ratio', details['folio_ratio'], facts['requested_scale'], 90.0, 'ratio')
    if 'queried_east_extent' in facts and details.get('east_extent') is not None:
        near('queried_east_extent', 'east_extent', details['east_extent'],
             facts['queried_east_extent'], 4.0, 'km')
    if 'max_revision_gap' in facts and details.get('revision_gap') is not None:
        observed = details['revision_gap']
        requested = facts['max_revision_gap']
        ok = observed <= requested
        checks.append({'field': 'max_revision_gap', 'metric': 'revision_gap', 'observed': observed,
                       'request': requested, 'unit': 'years', 'ok': bool(ok)})
        if not ok:
            gaps.append(f'revision_gap={observed}years 超过上限 {requested}years')
    district = facts.get('district')
    if district:
        wanted = (district,) if isinstance(district, str) else tuple(district)
        ok = bool(set(wanted) & set(view.districts))
        checks.append({'field': 'district', 'metric': 'districts', 'observed': list(view.districts),
                       'request': list(wanted), 'ok': ok})
        if not ok:
            gaps.append(f'districts={list(view.districts)} 不覆盖请求行政区 {list(wanted)}')
    return {'ok': all(check['ok'] for check in checks), 'checks': checks, 'gaps': gaps}


def access_state(view, frame, clock, delivered_refs):
    """返回 (可调阅, 原因码, 说明)。权威口径是跑完规则后的在架链接集合与淘汰记录。"""
    if view.ref in frame.withdrawn:
        return False, REASON_WITHDRAWN, '记录被当前撤回登记表屏蔽，不能调阅'
    reason = frame.rejected.get(view.ref)
    if reason:
        return False, reason, f'被在架规则淘汰：{reason}'
    if view.edition_at is not None and view.edition_at > clock:
        return False, REASON_EDITION_FUTURE, f'点名/同族版次 {view.edition_at} 晚于查询时钟 {clock}'
    at = frame.demand.at
    if not (view.starts <= at and (view.ends is None or at < view.ends)):
        return False, 'record_window_inactive', '馆藏记录有效期不覆盖查询时刻'
    if view.ref not in delivered_refs:
        return False, REASON_NOT_DELIVERED, '未通过当前交付门槛（分数/组上限/图页凭证）'
    return True, None, None


def _query_terms_hit(view, frame):
    """该图签的标签/关键词/正文是否命中本次查询（含地名展开）的任一词元。"""
    wanted = set(frame.district_terms)
    if not wanted:
        return False
    table = {token: 0.35 for token in terms(view.details.get('field', view.label))}
    for keyword in view.keywords:
        for token in terms(keyword):
            table[token] = 1.15
    for token in terms(view.label):
        table[token] = 2.0
    return any(token in wanted for token in table)


def pair_id(pre_ref, post_ref):
    return 'errata-pair:' + '+'.join(sorted((pre_ref, post_ref)))


def slug_of(link):
    mark = link.get('catalogue_mark') if isinstance(link, dict) else None
    if mark and mark.get('shelf_slug'):
        return mark['shelf_slug']
    locator = link.get('shelf_locator') if isinstance(link, dict) else None
    if locator and locator.get('folio'):
        return f"{locator['folio']}/{link.get('ref')}"
    return link.get('ref') if isinstance(link, dict) else None


def member_dict(view, role, accessible, reason_code=None, detail=None, link=None):
    member = {
        'role': role,
        'ref': view.ref,
        'label': view.label,
        'group': view.group,
        'folio': view.folio,
        'edition_at': view.edition_at,
        'accessible': bool(accessible),
    }
    if reason_code:
        member['reason_code'] = reason_code
    if detail:
        member['detail'] = detail
    if link is not None:
        member['link'] = link
        slug = slug_of(link)
        if slug:
            member['shelf_slug'] = slug
    return member


def review_entry(view, disposition, reason_codes, detail=None):
    entry = {'ref': view.ref, 'label': view.label, 'folio': view.folio,
             'edition_at': view.edition_at, 'disposition': disposition,
             'reason_codes': list(reason_codes)}
    if detail:
        entry['detail'] = detail
    return entry


def edition_in_time(view, clock):
    # R4：版次戳记晚于查询时钟的记录不得作为配对版次（记录窗口另由 access_state 裁决）。
    return view.edition_at is None or view.edition_at <= clock


def find_counterpart(anchor, views, frame, clock, wanted_role):
    """沿血缘找互补版次。

    时间合格的最佳候选一律返回（即使当前被撤回/淘汰而不可调阅，由调用方判缺版）；
    晚于查询时刻的候选只登记为 ``excluded_future_edition``，绝不选为凑数版。
    """
    delivered_refs = {item['ref'] for item in frame.shelf_links}
    ranked = []
    reviewed = []
    for candidate in views:
        if candidate.ref == anchor.ref:
            continue
        evidence = lineage_evidence(anchor, candidate)
        if evidence['weight'] <= 0:
            continue
        ok, reason, detail = access_state(candidate, frame, clock, delivered_refs)
        time_valid = edition_in_time(candidate, clock)
        role_match = _role_match(candidate, wanted_role, anchor)
        time_order = _time_order_score(anchor, candidate, wanted_role)
        if not time_valid:
            disposition, codes = 'excluded_future_edition', [REASON_EDITION_FUTURE]
        elif ROLE_ATTACHED in candidate.tags:
            disposition, codes = 'pending_verification', [REASON_ATTACHED, REASON_SAME_NUMBER_ONLY]
        elif not ok:
            disposition, codes = 'unavailable', [reason or REASON_MEMBER_UNAVAILABLE]
        elif role_match >= 2:
            disposition, codes = 'selected_candidate', []
        else:
            disposition, codes = 'lineage_candidate', []
        entry = review_entry(candidate, disposition, codes, detail)
        entry['lineage_weight'] = evidence['weight']
        reviewed.append(entry)
        if time_valid:
            ranked.append((role_match, time_order, evidence['weight'], candidate.ref, candidate, evidence))
    ranked.sort(key=lambda item: (-item[0], -item[1], -item[2], item[3]))
    reviewed.sort(key=lambda entry: (entry['ref']))
    if not ranked:
        return None, reviewed
    return ranked[0][4], reviewed


def _role_match(view, wanted_role, anchor):
    tags = view.tags
    if wanted_role == ROLE_POST:
        if 'errata_new' in tags:
            return 2
        if ROLE_ATTACHED in tags:
            return -2
        if 'later_proof' in tags:
            return 1
        return 0
    if wanted_role == ROLE_PRE:
        if 'old_title' in tags:
            return 2
        if 'later_proof' in tags:
            return -1
        return 0
    return 0


def _time_order_score(anchor, candidate, wanted_role):
    if anchor.edition_at is None or candidate.edition_at is None:
        return 0
    delta = candidate.edition_at - anchor.edition_at
    return delta if wanted_role == ROLE_POST else -delta


def _primary_report(status, frame, clock, pre, post, links, evidence, reviewed, message=None):
    members = []
    if pre is not None:
        members.append(member_dict(pre, ROLE_PRE, pre.ref in links,
                                  None if pre.ref in links else REASON_MEMBER_UNAVAILABLE,
                                  link=links.get(pre.ref)))
    if post is not None:
        post_ok = post.ref in links
        reason = None if post_ok else REASON_MEMBER_UNAVAILABLE
        members.append(member_dict(post, ROLE_POST, post_ok, reason,
                                  link=links.get(post.ref)))
    missing = [{'role': member['role'], 'ref': member['ref'],
               'reason_code': member.get('reason_code') or REASON_MEMBER_UNAVAILABLE}
              for member in members if not member['accessible']]
    report = {
        'kind': KIND_ERRATA_PAIR,
        'status': status,
        'verdict': VERDICT_TEXT[status],
        'pair_id': pair_id(pre.ref if pre else post.ref, post.ref if post else pre.ref),
        'clock': clock,
        'map_numbers': sorted({v.folio for v in (pre, post) if v and v.folio}),
        'members': members,
        # 整对原子性：只有两侧都可调阅时才输出一对链接；缺版时 pairs.links 为空。
        'links': [member['shelf_slug'] for member in members
                  if status == PAIR_READY and member['accessible'] and member.get('shelf_slug')],
        'missing_editions': missing,
        'evidence': evidence,
        'reviewed_candidates': reviewed,
    }
    if missing:
        report['reason_codes'] = sorted({REASON_MEMBER_UNAVAILABLE, *{item['reason_code'] for item in missing}})
        report['message'] = message or '在架规则更新后任一版无法调阅，整对链接失效，原入口只报缺版'
    elif status == PAIR_READY:
        report['reason_codes'] = []
        report['message'] = '勘误前后两版均在架且证据可对勘'
    return report


def build_primary_pair(frame, views, by_ref, links, clock):
    facts = frame.demand.folio_details
    shelf_order = [item['ref'] for item in frame.shelf_links]
    delivered_views = [by_ref[ref] for ref in shelf_order if ref in by_ref]
    delivered_refs = set(links)

    named = facts.get('named_edition')
    if named:
        return build_named_pair(named, frame, views, by_ref, links, clock)

    pre = next((view for view in delivered_views if 'old_title' in view.tags), None)
    post = next((view for view in delivered_views if 'errata_new' in view.tags), None)
    if pre is None or post is None:
        chronological = sorted(delivered_views,
                               key=lambda v: (v.edition_at is None, v.edition_at or 0, v.ref))
        if len(chronological) >= 2:
            if pre is None:
                pre = chronological[0]
            if post is None:
                post = chronological[-1]

    # 两版都已作为在架链接交付：组成可对勘一对。
    if pre is not None and post is not None and pre.ref != post.ref:
        evidence = build_pair_evidence(pre, post, facts)
        if evidence['lineage_weight'] > 0 or pre.folio != post.folio or pre.tags or post.tags:
            reviewed = collect_reviewed(pre, post, views, frame, clock)
            return _primary_report(PAIR_READY, frame, clock, pre, post, links, evidence, reviewed)

    # 只有一侧在架：沿血缘找回另一侧，并按当前规则裁决可否调阅。
    anchor = pre or post
    if anchor is None:
        return None
    wanted = ROLE_POST if pre is not None else ROLE_PRE
    counterpart, reviewed = find_counterpart(anchor, views, frame, clock, wanted)
    if counterpart is None:
        report = _primary_report(PAIR_MISSING, frame, clock,
                                 anchor if wanted == ROLE_POST else None,
                                 anchor if wanted == ROLE_PRE else None,
                                 links,
                                 {'lineage': {}, 'lineage_weight': 0.0, 'page_compatibility': {}},
                                 reviewed)
        report['pair_id'] = f'{wanted}-missing:' + anchor.ref
        report['missing_editions'] = [{'role': wanted, 'ref': None,
                                       'reason_code': REASON_COUNTERPART_MISSING}]
        report['reason_codes'] = [REASON_COUNTERPART_MISSING]
        report['verdict'] = VERDICT_TEXT[PAIR_MISSING]
        report['links'] = []
        return report

    ok, reason, detail = access_state(counterpart, frame, clock, delivered_refs)
    evidence = build_pair_evidence(anchor, counterpart, facts)
    if ok:
        if wanted == ROLE_POST:
            return _primary_report(PAIR_READY, frame, clock, anchor, counterpart, links, evidence, reviewed)
        return _primary_report(PAIR_READY, frame, clock, counterpart, anchor, links, evidence, reviewed)

    # 找回了另一版但当前不可调阅（撤回/淘汰/未来版次）：整对失效，只报缺版。
    if wanted == ROLE_POST:
        report = _primary_report(PAIR_MISSING, frame, clock, anchor, counterpart, links, evidence, reviewed)
    else:
        report = _primary_report(PAIR_MISSING, frame, clock, counterpart, anchor, links, evidence, reviewed)
    mark_member_unavailable(report, counterpart.ref, reason or REASON_MEMBER_UNAVAILABLE, detail)
    if reason == REASON_EDITION_FUTURE:
        report['message'] = '点名/同族版次晚于查询时刻，不能以邻近版凑数；整对不报在架链接'
    return report


def mark_member_unavailable(report, ref, reason, detail=None):
    for member in report.get('members', []):
        if member.get('ref') == ref:
            member['accessible'] = False
            member['reason_code'] = reason
            if detail:
                member['detail'] = detail
    report['missing_editions'] = [
        {'role': member['role'], 'ref': member['ref'],
         'reason_code': member.get('reason_code') or REASON_MEMBER_UNAVAILABLE}
        for member in report['members'] if not member['accessible']
    ]
    codes = {REASON_MEMBER_UNAVAILABLE}
    codes.update(item['reason_code'] for item in report['missing_editions'])
    report['reason_codes'] = sorted(codes)
    report['status'] = PAIR_MISSING
    report['verdict'] = VERDICT_TEXT[PAIR_MISSING]
    # 任一版不可调阅，整对链接失效：保留成员级链接供诊断，但对级 links 为空。
    report['links'] = []
    report['message'] = report.get('message') or '在架规则更新后任一版无法调阅，整对链接失效，原入口只报缺版'


def build_named_pair(named, frame, views, by_ref, links, clock):
    named_view = resolve_named_edition(named, views)
    if named_view is None:
        return {
            'kind': KIND_ERRATA_PAIR,
            'status': PAIR_MISSING,
            'verdict': VERDICT_TEXT[PAIR_MISSING],
            'pair_id': 'named-edition:' + str(named),
            'clock': clock,
            'named_edition': named,
            'members': [],
            'links': [],
            'missing_editions': [{'role': ROLE_NAMED, 'ref': None,
                                  'reason_code': REASON_EDITION_MISSING, 'detail': f'台账中找不到点名版次 {named}'}],
            'reason_codes': [REASON_EDITION_MISSING],
            'reviewed_candidates': [],
            'message': '点名的版次缺失，不能拿邻近版凑数，原入口只报缺版',
        }
    ok, reason, detail = access_state(named_view, frame, clock, set(links))
    if not ok:
        reviewed = collect_reviewed(named_view, None, views, frame, clock)
        report = _primary_report(PAIR_MISSING, frame, clock, None, named_view, links,
                                 {'lineage': {}, 'lineage_weight': 0.0, 'page_compatibility': {}}, reviewed)
        report['named_edition'] = named
        report['pair_id'] = 'named-edition:' + named_view.ref
        report['missing_editions'] = [{'role': ROLE_NAMED, 'ref': named_view.ref,
                                       'reason_code': reason or REASON_MEMBER_UNAVAILABLE, 'detail': detail}]
        report['reason_codes'] = sorted({reason or REASON_MEMBER_UNAVAILABLE})
        report['message'] = '点名的版次晚于查询时刻或当前无法调阅，不能拿邻近版凑数'
        return report
    # 点名版次可用：仍需找到勘误对的另一侧；找不到/不可用则整对缺版。
    if 'old_title' in named_view.tags:
        wanted = ROLE_POST
    elif 'errata_new' in named_view.tags:
        wanted = ROLE_PRE
    else:
        wanted = ROLE_POST
    counterpart, reviewed = find_counterpart(named_view, views, frame, clock, wanted)
    if counterpart is None:
        report = _primary_report(PAIR_MISSING, frame, clock, named_view, None, links,
                                 {'lineage': {}, 'lineage_weight': 0.0, 'page_compatibility': {}}, reviewed)
        report['missing_editions'] = [{'role': wanted, 'ref': None,
                                       'reason_code': REASON_COUNTERPART_MISSING}]
        report['reason_codes'] = [REASON_COUNTERPART_MISSING]
        return report
    ok2, reason2, _ = access_state(counterpart, frame, clock, set(links))
    evidence = build_pair_evidence(named_view, counterpart, frame.demand.folio_details)
    if not ok2:
        if wanted == ROLE_POST:
            return _primary_report(PAIR_MISSING, frame, clock, named_view, counterpart, links, evidence, reviewed)
        return _primary_report(PAIR_MISSING, frame, clock, counterpart, named_view, links, evidence, reviewed)
    pre, post = (named_view, counterpart) if wanted == ROLE_POST else (counterpart, named_view)
    return _primary_report(PAIR_READY, frame, clock, pre, post, links, evidence, reviewed)


def resolve_named_edition(named, views):
    named = str(named).strip()
    for view in views:
        if named == view.ref:
            return view
    for view in views:
        if named == str(view.edition_at):
            return view
    for view in views:
        if named in view.label or view.label in named:
            return view
    token_hits = [view for view in views if named in view.folio or named in view.group]
    return token_hits[0] if token_hits else None


def build_pair_evidence(pre, post, facts):
    lineage = lineage_evidence(pre, post)
    pre_page = page_compatibility(pre, facts)
    post_page = page_compatibility(post, facts)
    return {
        'lineage': lineage['signals'],
        'lineage_weight': lineage['weight'],
        'edition_order': [{'ref': pre.ref, 'edition_at': pre.edition_at, 'role': ROLE_PRE},
                          {'ref': post.ref, 'edition_at': post.edition_at, 'role': ROLE_POST}],
        'page_compatibility': {
            'pre_ok': pre_page['ok'], 'post_ok': post_page['ok'],
            'pre_gaps': pre_page['gaps'], 'post_gaps': post_page['gaps'],
            'checks': pre_page['checks'] + post_page['checks'],
        },
    }


def collect_reviewed(primary_pre, primary_post, views, frame, clock):
    """把同图号/血缘邻接但未入选的记录逐条登记处置，保证记录不丢失。"""
    anchors = [v for v in (primary_pre, primary_post) if v is not None]
    anchor_refs = {v.ref for v in anchors}
    reviewed = []
    seen = set()
    for anchor in anchors:
        for candidate in views:
            if candidate.ref == anchor.ref or candidate.ref in anchor_refs or candidate.ref in seen:
                continue
            evidence = lineage_evidence(anchor, candidate)
            if evidence['weight'] <= 0:
                continue
            seen.add(candidate.ref)
            ok, reason, detail = access_state(candidate, frame, clock, {item['ref'] for item in frame.shelf_links})
            if reason == REASON_EDITION_FUTURE:
                disposition, codes = 'excluded_future_edition', [REASON_EDITION_FUTURE]
            elif ROLE_ATTACHED in candidate.tags:
                disposition, codes = 'pending_verification', [REASON_ATTACHED, REASON_SAME_NUMBER_ONLY]
            elif not ok:
                disposition, codes = 'unavailable', [reason or REASON_MEMBER_UNAVAILABLE]
            else:
                disposition, codes = 'lineage_neighbor', []
            entry = review_entry(candidate, disposition, codes, detail)
            entry['lineage_weight'] = evidence['weight']
            reviewed.append(entry)
    reviewed.sort(key=lambda entry: entry['ref'])
    return reviewed


def build_number_reviews(frame, views, links, clock, primary):
    """同图号聚类：只有图号相同、缺少同一图页证据的附页/异页候选 → 待核报告。"""
    facts = frame.demand.folio_details
    clusters = defaultdict(list)
    for view in views:
        if view.folio:
            clusters[view.folio].append(view)
    primary_refs = set()
    if primary:
        primary_refs.update(member['ref'] for member in primary.get('members', []) if member.get('ref'))
    reviews = []
    for number in sorted(clusters):
        cluster = sorted(clusters[number], key=lambda v: v.ref)
        if len(cluster) < 2:
            continue
        connected = any(
            view.ref in links or number == facts.get('folio_hint') or _query_terms_hit(view, frame)
            for view in cluster
        )
        if not connected:
            continue
        for index, anchor in enumerate(cluster):
            for candidate in cluster[index + 1:]:
                if {anchor.ref, candidate.ref} <= primary_refs:
                    continue
                if anchor.ref > candidate.ref:
                    anchor, candidate = candidate, anchor
                # 未来版次由 R4 路径登记为排除项，不在此标待核。
                future_member = next((v for v in (anchor, candidate)
                                      if v.edition_at is not None and v.edition_at > clock), None)
                if future_member is not None:
                    continue
                evidence = lineage_evidence(anchor, candidate)
                page = page_compatibility(candidate, facts)
                strong_same_page = bool(evidence['signals'].get('shared_location_code')
                                        or evidence['signals'].get('shared_print_batch')) and page['ok']
                codes = []
                if ROLE_ATTACHED in candidate.tags or ROLE_ATTACHED in anchor.tags:
                    codes.append(REASON_ATTACHED)
                if not page['ok']:
                    codes.append(REASON_PAGE_MISMATCH)
                if strong_same_page and not codes:
                    continue
                codes.insert(0, REASON_SAME_NUMBER_ONLY)
                subject = candidate if ROLE_ATTACHED in candidate.tags or not page['ok'] else anchor
                other = anchor if subject is candidate else candidate
                ok_subject, reason_subject, detail_subject = access_state(
                    subject, frame, clock, set(links))
                ok_anchor, reason_anchor, detail_anchor = access_state(
                    other, frame, clock, set(links))
                report = {
                    'kind': KIND_NUMBER_REVIEW,
                    'status': PAIR_PENDING,
                    'verdict': VERDICT_TEXT[PAIR_PENDING],
                    'pair_id': f'same-number:{number}:{other.ref}/{subject.ref}',
                    'map_number': number,
                    'clock': clock,
                    'members': [
                        member_dict(other, ROLE_ANCHOR, ok_anchor,
                                    reason_anchor if not ok_anchor else None,
                                    detail_anchor, link=links.get(other.ref)),
                        member_dict(subject, ROLE_ATTACHED if ROLE_ATTACHED in subject.tags else 'same_number_candidate',
                                    ok_subject, reason_subject if not ok_subject else None,
                                    detail_subject, link=links.get(subject.ref)),
                    ],
                    'links': [slug_of(links[other.ref])] if other.ref in links else [],
                    'reason_codes': sorted(set(codes)),
                    'evidence': {'lineage': evidence['signals'], 'lineage_weight': evidence['weight'],
                                 'same_page_confirmed': strong_same_page, 'page_gaps': page['gaps'],
                                 'page_checks': page['checks']},
                    'evidence_gaps': page['gaps'],
                    # 原馆藏记录原样保留：待核不删记录、不合并改写。
                    'catalog_record': subject.record,
                    'message': '图号相同但缺少同一图页证据，标记为待核结果；原馆藏记录保留，不参与配对凑数',
                }
                reviews.append(report)
    reviews.sort(key=lambda report: report['pair_id'])
    return reviews


def annotate_delivered_links(frame, reports):
    by_ref = {item['ref']: item for item in frame.shelf_links}
    for report in reports:
        if report['kind'] != KIND_ERRATA_PAIR:
            continue
        for member in report.get('members', []):
            ref = member.get('ref')
            link = by_ref.get(ref)
            if link is not None:
                link['errata_pair'] = {
                    'pair_id': report['pair_id'],
                    'status': report['status'],
                    'verdict': report['verdict'],
                    'role': member['role'],
                }


def summarize(reports, clock):
    primary = [report for report in reports if report['kind'] == KIND_ERRATA_PAIR]
    pending_reviews = [report for report in reports if report['kind'] == KIND_NUMBER_REVIEW]
    primary_statuses = [report['status'] for report in primary]
    if PAIR_MISSING in primary_statuses:
        decision = 'errata_pair_missing_edition'
    elif PAIR_READY in primary_statuses:
        decision = 'errata_pair_ready'
    elif PAIR_PENDING in primary_statuses:
        decision = 'errata_pair_pending_verification'
    elif pending_reviews:
        decision = 'errata_pair_pending_verification'
    else:
        decision = 'errata_pair_none'
    missing_refs = sorted({
        item['ref'] for report in primary if report['status'] == PAIR_MISSING
        for item in report.get('missing_editions', []) if item.get('ref')
    })
    pending_refs = sorted({
        report['members'][-1]['ref'] for report in pending_reviews if report.get('members')
    })
    return {
        'decision': decision,
        'clock': clock,
        'pair_reports': len(primary),
        'ready_pairs': sum(1 for status in primary_statuses if status == PAIR_READY),
        'pending_verification': len(pending_reviews),
        'missing_edition_pairs': sum(1 for status in primary_statuses if status == PAIR_MISSING),
        'missing_refs': missing_refs,
        'pending_refs': pending_refs,
        'rule': 'errata-pair/v1',
    }


def assemble(frame, cards):
    views = [PairView.from_card(card) for card in cards]
    by_ref = {view.ref: view for view in views}
    links = {item['ref']: item for item in frame.shelf_links}
    clock = reference_clock(frame)

    reports = []
    primary = build_primary_pair(frame, views, by_ref, links, clock)
    if primary is not None:
        reports.append(primary)
    reports.extend(build_number_reviews(frame, views, links, clock, primary))

    annotate_delivered_links(frame, reports)
    frame.shelf_trace['errata_pair'] = summarize(reports, clock)
    frame.errata_pairs = reports
    return reports
