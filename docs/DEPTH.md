# 规则和回归索引

## 功能模块

| 模块 | 使用者动作 | 入口 | 核心文件 | 回归测试 |
|---|---|---|---|---|
| M1 placename_normalizer | 组合词条按业务域和有效期解析，再沿别名展开。 | `placename_normalizer.service` | `src/gazetteamend/placename_normalizer/rewrite.py` `src/gazetteamend/placename_normalizer/contracts.py` | `tests/test_placename_normalizer.py` |
| M2 map_cards | 维护倒排索引，并把业务域的独立召回与词语召回做秩融合。 | `map_cards.service` | `src/gazetteamend/map_cards/retrieval.py` `src/gazetteamend/map_cards/contracts.py` | `tests/test_map_cards.py` |
| M3 district_boundaries | 用行政区沿革别名校验图页地理范围 | `district_boundaries.service` | `src/gazetteamend/district_boundaries/decisions.py` `src/gazetteamend/district_boundaries/contracts.py` | `tests/test_district_boundaries.py` |
| M4 folio_lineage | 同一图号只保留查询时已勘误的新版 | `folio_lineage.service` | `src/gazetteamend/folio_lineage/decisions.py` `src/gazetteamend/folio_lineage/contracts.py` | `tests/test_folio_lineage.py` |
| M5 publication_window | 发布和下架的年款查询窗口相交 | `publication_window.service` | `src/gazetteamend/publication_window/decisions.py` `src/gazetteamend/publication_window/contracts.py` | `tests/test_publication_window.py` |
| M6 retraction_registry | 屏蔽撤回的重制图签以及版本组 | `retraction_registry.service` | `src/gazetteamend/retraction_registry/decisions.py` `src/gazetteamend/retraction_registry/contracts.py` | `tests/test_retraction_registry.py` |
| M7 map_locator | 按交付门槛生成业务动作，附参考数据和诊断。 | `map_locator.service` | `src/gazetteamend/map_locator/publication.py` `src/gazetteamend/map_locator/contracts.py` | `tests/test_map_locator.py` |
| M8 errata_pair | 检索入口把勘误前后两版组成可对勘一对；血缘找回改题名版，同图号附页标待核，缺版整对失效。查询侧只读装配，不占发布表。 | `errata_pair.service` | `src/gazetteamend/errata_pair/linkage.py` `src/gazetteamend/errata_pair/contracts.py` `src/gazetteamend/map_cards/retrieval.py`（`lineage_lane`） | `tests/test_errata_pair_regression.py` |

## 边界回归

| 编号 | 业务边界 | 处理位置 | 测试 |
|---|---|---|---|
| TRAP-54 | 更新词条后下一次检索使用新展开。 | `src/gazetteamend/placename_normalizer/rewrite.py` | `tests/test_placename_normalizer.py::TestBusinessRules::test_replacement_drops_previous_expansion` |
| TRAP-50 | 两个召回通道用名次合并，重复候选未重复占位。 | `src/gazetteamend/map_cards/retrieval.py` | `tests/test_map_cards.py::TestBusinessRules::test_reciprocal_ranking` |
| TRAP-42 | 未来版本及撤回记录被排除。 | `src/gazetteamend/map_cards/retrieval.py` | `tests/test_map_cards.py::TestBusinessRules::test_visibility_clock` |
| TRAP-43 | 没有可交付候选时给出空动作和原因。 | `src/gazetteamend/map_locator/publication.py` | `tests/test_map_locator.py::TestBusinessRules::test_empty_decision` |
| TRAP-53 | 同条业务记录重放时其他写请求不会改写结果；重排在预期版本中确定。 | `src/gazetteamend/desk.py` | `tests/test_release_lifecycle.py::TestReleaseLifecycle::test_request_does_not_inherit_previous_candidates` |
| TRAP-26 | 两个调用方不能用同一旧版本各自推进发布。 | `src/gazetteamend/desk.py` | `tests/test_release_lifecycle.py::TestReleaseLifecycle::test_stale_revision_does_not_publish` |
| TRAP-14 | 同一批内重复业务键被一并隔离。 | `src/gazetteamend/placename_normalizer/service.py` | `tests/test_placename_normalizer.py::TestBusinessRules::test_reject_duplicate_references` |
| TRAP-23 | 档期结束端点不能排入新任务。 | `src/gazetteamend/publication_window/decisions.py` | `tests/test_publication_window.py::TestBusinessRules::test_exclusive_end` |
| TRAP-55 | 旧题名只召回一版时，血缘通道找回改了题名的另一版并组成在架一对。 | `src/gazetteamend/map_cards/retrieval.py` `src/gazetteamend/errata_pair/linkage.py` | `tests/test_errata_pair_regression.py::TestSampleTimelinePairScenario::test_old_title_query_recovers_retitled_counterpart` |
| TRAP-56 | 同图号附页只有图号相同、缺少同一图页证据时标待核，原馆藏记录保留、不参与配对。 | `src/gazetteamend/errata_pair/linkage.py` | `tests/test_errata_pair_regression.py::TestErrataPairEngine::test_same_number_attached_folio_is_pending_and_record_retained` |
| TRAP-57 | 点名版次晚于查询时刻或缺失时判缺版，不拿邻近版凑数。 | `src/gazetteamend/errata_pair/linkage.py` | `tests/test_errata_pair_regression.py::TestErrataPairEngine::test_named_future_edition_is_not_substituted_by_neighbor` `tests/test_errata_pair_regression.py::TestErrataPairEngine::test_named_missing_edition_reports_missing_without_substitute` |
| TRAP-58 | 在架规则更新后任一版无法调阅，整对链接失效，入口只报缺版。 | `src/gazetteamend/errata_pair/linkage.py` `src/gazetteamend/desk.py` | `tests/test_errata_pair_regression.py::TestSampleTimelinePairScenario::test_rule_update_withdrawal_voids_pair_and_entry_reports_missing` |
| TRAP-59 | 配对装配是查询后读模型，不改变既有 `result` 秩融合结果与发布版本回执。 | `src/gazetteamend/desk.py` | `tests/test_errata_pair_regression.py::TestSampleTimelinePairScenario::test_normal_lookup_delivers_ready_pair_and_keeps_appendix_pending` |
