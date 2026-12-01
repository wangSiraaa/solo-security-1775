# 领夹业务验收：上界、见证次序、暂缓与补证

本记录由 `scripts/lending_demo.py` 实际执行生成。所有状态均来自 CLI 与持久 `lending-state.json`。

## 自动核对点

- ✅ 开局见证次序为 乙(M2) 先、甲(M1) 后
- ✅ 甲上界为 4
- ✅ 乙上界为 2
- ✅ 小柜实存 4 只
- ✅ 甲再领一只预记通过
- ✅ 见证次序仍为 乙先结案、甲后够用
- ✅ 夹按次序真的发出
- ✅ 甲在手变为 2 只
- ✅ 乙尚未结案、仍占 1 只
- ✅ 乙结案后甲在手仍 2 只且未超额
- ✅ 重复提交同一借据不再扣夹
- ✅ 旧版证据出现前，甲增领已预记可行
- ✅ 乙上界随旧版长路升为 3
- ✅ 原甲领夹被暂缓发放
- ✅ 暂缓不扣夹：甲仍在手 1 只
- ✅ 按既有借据移交外库后实存不足，应缓发
- ✅ 移交未真的出库（可用仍为 4-2-1=2）
- ✅ 合成设备上界 A:3 B:3
- ✅ 合成岔路案增领预记可行
- ✅ 合成设备 A 在手升为 2、B 仍 1

## 实际命令与输出

### 初始化控制器同一起点

`$ python3 -m museum_update --state-dir <state> init --force`

```text
馆内终端本地更新控制器
逻辑班点: 第 0 班 / 统一停用点: 第 3 班 / 剩余班数: 3

机器号  名称  当前状态  现役槽/代次  试启槽  最低代次  桥  最近实际开机
------  ----  --------  -----------  ------  --------  --  ------------
M1  甲机  第六代已接班但未烧桥；后续失败仍可回退第五代  b:6代  -  5  未烧  6代/pass@班0
M2  乙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录
M3  丙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录

持久状态: /workspace/state/lending/controller-state.json
```

### 初始化封夹业务：小柜一款夹共四只，甲乙各持一只

`$ python3 -m museum_update --state-dir <state> lending-init`

```text
# 封夹员当班台账

- 班点: 第 0 班
- 实存: S:4；移交外库: —；各组在手: S:2；可用: S:2
- 见证次序（全部在办组依次拿齐上界并结案）: M2 → M1；峰值 S:4
- 当前可行性: feasible

| 组 | 状态 | 签单步骤 | 已借在手 | 担保上界 | 借据 |
| --- | --- | --- | --- | --- | --- |
| M1 | open | 甲-walk | S:1 | S:4 | trial:R-M1-0001 |
| M2 | open | 乙-walk | S:1 | S:2 | trial:YI-INITIAL |
```

### 当班台账：开局见证次序必须乙先于甲

`$ python3 -m museum_update --state-dir <state> ledger`

```text
# 封夹员当班台账

- 班点: 第 0 班
- 实存: S:4；移交外库: —；各组在手: S:2；可用: S:2
- 见证次序（全部在办组依次拿齐上界并结案）: M2 → M1；峰值 S:4
- 当前可行性: feasible

| 组 | 状态 | 签单步骤 | 已借在手 | 担保上界 | 借据 |
| --- | --- | --- | --- | --- | --- |
| M1 | open | 甲-walk | S:1 | S:4 | trial:R-M1-0001 |
| M2 | open | 乙-walk | S:1 | S:2 | trial:YI-INITIAL |
```

### 甲上界 4：从开案算起、含已借在手的 1 只、路径来源试启 R-M1-0001

`$ python3 -m museum_update --state-dir <state> bound M1`

```text
# M1（甲机）总占用上界

- 实际接班组件摘要: sha256:3cd4bbcf18c7155619a2eebd55db1f6692934ab1f338c01566dca803f982b329
- 在役签单步骤: 甲-walk
- 来源试启回执: R-M1-0001
- 已借在手: S:1
- 已按“实际接班摘要”忽略的非现役预装槽: sha256:cd06575c7e7d4ed3fb012613d4715eb92dcc49d2b50b553aef3bbf6cc5b18516
- 各规格总占用上界（分项承保）: S:4

## 每个规格：上界 / 达到该数的路径 / 来自哪次试启
- 规格 S: 上界 4（路径峰值 4，已借在手 1）；路径 `L1 → L2`，于步骤 `L2` 达到；来自试启回执 R-M1-0001；分项独立承保
```

