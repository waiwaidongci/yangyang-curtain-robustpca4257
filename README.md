# 剧场帘幕巡检异常定位

穗穹剧院织物养护组，按幕段巡看四块大帘和两套备幕的纯后端工作流。巡检台对每段测透光、色差、弯垂、厚度和反光。整批环境波动会导致固定阈值大量报点，局部污渍会拉偏普通主成分，维修单缺少复测通道。向清洁和缝补岗交付每段的稀疏偏差、最大偏差通道以及低秩基准。

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18288/healthz
curl --fail http://127.0.0.1:18288/api/workflow
```

直接访问 API 使用端口 19288，通过网关使用 18288，PostgreSQL 映射至 17788。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `curtain-fabric-inspect-b4.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-curtain-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、登记/归还外借试片、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| repair | 修补岗：按原单签收幕段、回读签收凭据 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/curtain-inspection-segments` 定位 `curtain-fabric-inspect-b4.csv`。自有批次通过 `POST /api/curtain-inspection-segments` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 稳健主成分低秩稀疏分解 指标 `baseline_two_component_share`。门槛为 ≥ 0.85，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18288/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-curtain-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 业务发布接口

审批通过后，`GET /api/runs/{id}/release/curtain-inspection-map` 发布剧场帘幕巡检异常定位的交接结果，主字段为 `sparse_peak`。
参数 `mode=all|routine|review` 用于筛选，`limit` 和 `offset` 用于分页。
按 `repeat_channel` 返回分组数量和复核数，可把 `group_totals` 中的键传给 `group` 取得组内分页。
响应包含原始观测批次 SHA-256，便于下游追踪。

## 外借试片、退片撤回与签收

巡检可使用外借试片。试片登记、归还和签收遵循以下规则，全部在数据库事务内完成：

1. 分析员用 `POST /api/curtain-inspection-segments/{dataset_id}/loaned-swatches` 把批次内某个观测登记为外借试片（`on_loan`），`GET` 同路径可按 `status` 回读。
2. 试片归还走 `POST .../swatch-returns`，可一次确认多个 `observation_ids`。归还后系统不再保留该读数：
   - 所有仍引用它的成功报告置为 `withdrawn`，清空 report（原读数不保留），发布与复核接口一律拒绝；排队中的作业直接撤回，不产生血缘。
   - 以剔除全部已退试片后的观测生成新接替批次（命名带 `-returned-N`），并按**原参数**入队接替 run，新旧 run 通过 `run_lineage` 串联。
   - 未签收的旧单作废；只有读数本身被退的签收凭据置 `voided`，其余幕段的签收保持 `active` 并沿接替链传递。
3. 修补岗通过 `POST /api/runs/{run_id}/signoffs` 按**原单**签收幕段，凭据冻结当时的 `repeat_channel`（复测通道）、`review`（超线结论）和 `sparse_peak`。接替 run 重算即便改判，已签收幕段仍以原单核验为准，新算数值同时保留在记录中（`signed_off`、`original_signed_*` 字段）。
4. 退片与签收并发时，统一按试片 id 排序加行锁、再锁 run，按确认顺序串行化，避免死锁；未完成确认的旧单作废。
5. 发单闸门：只要存在已退试片且其撤回报告链还没有全部获批的接替报告，`POST /api/runs` 返回 `409 replacement_pending`；对仍含已退读数的原批次提交返回 `409 returned_swatches_present`，应改对接替批次发单。
6. 按批回读：`GET /api/runs/{run_id}/replacement-chain` 返回接替报告链及每环状态/是否获批；`GET /api/signoff-credentials` 支持按 `dataset_id`、`status` 分页回读签收凭据，`GET /api/runs/{run_id}/signoffs` 回读单报告凭据。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `transmit_pct` | 0–100 |
| `color_delta` | 0–35 |
| `drape_mm` | 0–200 |
| `thickness_mm` | 0.1–8 |
| `reflect_pct` | 0–100 |

调优字段为 `deviation_limit`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
