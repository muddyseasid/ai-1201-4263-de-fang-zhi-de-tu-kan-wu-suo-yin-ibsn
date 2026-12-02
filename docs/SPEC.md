# 地方志地图勘误索引接口与数据契约

勘误图签增量 → 同版页码倒排 → 年款裁决 → 撤回覆盖回滚后的在架链接。同一查询固定读一个 SQLite 版本。配置表不变时，发布复用之前的模块版本；倒排只复制原有效切片并替换受影响的键。

## 业务请求

- `POST /api/locate-folio` 接受 `query`、`scope`、`limit`、`facts` 及可选 `thread`。`query` 最长 480 个字符，结果量上限 20。样本业务字段为 `district`, `folio_hint`, `as_of`, `year_at`, `requested_scale`, `queried_east_extent`, `max_revision_gap`；配对入口另接受可选 `named_edition`（点名版次，取值为图签 `ref`、`edition_at` 戳记或题名片段）。
- `POST /api/releases` 接受 `command`、`expected`、`reason`、按模块传递的 `operations`、`withdrawals` 或独立 `restore`。每项变更全量替换同键记录，`{"ref":"物料标识","delete":true}` 删除原记录。相同命令重试返回原回执；以同一标识提交不同内容返回 409。
- `GET /api/status` 返回已提交的版本号、当前模块摘要和最近 15 次发布。每条查询也记录版本、请求者和结果数量。有效期及窗口为 `[starts, ends)`，时间字段按 UTC 秒处理，样本用独立重放时钟。
- 结果信用度与候选筛选属于业务规则。主要文本通道以标题、别名和原文的命中权重结合当前可见集合的逆文档频率打分；另一条按业务字段独立召回。秩融合对每路第 r 位累加 `权重 / (常数 + r)`，同分按记录号。窗口、权限、禁用和版本条件仍能淘汰命中项。
- 词通道与 `folio_hint` 业务通道之外，`map_cards` 还有一条 `errata_lineage` 血缘扩展通道（融合权重 0.5）：从本轮已召回图签出发，沿共享受控关键词、`secondary_aliases`、图号 `folio`、架位 `location_code`、印批 `source_trace.batch` 扩展一跳，把改了题名的勘误另一版送入同一条裁决流水线；只扩展当前记录窗口内且未撤回的记录。

## 勘误对（`pairs`）

`locate-folio` 响应在 `result`（既有秩融合在架个体链接，契约不变）之外新增顶层 `pairs` 数组，以及 `context.errata_pair` 摘要（`decision`、计数、`missing_refs`、`pending_refs`、`clock`、`rule`）。配对是跑完 M1–M7 之后的只读装配（`gazetteamend.errata_pair`，输入为同一发布版本的 `map_cards` 全量记录与终态 `ShelfReview`），不回写台账、不改 `result` 排序。

- `kind=errata_pair` 为主对报告。`status=ready` 表示勘误前旧题名版（`role=pre_errata`）与勘误后新版（`role=post_errata`）都通过当前在架规则并各有链接，`links` 为两枚 `folio/ref`  shelf slug，成员内嵌完整在架链接 `link`。
- `status=missing_edition`（缺版）表示主对任一侧无法调阅：`links` 恒为空（整对链接失效，不输出半对），`missing_editions` 给出缺失侧与原因码；幸存侧仍保留在 `members[].link` 与扁平 `result` 中供查阅。原因码包括 `withdrawn`（当前撤回登记屏蔽）、各规则淘汰原因（如 `district_mismatch`、`folio_retracted`）、`edition_later_than_query`、`named_edition_missing`、`counterpart_edition_missing`、`not_delivered_under_shelf_rules`。
- `kind=same_number_review` 为同图号复核。同一 `folio` 聚类中，两条记录只有图号相同、缺少同一图页证据时（附页标记 `attached_folio_marker`、图页度量/行政区口径不符 `page_spec_mismatch`、无强同页凭证），输出 `status=pending_verification`（待核），原因码含 `same_map_number_without_same_page_evidence`，并在 `catalog_record` 中携带原馆藏记录全量转储；待核记录不删除、不合并、不参与配对凑数。
- 版次时钟取 `min(at, facts.as_of, facts.year_at)`。`edition_at` 晚于时钟的候选（如样本中 20062 的“第二校本图签”相对 20000 查询）不得选为配对版，只在主对 `reviewed_candidates` 中以 `excluded_future_edition` 登记；`named_edition` 点名的版次未来或缺失时同样直接判缺版，不以邻近版替代。
- 摘要 `decision` 优先级：存在缺版主对 → `errata_pair_missing_edition`；存在就绪主对 → `errata_pair_ready`（同时可含待核复核计数）；仅有待核 → `errata_pair_pending_verification`；否则 `errata_pair_none`。

## 发布表字段

| 模块表 | 职责 | 字段 |
|---|---|---|
| `placename_normalizer` | 组合词条按业务域和有效期解析，再沿别名展开。 | `form`, `expansions`, `scope`, `priority` |
| `map_cards` | 维护倒排索引，并把业务域的独立召回与词语召回做秩融合。 | `label`, `group`, `field`, `keywords`, `location_code`, `quality`, `districts`, `folio`, `edition_at`, `shelf_from`, `shelf_until`, `folio_ratio`, `print_count`, `shelf_walk`, `east_extent`, `jurisdiction_score`, `crossing_error`, `shoreline_span`, `source_sheets`, `revision_gap`, `resolution_scale`, `notarized_links`, `archive_open_days`, `notice_days`, `retired_stock`, `display_delay`, `errata_pending`, `verified_plates`, `printing_offset`, `closeout_hours` |
| `district_boundaries` | 用行政区沿革别名校验图页地理范围 | `offers`, `requires`, `unknown` |
| `folio_lineage` | 同一图号只保留查询时已勘误的新版 | `field`, `ceiling`, `tenure` |
| `publication_window` | 发布和下架的年款查询窗口相交 | `start_field`, `end_field`, `span`, `cutoff` |
| `retraction_registry` | 屏蔽撤回的重制图签以及版本组 | `target`, `mode`, `why` |
| `map_locator` | 按交付门槛生成业务动作，附参考数据和诊断。 | `group_cap`, `min_score` |

## 异常与恢复

单行时间区间倒置、重复业务键、已删除记录重复删或同一作用域内规则重叠时，发布回执登记原因码，保留同批其他有效变更。
通过 `restore` 指向已提交版本，系统提交一个新的发布号。撤回登记及当前的权限或禁用表继续生效，可由发布者单独调整。
查询降级统一由相同业务路径输出。无匹配时 `result` 为空，`context.decision` 返回带 `no_action` 的结论。