### 乙上界 2：开案走一只或两只两条路，取峰值 2

`$ python3 -m museum_update --state-dir <state> bound M2`

```text
# M2（乙机）总占用上界

- 实际接班组件摘要: sha256:cd06575c7e7d4ed3fb012613d4715eb92dcc49d2b50b553aef3bbf6cc5b18516
- 在役签单步骤: 乙-walk
- 来源试启回执: FACTORY-GEN5
- 已借在手: S:1
- 各规格总占用上界（分项承保）: S:2

## 每个规格：上界 / 达到该数的路径 / 来自哪次试启
- 规格 S: 上界 2（路径峰值 2，已借在手 1）；路径 `y0 → yLong`，于步骤 `yLong` 达到；来自试启回执 FACTORY-GEN5；分项独立承保
```

### 乙先结案归还 1 只；归还后允许重议

`$ python3 -m museum_update --state-dir <state> release M2`

```text
↩️ 决定: released
   见证次序: M1
   归还: {'S': 1}
```

### 乙归还后甲够用：上界仍 4（含在手 2），无新增缺口

`$ python3 -m museum_update --state-dir <state> bound M1`

```text
# M1（甲机）总占用上界

- 实际接班组件摘要: sha256:3cd4bbcf18c7155619a2eebd55db1f6692934ab1f338c01566dca803f982b329
- 在役签单步骤: 甲-walk
- 来源试启回执: R-M1-0001
- 已借在手: S:2
- 已按“实际接班摘要”忽略的非现役预装槽: sha256:cd06575c7e7d4ed3fb012613d4715eb92dcc49d2b50b553aef3bbf6cc5b18516
- 各规格总占用上界（分项承保）: S:4

## 每个规格：上界 / 达到该数的路径 / 来自哪次试启
- 规格 S: 上界 4（路径峰值 4，已借在手 2）；路径 `L1 → L2`，于步骤 `L2` 达到；来自试启回执 R-M1-0001；分项独立承保
```

### 当班台账可按案调出见证次序

`$ python3 -m museum_update --state-dir <state> ledger`

```text
# 封夹员当班台账

- 班点: 第 0 班
- 实存: S:4；移交外库: —；各组在手: S:2；可用: S:2
- 见证次序（全部在办组依次拿齐上界并结案）: M1；峰值 S:4
- 当前可行性: feasible

| 组 | 状态 | 签单步骤 | 已借在手 | 担保上界 | 借据 |
| --- | --- | --- | --- | --- | --- |
| M1 | open | 甲-walk | S:2 | S:4 | slip:5c652df691f0398d0d1fadcfce26c94dcf4250b866cd4d2dc2905b6385b3e55e |
| M2 | released | 乙-walk | — | — | trial:YI-INITIAL |

## 借据与请求

| 借据 | 组 | 方向 | 规格 | 只数 | 状态 | 班 |
| --- | --- | --- | --- | --- | --- | --- |
| slip:5c652df691f039… | M1 | in | S | 1 | completed | 0 |

## 当班事件

- 班0 [request-approved] M1 order=['M2', 'M1'] peak={'S': 4} slip=slip:5c652df691f0398d0d1fadcfce26c94dcf4250b866cd4d2dc2905b6385b3e55e
- 班0 [issue-completed] M1 order=['M2', 'M1'] peak={'S': 4} slip=slip:5c652df691f0398d0d1fadcfce26c94dcf4250b866cd4d2dc2905b6385b3e55e
- 班0 [case-released] M2 order=['M1'] returned=1
```

### 另取干净状态演示旧版走法导致的暂缓

`$ python3 -m museum_update --state-dir <state> init --force`

