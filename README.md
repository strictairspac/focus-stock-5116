# 浅银暗房·反差滤片套组

照片冲印台要用有限卡位交付一套反差滤片。优先覆盖值范围，分散厂家，及时淘汰漂移或已到检验终点的滤片。

交接结果为带反差缺口、厂家分配和可用截止日的套组清单。

## 本地运行

使用 Python 3.11.2。应用只依赖标准库，SQLite 以 WAL 模式保存状态。
在新数据文件上运行演示。命令接受 JSON 文件，也可使用 `-` 从标准输入读取。

```sh
export CATALOG_DB=data/example.sqlite3
python3 -m app seed
python3 -m app demo
python3 -m app --actor demo-viewer --role viewer search examples/query.json
python3 -m app --actor demo-viewer --role viewer search examples/dirty-query.json
python3 -m app operate examples/operation.json --key sample-operation
python3 -m app --actor demo-viewer --role viewer search examples/after-query.json
python3 -m app deltas --limit 4
python3 -m app plan
python3 -m app plan examples/orders-scenario.json
python3 -m unittest
```

`plan` 输出甲单（11–19 级）与乙单（12–20 级）在三孔托架下的完整配片
方案，以及 11–20 级范围内的准缺口清单。

正常样例首条结果为 `OP-A2`。异常样例命令报告结构化输入错误。
可在已配置 pytest 的测试环境中运行 `pytest -q`。

## 业务流程

- 登记冲印盘径和反差范围。
- 淘汰失效滤片。
- 在三孔托架内优化覆盖。
- 按试条记录撤回漂移藏品。
- 复查同等级替代滤片。

## 班次配片场景（甲单 / 乙单）

甲单要印 11–19 级，乙单要印 12–20 级，共用一副三孔托架（每单最多 3
片）。每片标号为 `c`，可印 `c-1、c、c+1` 三级。架旁合格片标号为
12、13、15、16、18、19；补进 10 张同款 12 级片后，12 级片共 11 张。

旧配片先按质量排序再截取 `policy.pool=12` 张候选，11 张同标号 12 级片
占满池位，覆盖段代表片（18、19 等）进不了枚举，配单退化成只覆盖
11–16 级。`app/domain/planner.py` 改为**按反差等级归组**：同一等级的
重复片共享同一覆盖区间，每个等级只保留质量最优的一张代表片，再在等级
组合上按“覆盖点数 → 连续覆盖（内部不留洞）→ 厂家分散 → 临期优先 →
漂移 → 编号”的次序求最优，候选再多也不会淹没覆盖段。

修复后的准确结论（`python3 -m app plan` 可复核）：

| 订单 | 区间 | 三孔配片标号 | 结果 | 在 11–20 全段内的缺口 |
|---|---|---|---|---|
| 甲单（赶邮车） | 11–19 | 12 + 15 + 18 | 完整覆盖，`uncovered=[]` | `[20]`（仅 19 级片覆盖 20） |
| 乙单（赶评样） | 12–20 | 13 + 16 + 19 | 完整覆盖，`uncovered=[]` | `[11]`（仅 12 级片覆盖 11） |

- 10 张同款 12 级补片与原 12 级片覆盖区间完全相同，不增加任何可印
  等级；库内全部合格片的标号并集覆盖 11–20 全部十级，`library_union_gap`
  为 `[]`。
- 一副三孔托架一班只装一个三联、本班只够印一单，因此排甲单时本轮唯一
  印不到 20 级，排乙单时唯一印不到 11 级；不存在一副三孔配片同时完整
  覆盖甲、乙两单。
- 规模与并发约束由 `tests/test_order_scenario.py` 锁定：2000 张同盘径
  片时 `evaluate` 取单峰值新增内存约 0.43 MiB（上限 2 MiB，tracemalloc
  实测断言）；下架与取单并发不报错且配片始终成立；下架发布生效后的新
  单通过发布代次快照避开 `inspection_hold` 滤片；同一下架单以同一
  `Idempotency-Key` 重试（含并发重试）读回原结果，只产生一次下架、
  一条审计和一次序号推进。

## HTTP 服务

通过环境变量传入三枚不同、长度至少 24 位的 ASCII 令牌。
`viewer` 可查询和反馈，`editor` 可导入和预演，`publisher` 可发布、回滚和审计。
`CATALOG_DB` 指定本地 SQLite 文件。`CATALOG_PORT` 可覆盖 Compose 的宿主机端口。

```sh
export CATALOG_VIEWER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_EDITOR_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_PUBLISHER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
docker compose up --build -d
```

默认 Compose 端口为 19823，健康检查为 `/healthz`。本地可运行 `python3 -m app serve --seed`。
可用接口见 [HTTP 字段](docs/http.md)，上线与回滚规则见 [变更发布](docs/releases.md)。

## 目录结构

```text
app/                  Python 应用入口、命令和 HTTP 服务
  access.py           三角色授权与请求身份
  cli*.py             JSON 子命令、输入解析和错误退出
  http_api.py         ThreadingHTTPServer 与请求并发上限
  protocol.py         版本化 HTTP 路由及 JSON 请求边界
  db.py / schema.py   SQLite WAL 初始化、事务和表约束
  inventory.py        有序输入、软撤回与草稿快照
  postings.py         版本化倒排词项及增量更新
  releases.py         发布代次、校验与回滚
  release_checks.py   样例预演及校验签名
  search.py           请求读取固定代次并分发给领域引擎
  mutations.py        在同一事务内执行领域操作和重新发布
  feedback.py        曝光与反馈登记
  journal.py         幂等回执和审计事件
  domain/            本业务查询、写入规则与演示数据
    contracts.py    项目约定、演示数据和可用操作
    engine.py       在线检索、推荐或答案选择
    workflow.py     业务变更校验及生成记录变更
    optics.py        查询和写入共用的业务规则
    planner.py       三孔托架按等级归组的有界覆盖规划
    orders.py        甲/乙班次场景、完整配片与准缺口报告
tests/               unittest 业务规则、并发、发布与端到端测试
  test_order_scenario.py  甲/乙单配片、2MiB 内存、并发下架与幂等重试
examples/            正常查询、异常查询、上线操作与班次场景 JSON
docs/                HTTP 合约和发布运行说明
Dockerfile           固定到 Python 3.11.2 的基础镜像
compose.yaml         API 服务和 SQLite 命名卷
requirements.txt     空依赖清单
pyproject.toml       工程元数据和可选 pytest 发现配置
```
