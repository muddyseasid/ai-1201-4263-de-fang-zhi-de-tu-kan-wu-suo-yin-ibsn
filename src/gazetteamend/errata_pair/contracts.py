"""勘误前后两版的对勘配对契约。

图签检索入口（``locate-folio``）在既有召回、裁决与交付流水线之后，
把同一幅地图勘误前的旧题名版与勘误后的新版组成一对可对勘的在架链接。

业务边界（与任务规则一一对应）：

- 旧题名只召回一版时，沿馆藏血缘找回改了题名的另一版（R2）；
- 同图号下的附页只有图号相同、缺少同一图页证据时，标 ``pending_verification``
  （待核），原馆藏记录原样保留（R3）；
- 点名版次晚于查询时刻或缺失时，不拿邻近版凑数（R4）；
- 在架规则更新后任一版无法调阅，整对链接失效，入口只报 ``missing_edition``（缺版）（R5）。
"""

from dataclasses import dataclass

PAIR_READY = 'ready'
PAIR_PENDING = 'pending_verification'
PAIR_MISSING = 'missing_edition'

KIND_ERRATA_PAIR = 'errata_pair'
KIND_NUMBER_REVIEW = 'same_number_review'

ROLE_PRE = 'pre_errata'
ROLE_POST = 'post_errata'
ROLE_ATTACHED = 'attached_folio'
ROLE_ANCHOR = 'anchor'
ROLE_NAMED = 'named_edition'

VERDICT_TEXT = {
    PAIR_READY: '可对勘',
    PAIR_PENDING: '待核',
    PAIR_MISSING: '缺版',
}

# 题名角色标记：只做确定性的中文业务词识别，顺序即优先级。
OLD_TITLE_MARKERS = ('旧河街', '旧题名', '旧题', '旧版', '原版', '初版', '旧')
ERRATA_MARKERS = ('勘误', '更正', '订正', '校订', '修订', '修正')
ATTACHED_MARKERS = ('附页', '附图', '插页', '附件页', '别页', '附册', '别册', '夹页')
LATER_EDITION_MARKERS = ('校本', '校样', '二校', '三校', '再版', '续编', '新版')

# 配对/待核原因码，供回归测试与值守诊断稳定引用。
REASON_SAME_NUMBER_ONLY = 'same_map_number_without_same_page_evidence'
REASON_ATTACHED = 'attached_folio_marker'
REASON_PAGE_MISMATCH = 'page_spec_mismatch'
REASON_EDITION_FUTURE = 'edition_later_than_query'
REASON_EDITION_MISSING = 'named_edition_missing'
REASON_COUNTERPART_MISSING = 'counterpart_edition_missing'
REASON_WITHDRAWN = 'withdrawn'
REASON_MEMBER_UNAVAILABLE = 'pair_member_unavailable'
REASON_NOT_DELIVERED = 'not_delivered_under_shelf_rules'


def role_tags(label):
    tags = set()
    if not isinstance(label, str):
        return frozenset()
    if any(marker in label for marker in ATTACHED_MARKERS):
        tags.add(ROLE_ATTACHED)
    if any(marker in label for marker in ERRATA_MARKERS):
        tags.add('errata_new')
    if any(marker in label for marker in OLD_TITLE_MARKERS):
        tags.add('old_title')
    if any(marker in label for marker in LATER_EDITION_MARKERS):
        tags.add('later_proof')
    return frozenset(tags)


@dataclass(frozen=True, slots=True)
class PairView:
    """配对引擎使用的图签只读视图，字段全部来自已发布的 map_cards 记录。"""

    ref: str
    label: str
    group: str
    folio: str | None
    location_code: str | None
    districts: tuple[str, ...]
    keywords: tuple[str, ...]
    aliases: tuple[str, ...]
    edition_at: int | None
    starts: int
    ends: int | None
    batch: str | None
    tags: frozenset[str]
    details: dict
    record: dict

    @classmethod
    def from_card(cls, card):
        details = card.folio_details
        trace = details.get('source_trace')
        batch = trace.get('batch') if isinstance(trace, dict) else None
        districts = details.get('districts', ()) or ()
        aliases = details.get('secondary_aliases', ()) or ()
        edition = details.get('edition_at')
        return cls(
            ref=card.ref,
            label=card.label,
            group=card.group,
            folio=details.get('folio'),
            location_code=details.get('location_code'),
            districts=tuple(districts),
            keywords=tuple(card.keywords),
            aliases=tuple(aliases),
            edition_at=edition if isinstance(edition, int) else None,
            starts=card.starts,
            ends=card.ends,
            batch=batch,
            tags=role_tags(card.label),
            details=dict(details),
            record=card.dump(),
        )