```text
馆内终端本地更新控制器
逻辑班点: 第 0 班 / 统一停用点: 第 3 班 / 剩余班数: 3

机器号  名称  当前状态  现役槽/代次  试启槽  最低代次  桥  最近实际开机
------  ----  --------  -----------  ------  --------  --  ------------
M1  甲机  第六代已接班但未烧桥；后续失败仍可回退第五代  b:6代  -  5  未烧  6代/pass@班0
M2  乙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录
M3  丙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录

持久状态: /workspace/state/lending-old/controller-state.json
```

### 同一起点

`$ python3 -m museum_update --state-dir <state> lending-init`

```text
# 封夹员当班台账

- 班点: 第 0 班
- 实存: S:4；移交外库: —；各组在手: S:2；可用: S:2
- 见证次序（全部在办组依次拿齐上界并结案）: M2 → M1；峰值 S:4
- 当前可行性: feasible

| 组 | 状态 | 签单步骤 | 已借在手 | 担保上界 | 借据 |
| --- | --- | --- | --- | --- | --- |
| M1 | open | 甲-walk | S:1 | S:4 | trial:R-M1-0001 |
| M2 | open | 乙-walk | S:1 | S:2 | trial:YI-INITIAL |
```

### 乙机试启回到旧版：已备案长路末尾多需一只

`$ python3 -m museum_update --state-dir <state> evidence /workspace/inputs/lending-old-v5.json`

```text
🧾 已应用 M2 的设备证据
   选定步骤: 乙-walk；实际接班摘要: sha256:cd06575c7e7d4ed3fb012613d4715eb92dcc49d2b50b553aef3bbf6cc5b18516
   - [route-regenerated] 按在役签单骨架重新生成可读工序表
   - 借据 slip:5c652df691f0398d0d1fadcfce26c94dcf4250b866cd4d2dc2905b6385b3e55e 因 deadlock 暂缓/留待补证
```

### 乙长路上界由 2 升到 3

`$ python3 -m museum_update --state-dir <state> bound M2`

```text
# M2（乙机）总占用上界

- 实际接班组件摘要: sha256:cd06575c7e7d4ed3fb012613d4715eb92dcc49d2b50b553aef3bbf6cc5b18516
- 在役签单步骤: 乙-walk
- 来源试启回执: FACTORY-GEN5
- 已借在手: S:1
- 各规格总占用上界（分项承保）: S:3

## 每个规格：上界 / 达到该数的路径 / 来自哪次试启
- 规格 S: 上界 3（路径峰值 3，已借在手 1）；路径 `y0 → yLong → yend`，于步骤 `yend` 达到；来自试启回执 FACTORY-GEN5；分项独立承保
```

### 留待补证/暂缓的借据留在当班台账

`$ python3 -m museum_update --state-dir <state> ledger`

```text
# 封夹员当班台账

- 班点: 第 0 班
- 实存: S:4；移交外库: —；各组在手: S:2；可用: S:2
- 见证次序（全部在办组依次拿齐上界并结案）: M2 → M1；峰值 S:4
- 当前可行性: feasible

| 组 | 状态 | 签单步骤 | 已借在手 | 担保上界 | 借据 |
| --- | --- | --- | --- | --- | --- |
| M1 | open | 甲-walk | S:1 | S:4 | trial:R-M1-0001 |
| M2 | open | 乙-walk | S:1 | S:3 | trial:YI-INITIAL |

## 借据与请求

| 借据 | 组 | 方向 | 规格 | 只数 | 状态 | 班 |
| --- | --- | --- | --- | --- | --- | --- |
| slip:5c652df691f039… | M1 | in | S | 1 | suspended | 0 |

## 当班事件

- 班0 [request-approved] M1 order=['M2', 'M1'] peak={'S': 4} slip=slip:5c652df691f0398d0d1fadcfce26c94dcf4250b866cd4d2dc2905b6385b3e55e
- 班0 [evidence-applied] M2
- 班0 [issue-suspended] M1 cause=deadlock slip=slip:5c652df691f0398d0d1fadcfce26c94dcf4250b866cd4d2dc2905b6385b3e55e
```

### 再取干净状态演示外库移交暂缓

`$ python3 -m museum_update --state-dir <state> init --force`

