# 海滨风筝放飞日程接口与数据说明

海岸活动编辑查询海岸风筝放飞活动卡时，使用 `POST /api/find-flyouts`。可以在调用之前查看 `GET /healthz` 和 `GET /routes`。

## 查询契约

```json
{
  "at": 1796176800,
  "request": "replay-normal",
  "query": "查 沙地升空",
  "facts": {
    "max_gust_kmh": 27.0,
    "max_cross_kmh": 10.0,
    "min_line_m": 20,
    "kids": true,
    "forecast_ttl": 1800,
    "per_beach": 1
  },
  "limit": 6
}
```

`request` 是同一身份下的幂等键。`at` 使用 UTC Unix 秒，省略时取当前时间。`limit` 范围为 1 至 20。已验证身份可通过 `follows` 指向自己的上一条请求，查询词「还有呢」会沿用原问题，并读取当前词典、目录与授权。相同请求键不能用于不同的输入。批量查询发送到 `POST /api/find-flyouts/batch`，请求体为 `{"queries":[...]}`，最多 24 条，整批使用同一个发布版号。

### 海滩定向

活动编辑可在查询里选定海滩，只拿本滩可放飞的活动卡：

- 显式字段 `beach`：接受海滩编码（如 `north`）或其中文名/短名（如 `北沙滩`、`北沙`）。解析不到唯一海滩时返回 `UNKNOWN_BEACH`（404），不会静默退回全局。
- 文本滩名：问题文本里出现可唯一解析的滩名（含单字前缀，如 `北`）同样生效；该词只承担定向，不参与本滩文本排序。
- 短名/单字走前缀匹配；一个前缀同时指向多个海滩时视为歧义，放弃定向并保持全局检索，而不是强加到某个滩。只接受精确或前缀命中，出现在滩名标签里的活动词（如「风筝」）不会反向劫持选滩。
- 只给滩名、没有活动词时，本滩合规卡通过 `domain` 路兜底返回。

定向后检索与回执都只统计本滩：`metrics.indexed`、各路计数、`considered = eligible + withheld` 均不含其他海滩。稀有度（IDF）按本滩文档频率统计，小滩样本下全局稀有词不会把撞词场次顶到前面，同时贴题场次仍按覆盖率和锚点保留名次。只增删其他海滩的目录时，本滩索引内容键不变、对象被复用，排位与分数可复现。发版或撤场只重建受影响海滩的索引与名册，下一次查询即读到本滩变更（read-after-write）；整滩撤场后名册仍保留其滩名，定向请求识别该滩并返回空。

| 请求字段 | JSON 类型 | 示例 |
|---|---|---|
| `max_gust_kmh` | 数值 | `27.0` |
| `max_cross_kmh` | 数值 | `10.0` |
| `min_line_m` | 整数 | `20` |
| `kids` | 布尔 | `true` |
| `forecast_ttl` | 整数 | `1800` |
| `per_beach` | 整数 | `1` |
| `beach` | 字符串（可选） | `north` / `北沙` |

查询也接受 ` 阵风上限=值`，可直接提供 `max_gust_kmh`。同一字段在两处给值时必须一致。

## 写入和发布

| 路由 | 关键字段 | 处理 |
|---|---|---|
| `POST /api/import` | `batch`, `rows` | 暂存待发布记录，返回通过数与隔离行。 |
| `POST /api/publish` | `expected`, `batch` 或 `aliases` | 对发布头做版本比较，生成新快照。 |
| `POST /api/rollback` | `expected`, `target` | 保留持续撤回标记与缩小后的授权范围。 |
| `POST /api/signals` | `event`, `target`, `kind`, `revision`, `at`, `data` | 按目标修订号写入实时事件，重试使用原事件键。 |
| `GET /api/state` | 操作员身份 | 查看版本历史和近期响应汇总。 |

发布响应的 `impact` 下用 `beach_bulletins` 展示本版业务目录。运行状态的 `traffic.flight_program` 汇总近期查询中实际出具的结果和拒绝原因。

来源行具有 `key`、`revision`、`label`、`body`、`market`、`group`、`opens`、`closes`、`audience`、`tags` 和领域专用的 `fields`。词典条目包括 `term`、`target`、`locale`、`from`、`until` 与 `priority`。增量撤单只提交 `key`、`revision` 和 `withdraw: true`。时间窗口采用左闭右开。

## 检索与响应

本服务使用 `稀有词匹配与查询覆盖` 文本检索和 `prefix` 辅助路径。每路先确定名次，再加总 `1 / (28 + rank)`。无权限和已停用记录不进入倒排集合。授权变动以当前时间和请求时间中较晚的时间核验，特征观测仍读取请求时点。每个返回结果附业务判定理由、来源和对象修订号。`metrics.considered` 等于 `eligible + withheld`，`rendered` 受结果数量上限约束。

`status=insufficient_evidence` 表示没有可返回的业务结果。常见请求错误包括 `OBJECT_REQUIRED`、`REQUEST_ID_CONFLICT`、`EDITION_ADVANCED`。写请求和读取发布状态要求配置的操作员令牌，匿名查询只能使用读者权限，不能承接其他查询的会话上下文。
