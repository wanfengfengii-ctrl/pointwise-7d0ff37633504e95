# 单席资格加赛

## 办理入口

沿用 README.md 的 JSON POST、编号及报时字段约定。成绩端与发令端各用原来的库。`/setup` 接受可选布尔字段 `swimoff`，省略或传 `false` 走原赛制。开项后改启用选项返回 409。启用时只看第一组已报齐的原实跑终点。恰有两名完赛者并列第一才触发加赛。其他人数的并列、唯一第一和全组未完赛均按原规则封册。第二组的名次照常。

| 服务 | 入口 | 请求字段 | 成功响应 |
| --- | --- | --- | --- |
| 成绩端 | `/swimoff` | `project`, `request` | `project`、`request`、`card`、`lanes`、`original_finish_ids` 和 `state`。`lanes` 按原泳道排列，各项为 `lane`、`competitor`。`original_finish_ids` 按同样顺序列两份原赛终点号。查实安装时 `state` 为 `installed`，尚待核实返回 202，`state` 为 `pending`。 |
| 发令端 | `/swimoff_launch` | `project`, `card`, `request` | `project`、`card`、`request`、`run_id` 和实际 `lanes`。加赛只可用已装妥的卡首发一次，沿用两人的原泳道号。原 `/launch` 办普通组，原 `/runs` 照常列普通组实跑。 |
| 成绩端 | `/swimoff_concede` | `project`, `competitor`, `request` | 让席原执含 `project`、`competitor`、`request` 和 `seat`，`seat` 为另一名并列者。待核时返回 202 和 `state: pending`，此时未确认席位。 |
| 成绩端 | `/swimoff_status` | `project` | `project`、`card`、`installation`、`concession`、`launch`。尚无卡或相应原执时用 `null`。`installation` 表示未发、待核或已装妥。`concession` 和 `launch` 分别给可核得的让席和实跑原执。查询只读。 |

每个项目只开一场加赛。`/swimoff` 和 `/swimoff_concede` 在第一组未报齐、未触发或另行开办失格时返回 409。可让席的人限两名并列者。发令授权从未对现场发出时，现场断联也可受理让席。授权可能已到现场时，须能判明首发资格或实际首发才可裁决。结果未知时返回 202，同号同参可继续办理。发令先成立时让席返回 409。让席先成立时，已装卡及迟来的装卡都无法让该加赛首发。已成立的办理及其后续状态可分别查回，成功号同参失答或重开后返回原回执。

字段或类型错误返回 400，未知引用返回 404，已知依据错绑、资格不足或已绑定请求号改参返回 409。

## 报时和场册

用原 `/finish` 按加赛实跑号及实际泳道报 `finished` 和正整数 `ms`，或报 `dnf`。原赛与加赛的报时分别按各自实跑号办理。两道状态齐备时，唯一最快完赛者取得席位。只有一人完赛时由该人取得席位。两人同值或均未完赛时，席位空缺且加赛结清。

普通两组按原规则核齐。两组齐备但应核的席位尚未结清时，`/close` 返回 202，`state` 为 `pending`，`missing` 列欠项。欠加赛终点时，该欠项至少包含 `run_id` 和 `lane`。封册成功的 `heats` 仍是两组普通实跑及原名次。触发加赛的场册另有 `swimoff`，其中 `seat` 是选手号或空缺时的 `null`，`original_finish_ids` 是按原泳道排序的两份原赛终点号。让席结清时，`concession` 是让席原执，`run` 为 `null`、`finishes` 为空数组。加赛结清时，`concession` 为 `null`，`run` 是加赛首发原执，`finishes` 按泳道列两道 `/finish` 原执。`/book` 与同号 `/close` 复领首次冻结的原件。未启用、未触发及已有旧册保留原场册形状。

## 请求演练

夹具先登记 A 至 E，初榜前四为 A、B、C、D，第一组 A、B 都报 30000，第二组 C、D 报 30400、30500。普通版运行 `python3 -B swimoff_fixture.py baseline`，实际封册后重开复领，第一组名次是 1、1。新增能力可用 `python3 -B swimoff_fixture.py feature` 演练，输出每个结清案例的真实场册。项目原有运行清单仍可运行普通业务及回归。

- 卡装妥后停成绩端，现场发令并丢弃成功回包。重开后 A 让席返回 409。加赛先收第一道 30100 时仍欠第二道，补报第二道 30200 后给 A 席位，原赛的 30000、30000 和并列第一照留。
- 现场停机时，如果从未发出独立发令授权，A 可直接让席。如果已经装妥且结局未明，A 的请求返回 202。现场恢复且未首发时，原号可办成。让席成功后，现场用旧卡首发返回 409，封册给 B 席位。
- 分别暂停授权投递和丢弃现场已办让席后的回包。结局未知期间返回待核。若 A 的让席已经核准，随后放行迟来的装卡也不得使加赛首发。同号续办或复领可核出实际结局。演练可沿用 `MeetHarness` 的 `pause_next_delivery` 和 `drop_next_reply` 对所采用的交接截断传递。
- 第一组原赛可用三道成绩 30000、31000、30000 验证加赛原泳道是 1、3。另对照三道全部同为 30000 的情况，此时照普通规则封册。