```text
馆内终端本地更新控制器
逻辑班点: 第 0 班 / 统一停用点: 第 3 班 / 剩余班数: 3

机器号  名称  当前状态  现役槽/代次  试启槽  最低代次  桥  最近实际开机
------  ----  --------  -----------  ------  --------  --  ------------
M1  甲机  第六代已接班但未烧桥；后续失败仍可回退第五代  b:6代  -  5  未烧  6代/pass@班0
M2  乙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录
M3  丙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录

持久状态: /workspace/state/lending-out/controller-state.json
```

`$ python3 -m museum_update --state-dir <state> lending-init`

```text
# 封夹员当班台账

- 班点: 第 0 班
- 实存: S:4；移交外库: —；各组在手: S:2；可用: S:2
- 见证次序（全部在办组依次拿齐上界并结案）: M2 → M1；峰值 S:4
- 当前可行性: feasible

| 组 | 状态 | 签单步骤 | 已借在手 | 担保上界 | 借据 |
| --- | --- | --- | --- | --- | --- |
| M1 | open | 甲-walk | S:1 | S:4 | trial:R-M1-0001 |
| M2 | open | 乙-walk | S:1 | S:2 | trial:YI-INITIAL |
```

### 乙先结案，甲在手 2、上界 4

`$ python3 -m museum_update --state-dir <state> release M2`

```text
↩️ 决定: released
   见证次序: M1
   归还: {'S': 1}
```

### 再取干净状态办理合成设备两规格岔路案

`$ python3 -m museum_update --state-dir <state> init --force`

```text
馆内终端本地更新控制器
逻辑班点: 第 0 班 / 统一停用点: 第 3 班 / 剩余班数: 3

机器号  名称  当前状态  现役槽/代次  试启槽  最低代次  桥  最近实际开机
------  ----  --------  -----------  ------  --------  --  ------------
M1  甲机  第六代已接班但未烧桥；后续失败仍可回退第五代  b:6代  -  5  未烧  6代/pass@班0
M2  乙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录
M3  丙机  第五代运行中（未烧桥，可回退）  a:5代  -  5  未烧  无记录

持久状态: /workspace/state/lending-synthetic/controller-state.json
```

### 给两个规格各自的实存

`$ python3 -m museum_update --state-dir <state> lending-init --stock {"S": 4, "A": 3, "B": 3}`

```text
# 封夹员当班台账

- 班点: 第 0 班
- 实存: A:3 B:3 S:4；移交外库: —；各组在手: S:2；可用: A:3 B:3 S:2
- 见证次序（全部在办组依次拿齐上界并结案）: M2 → M1；峰值 S:4
- 当前可行性: feasible

| 组 | 状态 | 签单步骤 | 已借在手 | 担保上界 | 借据 |
| --- | --- | --- | --- | --- | --- |
| M1 | open | 甲-walk | S:1 | S:4 | trial:R-M1-0001 |
| M2 | open | 乙-walk | S:1 | S:2 | trial:YI-INITIAL |
```

### 在役登记一份两规格岔路走法

`$ python3 -m museum_update --state-dir <state> register-step 合成-walk --reader-digest sha256:synthetic-two-spec-device --route /workspace/inputs/lending-synthetic-two-specs-route.json`

```text
✅ 已在役登记工序签单 合成-walk（骨架 S>s0 s0->sA,sB sA-> sB->）。
```

### 为丙机开案，已借 A/B 各 1

`$ python3 -m museum_update --state-dir <state> open-case M3 --held {"A": 1, "B": 1}`

```text
✅ M3 已开案，已借在手 {'A': 1, 'B': 1}。
```

### 合成设备试启合格，实际接班摘要选定岔路走法

`$ python3 -m museum_update --state-dir <state> evidence /workspace/inputs/lending-synthetic-two-specs.json`

```text
🧾 已应用 M3 的设备证据
   选定步骤: 合成-walk；实际接班摘要: sha256:synthetic-two-spec-device
   - [synthetic-takeover] 已按合成设备登记实际接班摘要
```

### A、B 分别在两条不同最大路径上取峰值 3，按分项峰值承保

`$ python3 -m museum_update --state-dir <state> bound M3`

