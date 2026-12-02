"""勘误前后两版对勘配对的业务回归。

覆盖任务规则：
- R1/R2 旧题名只召回一版时，沿馆藏血缘找回改了题名的另一版，得到一对在架链接；
- R3 同图号附页缺少同一图页证据时标 ``pending_verification``（待核），记录保留；
- R4 点名版次晚于查询时刻或缺失时，不拿邻近版凑数；
- R5 在架规则更新后任一版无法调阅，整对链接失效，入口只报 ``missing_edition``（缺版）。
"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from gazetteamend.schema import FolioInquiry, ShelfReview, encode
from gazetteamend.errata_pair import service as pair_service
from gazetteamend.errata_pair import linkage
from gazetteamend.cli import SAMPLES, trace_case
from gazetteamend.desk import GazetteDesk

DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'gazette_shelf.json').read_text(encoding='utf-8'))
CLOCK = DATA['demand']['at']


def card_row(ref, label, *, folio='MAP-1', location='LOC-1', districts=('east',),
             edition_at=19900, starts=19000, ends=None, group='north',
             keywords=('河街图页', '渡口'), field=None, quality=0.8, **extra):
    row = {
        'ref': ref,
        'label': label,
        'group': group,
        'field': field or label,
        'keywords': list(keywords),
        'starts': starts,
        'ends': ends,
        'quality': quality,
        'location_code': location,
        'districts': list(districts),
        'folio': folio,
        'edition_at': edition_at,
        'shelf_from': edition_at - 2,
        'shelf_until': edition_at + 100,
        'folio_ratio': 80.0,
        'east_extent': 4.0,
        'revision_gap': 8.0,
    }
    row.update(extra)
    return row


def make_frame(at=CLOCK, facts=None, query='东埠 候船 渡埠图', scope='desk'):
    request = {'query': query, 'at': at, 'actor': 'operator', 'scope': scope, 'limit': 20,
               'facts': {'district': 'east', 'as_of': at, 'year_at': at, **(facts or {})}}
    return ShelfReview(FolioInquiry.parse(request))


def delivered_link(row, role_stamp=None):
    stamp = role_stamp if role_stamp is not None else row['edition_at']
    return {
        'ref': row['ref'],
        'label': row['label'],
        'group': row['group'],
        'score': 2.0,
        'signals': {'rank_fusion': 2.0},
        'districts': tuple(row['districts']),
        'folio': row['folio'],
        'edition_stamp': stamp,
        'itinerary': {'opens': row['shelf_from'], 'start': row['shelf_from'],
                      'finish': row['shelf_from'] + 30, 'deadline': row['shelf_until']},
        'recall': ('term', 'errata_lineage'),
        'criteria': {},
        'shelf_locator': {'folio': row['folio'], 'figure': row['ref'],
                          'shelf_window': {'start': row['shelf_from'], 'finish': row['shelf_from'] + 30,
                                           'deadline': row['shelf_until']}},
        'catalogue_mark': {'shelf_slug': f"{row['folio']}/{row['ref']}",
                           'issuance': stamp, 'desk': 'desk'},
    }


def primary_report(frame):
    primaries = [p for p in frame.errata_pairs if p['kind'] == 'errata_pair']
    assert len(primaries) == 1, frame.errata_pairs
    return primaries[0]


class TestErrataPairEngine(TestCase):
    def test_ready_pair_joins_old_title_and_retitled_errata_edition(self):
        # R1/R2：旧题名版与改了题名的勘误新版是一对，两侧都有在架链接。
        old = card_row('old-edition', '旧河街渡口索引图', folio='second-family', location='focus-b',
                       group='south', edition_at=19982, quality=0.76)
        new = card_row('new-errata', '东埠二卷渡埠勘误图', folio='east-v2', location='focus-a',
                       edition_at=19988, quality=0.86)
        frame = make_frame()
        frame.shelf_links = [delivered_link(new), delivered_link(old)]
        pair_service.evaluate(frame, [old, new])

        report = primary_report(frame)
        self.assertEqual(report['status'], linkage.PAIR_READY)
        self.assertEqual(report['verdict'], '可对勘')
        by_role = {member['role']: member for member in report['members']}
        self.assertEqual(by_role['pre_errata']['ref'], 'old-edition')
        self.assertEqual(by_role['post_errata']['ref'], 'new-errata')
        self.assertEqual(report['links'], ['second-family/old-edition', 'east-v2/new-errata'])
        self.assertEqual(frame.shelf_trace['errata_pair']['decision'], 'errata_pair_ready')
        # 交付结果上带有配对标注，入口的每条在架链接都知道自己属于哪一对。
        self.assertEqual(frame.shelf_links[0]['errata_pair']['pair_id'], report['pair_id'])
        encode(frame.errata_pairs)  # 网关编码必须可序列化

    def test_same_number_attached_folio_is_pending_and_record_retained(self):
        # R3：与勘误新版同图号、同架位的“附页”缺少同一图页证据 → 待核，原记录保留。
        anchor = card_row('map-main', '东埠二卷渡埠勘误图', folio='MAP-EAST', location='LOC-A',
                          edition_at=19988)
        attached = card_row('map-appendix', '东埠新河段附页', folio='MAP-EAST', location='LOC-A',
                            districts=('other',), edition_at=19968, quality=0.59,
                            revision_gap=10.0)
        old = card_row('map-old', '旧河街渡口索引图', folio='MAP-OLD', location='LOC-B',
                       group='south', edition_at=19982)
        rows = [anchor, attached, old]
        frame = make_frame(facts={'max_revision_gap': 8.0})
        frame.rejected['map-appendix'] = 'district_mismatch'
        frame.shelf_links = [delivered_link(anchor), delivered_link(old)]
        pair_service.evaluate(frame, rows)

        primary = primary_report(frame)
        self.assertEqual(primary['status'], linkage.PAIR_READY)
        pair_refs = {m['ref'] for m in primary['members']}
        self.assertNotIn('map-appendix', pair_refs)

        reviews = [p for p in frame.errata_pairs if p['kind'] == 'same_number_review']
        self.assertEqual(len(reviews), 1)
        review = reviews[0]
        self.assertEqual(review['status'], linkage.PAIR_PENDING)
        self.assertEqual(review['verdict'], '待核')
        self.assertEqual(review['map_number'], 'MAP-EAST')
        self.assertIn(linkage.REASON_SAME_NUMBER_ONLY, review['reason_codes'])
        self.assertIn(linkage.REASON_ATTACHED, review['reason_codes'])
        # 待核结果携带原版馆藏记录，且输入行未被改写/删除。
        self.assertEqual(review['catalog_record']['ref'], 'map-appendix')
        self.assertEqual(review['catalog_record']['label'], '东埠新河段附页')
        self.assertEqual(rows[1]['ref'], 'map-appendix')
        self.assertIn('map-appendix', frame.shelf_trace['errata_pair']['pending_refs'])
        encode(frame.errata_pairs)

    def test_named_future_edition_is_not_substituted_by_neighbor(self):
        # R4：点名的版次晚于查询时刻 → 缺版（未来），不得用同族邻近旧版凑数。
        old = card_row('family-old', '旧河街渡口索引图', folio='FAMILY', location='LOC-B',
                       group='south', edition_at=19982)
        future = card_row('family-future', '第二校本图签', folio='FAMILY', location='LOC-A',
                          edition_at=20062, starts=20080)
        frame = make_frame(facts={'named_edition': 'family-future'})
        frame.shelf_links = [delivered_link(old)]
        pair_service.evaluate(frame, [old, future])

        primary = primary_report(frame)
        self.assertEqual(primary['status'], linkage.PAIR_MISSING)
        self.assertEqual(primary['verdict'], '缺版')
        missing = primary['missing_editions']
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]['ref'], 'family-future')
        self.assertEqual(missing[0]['reason_code'], linkage.REASON_EDITION_FUTURE)
        self.assertEqual(primary['links'], [])
        # 邻近旧版没有被当作点名版次的替代成员塞进配对。
        self.assertFalse(any(m['ref'] == 'family-old' and m['role'] == linkage.ROLE_NAMED
                              for m in primary['members']))
        self.assertEqual(frame.shelf_trace['errata_pair']['decision'],
                         'errata_pair_missing_edition')

    def test_named_missing_edition_reports_missing_without_substitute(self):
        # R4：点名版次在台账中缺失 → named_edition_missing。
        old = card_row('family-old', '旧河街渡口索引图', folio='FAMILY', edition_at=19982)
        frame = make_frame(facts={'named_edition': 'no-such-edition'})
        frame.shelf_links = [delivered_link(old)]
        pair_service.evaluate(frame, [old])
        primary = primary_report(frame)
        self.assertEqual(primary['status'], linkage.PAIR_MISSING)
        self.assertEqual(primary['missing_editions'][0]['reason_code'],
                         linkage.REASON_EDITION_MISSING)

    def test_named_new_edition_still_pairs_old_side_with_correct_roles(self):
        # 点名的是勘误后新版时，仍沿血缘找回旧题名版，且前后角色不颠倒。
        old = card_row('named-old', '旧河街渡口索引图', folio='F-OLD', location='L-B',
                       group='south', edition_at=19982)
        new = card_row('named-new', '东埠二卷渡埠勘误图', folio='F-NEW', location='L-A',
                       edition_at=19988)
        frame = make_frame(facts={'named_edition': 'named-new'})
        frame.shelf_links = [delivered_link(new), delivered_link(old)]
        pair_service.evaluate(frame, [old, new])
        primary = primary_report(frame)
        self.assertEqual(primary['status'], linkage.PAIR_READY)
        roles = {m['ref']: m['role'] for m in primary['members']}
        self.assertEqual(roles['named-old'], linkage.ROLE_PRE)
        self.assertEqual(roles['named-new'], linkage.ROLE_POST)

    def test_withdrawn_member_voids_whole_pair_and_reports_missing(self):
        # R5：在架规则更新（撤回）后任一版无法调阅 → 整对失效，只报缺版。
        old = card_row('pair-old', '旧河街渡口索引图', folio='MAP-OLD', location='LOC-B',
                       group='south', edition_at=19982)
        new = card_row('pair-new', '东埠二卷渡埠勘误图', folio='MAP-NEW', location='LOC-A',
                       edition_at=19988)
        frame = make_frame()
        frame.withdrawn.add('pair-new')
        # 撤回在 map_cards 可见性阶段就被过滤，因此不在 rejected 计数里。
        frame.shelf_links = [delivered_link(old)]
        pair_service.evaluate(frame, [old, new])

        primary = primary_report(frame)
        self.assertEqual(primary['status'], linkage.PAIR_MISSING)
        self.assertEqual(primary['links'], [])
        missing = primary['missing_editions'][0]
        self.assertEqual(missing['ref'], 'pair-new')
        self.assertEqual(missing['reason_code'], linkage.REASON_WITHDRAWN)
        post = next(m for m in primary['members'] if m['role'] == linkage.ROLE_POST)
        self.assertFalse(post['accessible'])
        self.assertEqual(post['reason_code'], linkage.REASON_WITHDRAWN)
        # 幸存的旧版链接仍保留在成员级诊断与扁平 result 中，但不构成有效对级链接。
        self.assertTrue(any(m['ref'] == 'pair-old' and m['accessible'] for m in primary['members']))
        summary = frame.shelf_trace['errata_pair']
        self.assertEqual(summary['decision'], 'errata_pair_missing_edition')
        self.assertEqual(summary['missing_refs'], ['pair-new'])
        encode(frame.errata_pairs)

    def test_pipeline_rejection_reason_propagates_to_missing_pair(self):
        old = card_row('pair-old', '旧河街渡口索引图', folio='MAP-OLD', edition_at=19982)
        new = card_row('pair-new', '东埠二卷渡埠勘误图', folio='MAP-NEW', edition_at=19988)
        frame = make_frame()
        frame.rejected['pair-new'] = 'folio_retracted'
        frame.shelf_links = [delivered_link(old)]
        pair_service.evaluate(frame, [old, new])
        primary = primary_report(frame)
        self.assertEqual(primary['status'], linkage.PAIR_MISSING)
        self.assertEqual(primary['missing_editions'][0]['reason_code'], 'folio_retracted')


class TestSampleTimelinePairScenario(TestCase):
    """用随仓库的可重放样本锁定“初始在架一对 → 规则更新撤回 → 回滚复查仍缺版”。"""

    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.desk = GazetteDesk(Path(root.name) / 'pair.sqlite3')
        self.sample = json.loads(SAMPLES.read_text(encoding='utf-8'))

    def test_normal_lookup_delivers_ready_pair_and_keeps_appendix_pending(self):
        self.desk.publish(self.sample['seed'])
        out = self.desk.lookup(self.sample['demand'])
        reports = out['pairs']
        primary = [p for p in reports if p['kind'] == 'errata_pair']
        self.assertEqual(len(primary), 1)
        pair = primary[0]
        self.assertEqual(pair['status'], 'ready')
        self.assertEqual({m['ref'] for m in pair['members']},
                         {'replacement-a', 'replacement-b'})
        roles = {m['ref']: m['role'] for m in pair['members']}
        self.assertEqual(roles['replacement-b'], 'pre_errata')
        self.assertEqual(roles['replacement-a'], 'post_errata')
        self.assertEqual(set(pair['links']),
                         {'east-v2/replacement-a', 'second-family/replacement-b'})
        # 附页 replacement-c 被标待核且原记录在报告中保留。
        reviews = [p for p in reports if p['kind'] == 'same_number_review']
        self.assertEqual(len(reviews), 1)
        review = reviews[0]
        self.assertEqual(review['status'], 'pending_verification')
        self.assertEqual(review['map_number'], 'east-v2')
        self.assertEqual(review['catalog_record']['ref'], 'replacement-c')
        self.assertIn('replacement-c', out['context']['errata_pair']['pending_refs'])
        # 未来版次 replacement-d 被登记为排除项，没有被拿来凑对。
        reviewed = {(e['ref'], e['disposition']) for e in pair['reviewed_candidates']}
        self.assertIn(('replacement-d', 'excluded_future_edition'), reviewed)
        self.assertTrue(all(p['status'] != 'ready' or 'replacement-d' not in
                            {m.get('ref') for m in p.get('members', [])} for p in reports))
        encode(out)

    def test_rule_update_withdrawal_voids_pair_and_entry_reports_missing(self):
        record = trace_case(self.desk, self.sample)
        for stage in ('degraded', 'recheck'):
            out = record[stage]
            self.assertEqual(out['context']['errata_pair']['decision'],
                             'errata_pair_missing_edition')
            primary = [p for p in out['pairs'] if p['kind'] == 'errata_pair'][0]
            self.assertEqual(primary['status'], 'missing_edition')
            self.assertEqual(primary['links'], [])
            missing_refs = {item['ref'] for item in primary['missing_editions']}
            self.assertIn('replacement-a', missing_refs)
            reason = next(item['reason_code'] for item in primary['missing_editions']
                          if item['ref'] == 'replacement-a')
            self.assertEqual(reason, 'withdrawn')
            # 扁平入口结果仍保留可访问的旧版馆藏记录，但撤回版绝不出现在 result 中。
            self.assertNotIn('replacement-a', {r['ref'] for r in out['result']})
            self.assertIn('replacement-b', {r['ref'] for r in out['result']})
            encode(out)
        # 回滚到版本 1 不会恢复当前撤回状态（撤回登记受保护、继续生效）。
        self.assertIn('replacement-a', self.desk.status()['withdrawn'])

    def test_old_title_query_recovers_retitled_counterpart(self):
        # R2 的端到端路径：旧题名查询原本只召回 replacement-b，
        # 血缘召回通道找回改了题名的 replacement-a 并组成在架一对。
        self.desk.publish(self.sample['seed'])
        old_title_request = {
            'query': '旧河街渡口索引图', 'at': CLOCK, 'actor': 'operator', 'scope': 'desk', 'limit': 5,
            'facts': {'district': 'east', 'folio_hint': 'second-family',
                      'as_of': CLOCK, 'year_at': CLOCK, 'requested_scale': 80.0,
                      'queried_east_extent': 4.0, 'max_revision_gap': 8.0},
        }
        out = self.desk.lookup(old_title_request)
        self.assertEqual(out['context']['recall']['errata_lineage'], 2)
        self.assertEqual({r['ref'] for r in out['result']},
                         {'replacement-a', 'replacement-b'})
        pair = [p for p in out['pairs'] if p['kind'] == 'errata_pair'][0]
        self.assertEqual(pair['status'], 'ready')
        self.assertEqual({m['ref'] for m in pair['members']},
                         {'replacement-a', 'replacement-b'})

    def test_lookup_response_always_carries_pairs_section(self):
        self.desk.publish(self.sample['seed'])
        out = self.desk.lookup(self.sample['demand'])
        self.assertIsInstance(out['pairs'], list)
        self.assertIn('errata_pair', out['context'])
