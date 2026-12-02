# 业务接口与发布契约

`POST /substitute` 接收对象。`text` 为查询内容，`context` 包含业务参数，`limit` 限制返回条数。
`session` 与正整数 `turn` 必须一起出现。只有运营角色可以显式回放 `at`。时间为 UTC Unix 秒，区间左闭右开。
请求中的角色字段不参与授权。HTTP 角色由凭证分配，CLI 的 `--role` 由已获本地数据库访问权限的操作员传入。

`GET /healthz` 返回健康状态和当前发布游标。`GET /routes` 列出所有路由。
`POST /substitute/batch` 接收最多 30 个无会话请求，返回逐条结果与汇总。
`POST /substitute/inspect` 返回查询归一、来源、许可过滤、召回和排序的统计，需要运营角色。
`POST /substitute/renew` 凭原回执续开试烧单。请求体为对象，必填字符串 `receipt`（原回执 token），
可带 `at` 与 `context`（窑温区间、泥料、釉面、样片数量等本次执行约束）。续单不再做文本召回，
而是按当前发布目录重算原回执每一批试片的可领状态。任何持读取凭证的角色都可调用，历史 `at` 回放仍限运营角色。

## 续单裁定

续单依据原回执的签发结果与当前目录的停用规则裁定，状态写在回执 `status`：

- 首选（原回执第一批）当前仍可领：直接签首选那一批，`renewal_reason` 为 `renew-preferred-tile`。
- 首选已停用，且原单只推荐一批、该批现在仍可领（唯一可领备选）：直接签那一批，
  `renewal_reason` 为 `renew-only-available-tile`。
- 首选已停用且仍有多款可领备选，师傅未补明代号：转人工，`status` 为 `manual-review`，
  `checks` 含 `await-glaze-code-confirmation`，`details.candidates` 列出可领备选，避免发错釉。
- 没有任何可领试片：转人工，`checks` 含 `fire-a-new-test-tile`。

目录停用规则更新后失效（记录已撤回、被 hold 拦截或试片核验不过）的试片不会进入新签回执，
只出现在 `exclusions`（原因到计数）与 `details.uncollectable`（代号到原因）。
续单回执按「原回执 + 操作者 + 当前目录游标」幂等：同游标下的隔班重试不重复签发，仍返回原回执；
目录游标变化（停用规则更新）则按新目录重新裁定并产生新回执。

## 发布与回滚

`POST /publications` 需要 `expected_cursor`、`effective` 和 `patch`。
`records` 用于全量档案，`changes` 接收包含 `action`、`id`、`at` 的记录级事件。`upsert` 另带 `record`。
档案记录需要 `id`、`label`，可带 `begin`、`until`、`updated`、`text`、`tags`、`roles` 与 `meta`。
发布游标单调递增。SQLite 事务并发比较当前游标。冲突返回 409，运营员可查看 `GET /versions` 后重提。
回滚请求提供 `expected_cursor`、`generation`、`effective`。回滚产生新游标，保留中间发布历史。
回执包含游标、来源摘要、原因码、匹配证据和实际业务行动。需要转人工时 `status` 为 `manual-review`。

## 身份与部署

`OPERATOR_KEY` 提供运营密钥。`READER_KEYS` 为 JSON 对象，键是读取密钥，值形如 `{"id":"reader-01","roles":["membership"]}`。
`--sample` 会加载演示角色和固定时钟，供本机操作。服务接收最大 512 KB 的请求体。持久化文件启用 SQLite WAL。
具体的档案字段、查询、变更与业务状态可以查看本工程自带的数据文件。
