# 并发安全与故障恢复

> 目标：批次执行不是「跑一遍看有没有报错」，而是**任何时刻断电、断连、重复点击、双 Worker 抢跑，数据库最终状态都可解释、可续跑、可回滚**。
> 本文记录手段、取舍与验收证据。所有结论来自真实 PostgreSQL 集成测试，不是为演示编造的结果。

## 1. 并发场景与选型

| # | 场景 | 竞态后果 | 采用手段 | 为什么不用更重的方案 |
|---|---|---|---|---|
| 1 | 两批次迁移同一目标表 | 并发 UPSERT 同一批自然键，后写覆盖先写；`pre_image` 与最终值不一致，回滚无法判断归属 | 部分唯一索引 `uq_batch_active_target`（`target_schema_id` + `status IN (VALIDATING, READY, RUNNING)`），冲突返回 409 `MIGRATION_CONFLICT` | 串行化隔离级别会放大锁范围、影响读取；细粒度行锁覆盖不到「批次还不存在」的插入竞争 |
| 2 | 同一幂等请求并发 | 两条批次、重复搬迁 | 唯一约束 `(project_id, idempotency_key)` + `SAVEPOINT`（`begin_nested`）包裹插入；`IntegrityError` 后查已有批次并原样返回 | 分布式锁会引入外部依赖；单库唯一约束已能保证 |
| 3 | 同批次被多 Worker 执行 | 双份行写入、计数翻倍 | 入口 `SELECT ... FOR UPDATE` 把「状态检查 + 置 RUNNING」做成原子操作，提交即释放锁；后来者读到 `RUNNING` 立刻 409 | 会话级 advisory lock 需要额外释放语义，崩溃后残留锁更难处理 |
| 4 | 批次状态并发写（执行 vs 回滚） | 回滚把状态覆盖成 `ROLLED_BACK`，另一侧还在写行 | 回滚同样 `FOR UPDATE` 抢批次行，并把状态先进中间态 `ROLLING_BACK`，事务提交才落 `ROLLED_BACK` | 乐观锁需要版本列贯穿所有写路径，改动面大于收益 |
| 5 | 快照读取与写入竞态 | `pre_image` 读到半个分片或被覆盖后的值 | 分片内 `pre_image` 查询与 UPSERT 在同一事务；单分片一次 `SELECT *` 覆盖整片（`_load_pre_images`） | — |
| 6 | 回滚期间行被改 | 把别人的新值删掉 | 回滚前校验 `_row_version` 与 `_migration_id`，并用 `migration_records` 判定是否有更晚批次写过同一目标键；有则整批拒绝（409） | 逐行强删会破坏其他批次的可回滚性 |

其余计数/断点字段与目标写入在**同一事务**提交（每分片一次 `commit`），不存在「行已落库但断点没更新」的窗口；`test_crash_before_checkpoint_is_replayable` 手动把断点退回 0 模拟最坏情况，验证重放不重复插入。

## 2. 幂等语义（作用域与生命周期）

| 维度 | 规则 |
|---|---|
| 幂等键作用域 | `(project_id, idempotency_key)`；不同项目/租户即使自然键相同也**不会**被合并 |
| 键的生命周期 | 永久保留（随批次行存在）；同键再次提交永远返回首次创建的批次，即使它已 `COMPLETED` 或 `ROLLED_BACK` |
| 未传键 | 服务端生成 `auto-<uuid>`，等价于「每次新建」 |
| 行级幂等 | `migration_records` 唯一 `(batch_id, source_record_id)`；重试原地更新 `attempt`，不新增明细 |
| 跨批次幂等 | 已被任一成功批次迁移过的 `source_record_id` 在后续批次计为 `SKIPPED_DUPLICATE`，不重复写入目标行 |
| 跨批次同自然键 | 不同源记录命中同一自然键时走 UPSERT `UPDATE` 分支，行数不变、`_row_version` 递增、`_migration_id` 切换到新批次 |

## 3. 故障注入矩阵

`inject_fault_at` 只在 `ALLOW_FAULT_INJECTION=true`（默认开发/演示开启，生产关闭）时可用，且异常会写进 `error_summary` 与审计，不是「假装失败」。