```text
# M3（丙机）总占用上界

- 实际接班组件摘要: sha256:synthetic-two-spec-device
- 在役签单步骤: 合成-walk
- 来源试启回执: SYN-M3-0001
- 已借在手: A:1 B:1
- 已按“实际接班摘要”忽略的非现役预装槽: sha256:cd06575c7e7d4ed3fb012613d4715eb92dcc49d2b50b553aef3bbf6cc5b18516
- 各规格总占用上界（分项承保）: A:3 B:3

## 每个规格：上界 / 达到该数的路径 / 来自哪次试启
- 规格 A: 上界 3（路径峰值 3，已借在手 1）；路径 `s0 → sA`，于步骤 `sA` 达到；来自试启回执 SYN-M3-0001；分项独立承保
- 规格 B: 上界 3（路径峰值 3，已借在手 1）；路径 `s0 → sB`，于步骤 `sB` 达到；来自试启回执 SYN-M3-0001；分项独立承保
```

### 按见证次序真的发夹

`$ python3 -m museum_update --state-dir <state> issue slip:cf02673b34a03d9d938560c34ad3bd4df3f35f428bb5433b0af41d095e26a30d`

```text
📦 决定: issued
   已排出全部组依次拿齐上界并结案的次序；夹已真的发出
   借据: slip:cf02673b34a03d9d938560c34ad3bd4df3f35f428bb5433b0af41d095e26a30d
   见证次序: M3 → M2 → M1
   峰值: {'A': 3, 'B': 3, 'S': 4}
   担保上界: {'A': 3, 'B': 3}
```

### 合成岔路案当班台账

`$ python3 -m museum_update --state-dir <state> ledger`

```text
# 封夹员当班台账

- 班点: 第 0 班
- 实存: A:3 B:3 S:4；移交外库: —；各组在手: A:2 B:1 S:2；可用: A:1 B:2 S:2
- 见证次序（全部在办组依次拿齐上界并结案）: M3 → M2 → M1；峰值 A:3 B:3 S:4
- 当前可行性: feasible

| 组 | 状态 | 签单步骤 | 已借在手 | 担保上界 | 借据 |
| --- | --- | --- | --- | --- | --- |
| M1 | open | 甲-walk | S:1 | S:4 | trial:R-M1-0001 |
| M2 | open | 乙-walk | S:1 | S:2 | trial:YI-INITIAL |
| M3 | open | 合成-walk | A:2 B:1 | A:3 B:3 | slip:cf02673b34a03d9d938560c34ad3bd4df3f35f428bb5433b0af41d095e26a30d |

## 借据与请求

| 借据 | 组 | 方向 | 规格 | 只数 | 状态 | 班 |
| --- | --- | --- | --- | --- | --- | --- |
| slip:cf02673b34a03d… | M3 | in | A | 1 | completed | 0 |

## 当班事件

- 班0 [case-opened] M3
- 班0 [evidence-applied] M3
- 班0 [request-approved] M3 order=['M3', 'M2', 'M1'] peak={'A': 3, 'B': 3, 'S': 4} slip=slip:cf02673b34a03d9d938560c34ad3bd4df3f35f428bb5433b0af41d095e26a30d
- 班0 [issue-completed] M3 order=['M3', 'M2', 'M1'] peak={'A': 3, 'B': 3, 'S': 4} slip=slip:cf02673b34a03d9d938560c34ad3bd4df3f35f428bb5433b0af41d095e26a30d
```

### 旧版单机启动记录可照查

`$ python3 -m museum_update --state-dir <state> boot-records M2`

```text
# 单机启动记录（含旧版）

## M2（乙机）
- 当前实际接班组件摘要: sha256:cd06575c7e7d4ed3fb012613d4715eb92dcc49d2b50b553aef3bbf6cc5b18516
- 领夹业务登记的设备证据试启:
  - 班0 回执=R-M2-OLD-V5 结果=pass 摘要=sha256:cd06575c7e7d4ed3fb012613d4715eb92dcc49d2b50b553aef3bbf6cc5b18516 版本=旧版 / old 选定步骤=乙-walk 备注=乙机试启回到旧版；已备案长路末尾多需一只
```
