# New Game Boosting — 开源游戏代练派单管理系统

**New Game Boosting** 是一个可自托管的全栈游戏派单、抢单及订单结算平台（Game Boosting Platform / Game Order Dispatch System），面向游戏代练工作室、陪玩团队、游戏服务商、电竞运营团队和个人老板。适用于三角洲行动（Delta Force）等游戏服务场景，也可通过后台游戏管理配置其他游戏。

老板发布订单并冻结订单资金，打手在订单大厅抢单、提交交付凭证，老板或管理员审核，系统按名额结算到打手钱包，最后由打手申请提现、管理员人工打款。覆盖从接单到交付及财务对账的完整业务流程。

[快速部署](#快速开始) · [核心功能](#核心功能--features) · [资金安全](#资金安全设计) · [技术栈](#技术栈) · [English overview](#english-overview)

## 适用场景 / Use Cases

- **游戏代练派单平台**：工作室发布代练订单，多个打手抢单、交单和结算。
- **游戏陪玩接单系统**：通过订单大厅、接单审核、聊天及评价管理服务人员。
- **游戏服务工作室管理系统**：集中管理用户、打手资质、订单、收入、钱包和提现记录。
- **多游戏订单管理平台**：通过游戏分类及订单配置管理不同游戏服务业务。

## 核心功能 / Features

| 模块 | 功能 |
| --- | --- |
| 游戏订单管理 (Order Management) | 发单、多名额订单、订单状态跟踪、管理员指派、取消及争议处理 |
| 抢单大厅 (Order Dispatch & Claiming) | 先到先得抢单、接单名额并发控制、接单额度、接单人机验证及反自动化限流 |
| 打手管理 (Booster Management) | 注册、打手资质审核、证明截图、接单权限与额度管理 |
| 交付与审核 (Delivery & Review) | 每个名额独立交付与审核，支持管理员介入及按时效自动结算 |
| 资金托管 (Fund Escrow) | 发单时冻结订单所需余额、审核后按名额结算、可配置平台抽佣 |
| 钱包与账本 (Wallet & Ledger) | 充值、可用余额、冻结金额、累计收入、累计提现、资金变动流水 |
| 提现管理 (Payout Management) | 支付宝、微信、银行卡收款信息；提现审核、线下人工打款登记、驳回解冻 |
| 支付与对账 (Payment Reconciliation) | 充值支付、支付续付、回调对账与支付诊断，避免不明状态下重复支付 |
| 运营后台 (Admin Dashboard) | 用户管理、订单干预、游戏管理、钱包调账、收入趋势、游戏分布与打手排行 |
| 即时通信 (Real-time Messaging) | WebSocket 聊天、客服沟通、站内通知、双向评价及信誉分 |
| 登录与安全 (Auth & Security) | JWT 双令牌、角色权限、注册验证码；可配置微信扫码登录及第三方接单人机验证 |
| AI 需求解析 (AI Integration) | 可选 DeepSeek API，用于辅助解析游戏服务需求 |

> 平台是游戏服务的订单、人员和财务管理工具，不提供游戏外挂、自动代打或游戏本身的运行服务。运营时应遵守相应游戏及支付服务的适用规则。

## English Overview

New Game Boosting is a self-hosted, full-stack game boosting order management and dispatch platform for gaming service businesses and boosting studios. It includes a multi-slot order marketplace, booster assignment and claim management, proof-based delivery and review, wallet escrow and settlement, withdrawal approval, payment reconciliation, real-time chat, and an administration dashboard.

The platform is built with FastAPI, Vue 3, MySQL 8 and Docker Compose. It supports configurable game categories and is suitable for managing services such as Delta Force boosting orders and other gaming-service workflows. Payout approval and recording are supported; actual payouts are handled manually by administrators.

## 核心流程

```
发单 ──► 托管（单价 × 名额，从老板钱包冻结）
              │
              ▼
        抢单（先到先得，数据库行锁 + 名额并发控制）
              │
              ▼
        交付（名额：CLAIMED ──► DELIVERED）
              │
              ▼
        审核（老板按名额审核，或到账时效到了自动结算）
              │
              ▼
        结算（名额：DELIVERED ──► SETTLED，同一事务入账）
              │
              ▼
        提现（打手申请 → 金额冻结 → 管理员逐笔处理）
              │
              ▼
        人工打款（线下转账 → 管理员标记已打款并填流水号；
                   驳回 → 自动解冻退回可用余额）
```

订单状态：`待接单 PENDING → 进行中 LOCKED → 待确认 DELIVERED → 已完成 COMPLETED / 争议中 DISPUTED / 已取消 CANCELLED`。

## 功能详解 / Detailed Features

### 派单与抢单

- 老板发单可设**多个名额**（`max_claims`）；打手**先到先得**抢名额，数据库行锁 + 名额并发控制——用于避免同一个名额被重复认领
- 发单即**全额托管**：`单价 × 名额` 先从老板钱包冻结，余额不足发不了单
- 管理员可把订单**直接指派**给指定打手（校验角色、状态、接单额度）
- 每个名额独立生命周期：**已接单 CLAIMED → 已交付 DELIVERED → 已结算 SETTLED**
- **争议 + 管理员介入**：争议订单可取消、标记交付、完结

### 结算

- 审核通过后**同一事务内结算**：打手余额 += 订单收入
- **可配置平台抽佣**：`COMMISSION_RATE = 0.0` 为默认值，即打手拿全额
- `(order_id, type)` 唯一约束 + SAVEPOINT 保证**订单只入账一次**，并发确认也不会重复结算
- 金额全程 `Decimal` 运算，每次余额变动都写**不可变流水**（变动前后余额快照、操作人、备注）

### 灵活到账时效

- 每张订单可设到账时效：**天数**（`payout_delay_days`，0–30）+ **小时数**（`payout_delay_hours`，0–23）；都不填 = 不设置
- 交付后，后台调度器**到时自动结算**

### 钱包与提现

- 每人独立钱包：**可用余额 / 冻结金额 / 累计收入 / 累计提现**
- 充值：本站一张充值单可打开多次收银台（含首次最多 6 次，间隔至少 5 秒）。在「充值记录」点「立即支付」会先核对历次支付，再生成不同的网关商户单号；不确定、金额不符或通道停用时不续付。已扣款请勿重复支付。
- 后台「支付设置」可配置新单的续付期限（默认 30 分钟，1–1440 分钟），超时仅关闭本站续付入口，不拒绝已付款回调。「支付记录 → 支付诊断」可查每次送单号、页面信号与到账记录；出现额外付款提醒时按平台流水人工核对退款，勿重复加款。
- 升级至 `093_recharge_checkout` 后，历史单仍按原单号对账。启用续付前需先更新所有回调及查单服务。已生成 `RCP` 送单号后不能直接回退旧后端或删除映射；如需暂停新单，先关闭充值，保留新版回调和对账服务直至未结清支付处理完毕。
- 提现申请（支付宝 / 微信 / 银行卡），金额立即从可用余额转入冻结
- 管理员逐笔处理：**通过 → 线下打款 → 标记已打款（填打款流水号）**，或**驳回（自动解冻）**
- 已打款记录永久可查（收款人、收款账号、打款流水号、处理时间）

### 平台能力

- **注册图形验证码**，降低脚本批量刷号风险
- JWT 双令牌认证 + 自动刷新；三角色（用户 / 打手 / 管理员）
- **接单安全**：支持接单场景第三方人机验证、图形验证码及大厅/接单相关限流；第三方验证需自行配置
- **可选微信扫码登录**：需配置微信开放平台应用及授权回调域
- **实时聊天**（WebSocket），订单双方 + 客服都可聊
- **站内通知**：接单、交付、结算、提现全有通知
- **管理后台**：用户 / 订单 / 收入趋势、游戏分布、打手排行，打手资质审核（证明截图上传 + 接单额度设置），订单干预，提现处理，钱包手动调账（充值 / 扣减），游戏管理
- 双向评价 + 信誉分；可选 AI 需求解析（DeepSeek 接口）

## 技术栈

| 层 | 技术 |
|---|---|
| 后端 | Python 3.10+ · FastAPI · SQLAlchemy 2（async）· Alembic · aiomysql |
| 前端 | Vue 3 · Vite 5 · Pinia · Vue Router · Tailwind CSS · ECharts |
| 数据库 | MySQL 8（utf8mb4）|
| 部署 | Docker Compose（MySQL + 后端 + 前端，一键起）|

## 仓库与镜像

本仓库在两个平台同步维护，各有分工：

| 平台 | 地址 | 角色 |
|---|---|---|
| GitHub | [`uskyu/New-Game-Boosting`](https://github.com/uskyu/New-Game-Boosting) | 代码托管、CI 校验、社区入口 |
| CNB（腾讯云原生构建） | [`uskyu/New-game-platform-api`](https://cnb.cool/uskyu/New-game-platform-api) | 主开发环境、国内镜像构建 |

两边都会在 `main` 推送时跑完整测试（后端 pytest + 前端 vitest/build）并构建镜像。

### 镜像地址

国内拉取优先用 CNB 制品库（拉取速度取决于网络环境）：

```bash
docker login docker.cnb.cool -u cnb  # 根据提示输入 CNB 访问令牌

docker pull docker.cnb.cool/uskyu/new-game-platform-api/game-boosting-platform-backend:latest
docker pull docker.cnb.cool/uskyu/new-game-platform-api/game-boosting-platform-frontend:latest
```

GitHub Container Registry（海外 / 备用）：

```bash
docker pull ghcr.io/uskyu/game-boosting-platform-backend:latest
docker pull ghcr.io/uskyu/game-boosting-platform-frontend:latest
```

> 镜像名沿用 `game-boosting-platform-*` 前缀，与仓库名不一致是有意的：生产 `.env` 里 pin 的是
> `sha-<commit>` 标签，改名会打断既有部署链路。

## 快速开始

### Docker Compose（推荐）

```bash
git clone https://github.com/uskyu/New-Game-Boosting.git
cd New-Game-Boosting
cp .env.example .env                   # 修改数据库密码、SECRET_KEY、管理员密码等
docker compose pull
docker compose up -d                    # 首次启动自动执行数据库迁移
docker compose ps
```

| 服务 | 地址 |
|---|---|
| 前端 | http://localhost |
| 后端 API | Compose 内部服务（端口 8000） |
| Swagger 文档 | 后端服务的 `/api/v1/docs` |
| 健康检查 | 后端服务的 `/health` |

> 默认前端绑定宿主机回环地址，生产对外服务应配置反向代理与 HTTPS。后端和 MySQL 不需要直接公开端口。Compose 读取仓库根目录的 `.env`；本地开发后端使用 `backend/.env`。

### 本地开发

```bash
# 后端（Python 3.10–3.12）
cd backend
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # Windows
# Linux/macOS: python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/Scripts/python -m alembic upgrade head
.venv/Scripts/python -m uvicorn app.main:app --port 8000

# 前端
cd frontend
npm ci
npm run dev            # http://localhost:3000，/api 代理到 8000
```

### 常用环境变量（本地开发 backend/.env）

| 变量 | 说明 |
|---|---|
| `DB_URL` | `mysql+aiomysql://user:pass@host:3306/dbname` |
| `SECRET_KEY` | JWT 签名密钥，务必换成随机值 |
| `DEFAULT_ADMIN_EMAIL` / `DEFAULT_ADMIN_PASSWORD` | 首次启动自动创建的管理员账号（密码至少 8 位）|
| `COMMISSION_RATE` | 平台抽佣比例，0–1，默认 `0.0`（全额结算给打手，即不抽佣）|
| `DEEPSEEK_API_KEY` | 可选，AI 需求解析用，测试环境填占位值就行 |
| `REGISTRATION_DEFAULT_CAN_PUBLISH` | 新注册用户默认发单权限，默认 `true`；新站首次建库可设 `false` |
| `REGISTRATION_DEFAULT_CAN_ACCEPT` | 新注册用户默认接单权限，默认 `true` |
| `PUBLISH_PERMISSION_APPLY_ENABLED` | 是否允许无发单权限用户自助申请，默认 `true` |
| `PUBLISH_PERMISSION_REQUIRED` | 全站发单权限总开关初始值，默认 `true`；`false` 时全站开放发单（仅封禁发单的用户被拦截） |

> 上述权限变量只在该站点**首次创建** `site_settings` 行时生效；之后以后台「站点管理」为准，重启不会覆盖管理员修改。生产站保持默认 `true` 不改变现有行为。全站发单权限总开关以后台设置为准，环境变量只负责初始化缺失的配置行。

## 资金安全设计

- **幂等结算**：入账靠数据库唯一约束，重复确认不会二次入账
- **行级锁**：所有余额变动 `SELECT ... FOR UPDATE`，用于防止并发提现导致透支
- **冻结模型**：提现申请即冻结，驳回自动解冻，打款扣减冻结——用于保持账本与余额的一致性
- **完整流水**：`wallet_transactions` 记录每笔变动的类型、金额、前后余额、关联订单 / 提现单、操作人
- **权限隔离**：资金接口全部要登录，管理员接口独立鉴权

## 测试

```bash
cd backend
.venv/Scripts/pip install -r requirements-dev.txt
.venv/Scripts/python -m pytest tests/ -v        # 含资金域：托管、结算、钱包、提现、多名额
cd ../frontend
npm test
```

> 测试会创建并重建独立的 `game_boosting_test` 数据库，千万别指向生产库。


## 相关主题 / Discoverability

游戏派单系统 · 游戏代练平台 · 游戏抢单系统 · 电竞派单 · 游戏陪玩管理系统 · 游戏工作室管理 · 订单结算 · 三角洲行动派单 · Game Boosting Software · Game Boosting Management System · Order Dispatch System · Booster Management · Self-hosted Gaming Service Platform · Wallet and Payout Management

## 商用授权

本项目以 **Apache License 2.0** 开源——见 [LICENSE](LICENSE)。

- ✅ 个人使用、学习、研究，免费
- ✅ 商用**部署 / 二开上线 / 对外运营**，需要商业授权

📧 联系方式：

- 邮箱：**uskybox@outlook.com**
- 微信：**togetUSD**