| 场景 | 注入方式 | 预期数据库最终状态 | 用例 |
|---|---|---|---|
| A 写入成功后、断点更新前崩溃 | 断点退回到 0 + 状态置 `FAILED` 后重试 | 目标行数不变、无重复自然键、计数与行数一致 | `test_crash_before_checkpoint_is_replayable` |
| B 中途断连 | `_persist_records` 在第 2 个分片抛错（模拟连接断开） | 已完成分片保留，断连分片整体回滚；批次停在 `RUNNING` | `test_connection_drop_mid_batch_leaves_resumable_state` |
| C 单行失败 | `inject_fault_at=N` | 其余行照常提交，`failed=1`，目标行数 = `succeeded+updated` | `test_single_row_failure_is_isolated`、`test_fault_injection_retry_is_idempotent` |
| D Worker 重启 | `started_at` 回退 2 小时后接管 | 超时接管成功、`retry_count+1`、审计留痕、结果 `COMPLETED` | `test_stale_running_batch_can_be_taken_over`、场景 B 用例（重启后接管） |
| E 同批次重复执行 | 并发/重复触发执行 | 后来者 409，批次状态不被改写 | `test_running_batch_rejects_concurrent_execution` |
| F 两批次同自然键 | 复制源行命中同一自然键 | 行数不变、`_row_version>=2`、归属切到新批次 | `test_two_batches_hitting_same_natural_key_update_not_duplicate` |
| G 回滚中断 | 回滚末尾审计抛错（模拟连接丢失） | 接口 500，但目标行完全未变、批次状态仍 `COMPLETED` | `test_rollback_failure_does_not_mark_batch_rolled_back` |
| H 回滚前已被后续批次修改 | 后续批次改写同一行后回滚早期批次 | 409 `ROLLBACK_CONFLICT`，一行都不删，早期批次状态不变 | `test_rollback_rejects_rows_modified_by_later_batch` |

全部断言落在数据库最终状态（`migration_batches`、`migration_records`、目标表行数/版本/归属），不看单个 HTTP 200。

## 4. 回滚保护规则

1. 只有 `COMPLETED / PARTIAL_SUCCESS / FAILED` 可回滚；执行中（`RUNNING`、`ROLLING_BACK`）拒绝。
2. 只处理「本批次写过的行」：`migration_records.batch_id = 本批` 且 `_migration_id = 本批`。
3. 逐行判定：
   - `_row_version = 1`：本批新增 → `DELETE`（带 `_migration_id` 与自然键双条件，不会误删他人行）。
   - `_row_version > 1` 且有 `pre_image`：按快照 `UPDATE` 还原，版本写回快照值。
   - 无快照、或被更晚批次改写（同目标键存在更晚的 `migration_records`）：计入 `conflicts`，**整批 409 拒绝**，不做部分回滚。
4. `deleted + restored` 必须等于 `succeeded + updated`，否则 `db.rollback()` 并报 409，绝不「删一半」。
5. 失败不会把批次标成 `ROLLED_BACK`：状态改动与删除同事务，异常即整体回退。
6. 回滚后 `migration_records.status = ROLLED_BACK`，该批可重新创建批次再迁（源记录不再被 `migrated` 集合拦截）。

## 5. 验收命令

```bash
cd backend
python3 -m pytest tests/test_concurrency.py -q            # 12 passed
python3 -m pytest -q                                      # 120 passed
python3 -m alembic upgrade head                           # head = 9c1a4f7b2e83
```

## 6. 已知边界（不夸大）

- 这是**单实例、单 Worker 假设**下的并发安全：靠数据库行锁与唯一索引，没有实现分布式租约/心跳。多实例部署时 `migration_stale_seconds`（默认 900s）是唯一的崩溃判定口径，接管粒度是整批而非分片。
- 幂等键永久占用，不做过期回收；键空间由调用方保证语义唯一。
- 极端情况：进程在分片提交后、下一分片开始前被杀，批次停在 `RUNNING`，需要等超时才能接管——这是**故意**的保守选择（宁可等，不重复跑）。
- 目标表为模板共享（主数据收敛），跨项目同自然键会覆盖，靠 `pre_image` + 接管检测保证可回滚，不是多租户物理隔离。
