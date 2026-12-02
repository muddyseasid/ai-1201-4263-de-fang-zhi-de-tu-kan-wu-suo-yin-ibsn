> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 地方志地图勘误索引

地方志编目员用它处理地方志地图勘误图签，输出按有效年款检索的在架图签。更新地名沿革时撤回图签，检索历史快照后复查撤回记录。

## 终端演示

```sh
PYTHONPATH=src python3 -m gazetteamend demo
python3 -m unittest -v
PYTHONPATH=src python3 -m gazetteamend seed
PYTHONPATH=src python3 -m gazetteamend locate-folio sample_data/request.json
PYTHONPATH=src python3 -m gazetteamend status
```

`demo` 在临时库跑完初始发布、增量、降级、回滚和复查。`seed`、`publish`、`locate-folio` 与 `status` 则共享 `--db` 所指的 SQLite 台账，进程重启可继续使用。首次样本发布的预期版本为 0；同一个导入命令可以重复执行。

`locate-folio` 的应答在 `result` 之外新增 `pairs`：把勘误前旧题名版与勘误后新版组成一对可对勘的在架链接（`status=ready`，成员带 `pre_errata`/`post_errata` 角色与 `shelf_slug`）。旧题名只召回一版时，`map_cards` 的 `errata_lineage` 血缘通道会沿共享关键词/别名/图号找回改了题名的另一版；同图号下的附页若缺少同一图页证据，输出 `same_number_review` 且 `status=pending_verification`（待核），并在 `catalog_record` 保留原馆藏记录；点名版次晚于查询时刻或缺失、或在架规则更新后任一版不可调阅时，主对变为 `missing_edition`（缺版）且对级 `links` 为空。规则与回归索引见 [docs/SPEC.md](docs/SPEC.md) 和 [docs/DEPTH.md](docs/DEPTH.md)。

## 本机 API

```sh
docker compose up -d --build --wait
docker compose exec -T app python3 -m gazetteamend seed
curl -s http://127.0.0.1:18362/healthz
curl -s http://127.0.0.1:18362/routes
curl -s http://127.0.0.1:18362/api/locate-folio \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer gazetteamend-replay-local' \
  --data-binary @sample_data/request.json
docker compose down
```

如需更换本机监听端口，启动 Compose 时设置 `HTTP_PORT`。CLI 可用 `--db` 指定台账位置。

`sample_data/gazette_shelf.json` 保存可重放的台账变更和查询请求。服务应答包含发布版本、各模块所用配置、结果和降级原因。业务字段见 [接口与数据契约](docs/SPEC.md)，业务规则与单独的回归测试见 [规则和回归索引](docs/DEPTH.md)。
