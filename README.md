# PrizePass

比赛奖品兑换平台轻量版。管理员用单一环境变量密码管理比赛、奖品池、获奖人、兑换记录、采购报销和通知；获奖人用一次性兑换码在 quota 与实时库存范围内一次选择多件奖品，并到固定地点自提。

## 核心功能

### 全局奖品池

所有比赛共享同一个奖品池，不再按比赛隔离。管理员在 `/admin/prizes` 统一管理奖品库存、价格、标签和上下架状态。

每个比赛可以**主动选择**从全局奖品池中哪些奖品对该比赛可用：
- 在 `/admin/events/:id` 比赛详情页的"奖品"标签中，管理员可以看到所有全局奖品，并勾选哪些对本比赛可用
- 获奖人兑换时只能看到该比赛选中的奖品
- 迁移时，现有奖品的比赛归属关系会自动保存到 `event_prize_availability` 表，确保历史数据平滑过渡

### 奖项名称

每个获奖人可以配置一个奖项名称（如"一等奖"、"最佳创意奖"），该名称会：
- 显示在获奖人列表中
- 包含在兑换码发放邮件的模板变量 `{{award_name}}` 中
- 导出到获奖人 CSV/Excel 的 `award_name` 列
- 导出到兑换记录 CSV/Excel 的 `award_name` 列

### 获奖证书

管理员在获奖人列表的"证书"弹窗中为每位获奖人上传一份或多份证书 PDF（按文件内容校验，每份最大 10 MB，可选填标题，留空时使用文件名，标题可随时修改）；获奖人列表会显示每人已上传的证书数量。

批量上传：获奖人页"批量上传证书"弹窗按**文件名正则**（首个捕获组作为标识）自动匹配当前比赛的获奖人，标识依次唯一匹配 external_id → 姓名 → 邮箱 @ 前缀（忽略大小写），未唯一匹配或校验失败的文件跳过并在结果中说明原因；弹窗内的匹配预览与提交时的服务端匹配使用同一规则。

获奖人在 `/certificates` 页面输入兑换码即可查看并下载自己的证书。证书下载不受比赛状态、兑换截止时间或兑换码已使用的限制——只有被管理员撤销（disabled）的兑换码无法下载。兑换页与证书页会互相提示：选择奖品时提示可下载的证书数量，证书页在兑换码未使用时提示前往兑换。证书 PDF 存放在 `UPLOAD_DIR/certificates/`，与数据库同时备份。

### 采购报销

管理员在 `/admin/purchases` 创建采购订单，流程包括：
1. **创建采购单**：从奖品池选择奖品并指定数量，系统自动快照奖品名称和单价
2. **上传附件**：上传交易截图（JPEG/PNG/WebP）和发票 PDF 作为报销凭证
3. **标记报销**：必须同时包含交易截图和发票才能标记为已报销
4. **打包下载**：下载包含 manifest.xlsx 和所有附件的 ZIP 包
5. **导出列表**：导出采购单列表为 CSV/Excel

## 技术栈与端口

- Vue 3 + TypeScript + Vite + Pinia + Tailwind CSS，开发端口 `5177`
- FastAPI + SQLAlchemy 2 + Alembic，API 端口 `8007`
- MySQL 8 / InnoDB / utf8mb4
- MySQL 通知任务表 + 单独 Python worker
- SMTP 多段 Email、email-poster 兼容 HTTP 转发与固定 Webhook

没有管理员用户表、Cookie、Token、JWT、RBAC、余额、多自提点、配送、复杂库存或 mock 后端。

## 本地启动（唯一入口）

要求 Python 3.12、Node.js、npm 和可连接的 MySQL 8。先准备环境：

```bash
cp .env.example .env
```

编辑 `.env`，至少填写 `DATABASE_URL`、`ADMIN_PASSWORD`，并把 `UPLOAD_DIR` 设为当前用户可写的持久化绝对路径。然后只运行：

```bash
./dev.sh
```

脚本会创建/复用 `.venv`、安装依赖、创建 `UPLOAD_DIR/prizes`，根据 `DATABASE_URL` 自动创建业务库及同名 `_test` 测试库，依次执行全部 Alembic 迁移，再同时启动：

- 前端：<http://localhost:5177>
- API 健康检查：<http://127.0.0.1:8007/api/health>
- 通知 worker

`Ctrl+C` 会停止三个进程。任一核心进程异常退出，脚本返回非零。

开发种子也通过同一入口执行；它幂等创建一场 active 比赛和三个奖品：

```bash
./dev.sh seed
```

## 环境变量

完整清单位于 `.env.example`。关键项：

- `DATABASE_URL`：MySQL PyMySQL URL；目标库可不存在，`dev.sh` 会创建。
- `ADMIN_PASSWORD`：每个 `/api/admin/*` 请求直接携带的密码。
- `PUBLIC_BASE_URL=http://localhost:5177`
- `APP_PORT=8007`
- `UPLOAD_DIR`：必须持久化并与 MySQL 同时间点备份。
- `SMTP_*`、`NOTIFICATION_EMAIL`、`WEBHOOK_URL`：通知目标和适配器配置。
- `EMAIL_POSTER_POST_URL`：email-poster 下游邮件网关地址；配置后，每条邮件通知会额外创建一个 `email_poster` 任务。
- `EMAIL_POSTER_PRESET`：`generic`（默认）、`smtogo`、`custom_example` 或 `none`。
- `EMAIL_POSTER_FROM_ADDRESS`：转发邮件的默认发件地址。
- `EMAIL_POSTER_HEADERS`、`EMAIL_POSTER_FIELDS`、`EMAIL_POSTER_EXTRA`：JSON 对象，语义分别对应 email-poster 的 `headers`、`fields`、`extra`。

例如 generic/Resend 风格网关：

```dotenv
EMAIL_POSTER_POST_URL=https://mail-gateway.example.com/send
EMAIL_POSTER_PRESET=generic
EMAIL_POSTER_FROM_ADDRESS=noreply@example.com
EMAIL_POSTER_HEADERS={"Authorization":"Bearer replace-me"}
```

管理后台为每个事件同时维护纯文本与可选 HTML 模板。SMTP 会发送 `multipart/alternative`（纯文本 + HTML）；email-poster 优先发送 HTML，HTML 关闭时使用纯文本字段；普通 Webhook 的 JSON 同时包含 `text` 与 `html`。HTML 变量会做实体转义，模板自身仍由管理员控制。

“场景通知路由”可为每个通知场景独立选择：SMTP → 获奖人、SMTP → 运营邮箱、email-poster → 获奖人、email-poster → 运营邮箱以及 Webhook。一个场景可同时选择多条路由，也可全部关闭；修改只影响之后创建的通知任务。默认路由如下：

- 兑换码发放、奖品待领取、兑换取消：邮件发给获奖人。
- 兑换已提交、兑换已领取：邮件发给 `NOTIFICATION_EMAIL`。
- 所有场景默认启用 Webhook；配置 email-poster 后，它与 SMTP 使用相同的默认收件对象。

密码只保存在管理员页面内存；兑换码只保存在兑换页面内存。刷新后均需重新输入。

## 测试与质量检查

先至少运行一次 `./dev.sh`，确保主库和 `_test` 测试库已初始化及迁移。之后执行：

```bash
cd backend
../.venv/bin/pytest -q

cd ../frontend
npm run lint
npm run typecheck
npm run build
```

后端测试只连接由开发库名派生的 `_test` 库，不使用 SQLite。覆盖表格原子导入、事务回滚、行锁并发、状态机、取消恢复、快照、通知任务重试与渠道隔离。

## 使用流程

1. 打开 `/admin`，输入 `ADMIN_PASSWORD`。
2. 创建比赛，设置单一自提地点、说明和截止时间。
3. 新增或导入奖品；本地图片先上传，再保存返回的 `/uploads/prizes/...` URL。
4. 在“获奖人”页下载模板，校验并确认导入。可直接上传一个 ZIP（表格 + 证书 PDF），系统生成兑换码并自动把证书挂到对应获奖人；配置了通知渠道时会排队 SMTP/Webhook 任务。
5. worker 发送任务；失败任务按 1 分钟、5 分钟重试，第三次失败后可在通知设置中手工重试。
6. 获奖人打开 `/redeem`，输入码、选择多种奖品、填写领取人信息并一次提交。仅下载证书的获奖人（quota 0）在 `/certificates` 输码下载。
7. 管理员将兑换依次处理为待领取、已领取，或在领取前取消并恢复库存与兑换码；获奖人列表支持多选后批量撤销兑换码、批量调整额度与批量设置奖项。

## 表格与图片

- 获奖人导入支持三种形式：单独的 CSV / XLSX 表格，或包含一个表格与一批证书 PDF 的 ZIP 压缩包（表格与 PDF 可放在包内任意子目录）。
- 表头按列名集合校验：必需 `name,email`；可选 `external_id,quota,award_name,certificate`（顺序任意，容忍 Excel 导出的空尾列）。quota 留空或整列缺失即为 0——0 额度的兑换码只能下载证书，不能提交兑换。
- ZIP 包内每个 PDF 会自动关联到获奖人：文件名（去扩展名）或其首个分隔符（` - `、`-`、`_`）前的部分，唯一匹配 external_id → 姓名 → 邮箱 @ 前缀（忽略大小写）；一个获奖人可以关联多份 PDF。表格 `certificate` 列可显式指定文件名（仅 ZIP 导入时可用），显式引用缺失或 PDF 损坏会整体拒绝，未匹配的 PDF 跳过并在结果中说明。
- 压缩包条目名兼容 macOS（UTF-8 无标记）与中文 Windows（GBK）两种编码。
- 导入仍为两步原子操作：任一行错误拒绝整个导入；确认接口会重新解析同一个文件。
- 奖品表头：`name,image,real_value,redeem_value,stock,description`。
- 表格最大 5 MB、10,000 数据行；ZIP 最大 500 MB、PDF ≤ 300 个、单个 ≤ 10 MB。
- CSV 导出带 UTF-8 BOM；CSV/XLSX 均处理公式注入前缀。
- 图片仅接受 HTTPS 外链，或服务端按文件内容确认的 JPEG/PNG/WebP（最大 5 MB）。
- 证书仅接受服务端按文件内容确认的 PDF（最大 10 MB）。

## 生产部署

服务器需预装 Python 3.12、Node.js、npm、PM2、MySQL 及 Nginx/Caddy，并准备 `.env`。运行：

```bash
./deploy.sh
```

脚本安装锁定依赖、执行 `npm ci` 与生产构建、迁移数据库、检查上传目录、用 `ecosystem.config.cjs` 启动或重载且仅管理 `prizepass-api` 与 `prizepass-worker`，随后检查 8007 健康接口和 PM2 状态。它不会拉取代码、创建数据库、修改 Web 服务配置或删除上传文件。

Web 服务应将 `/api/` 代理到 `127.0.0.1:8007`，将 `/uploads/` 映射到 `UPLOAD_DIR`，其余路径提供 `frontend/dist/` 并启用 SPA fallback；生产环境必须使用 HTTPS。

## AC-01～AC-23 复现索引

| 验收项 | 自动化或复现方式 |
|---|---|
| AC-01～05 | `test_phase1.py`、`test_phase2.py`；后台创建比赛/奖品并上传合法与非法图片 |
| AC-06～10 | `test_phase3.py`、`test_phase6.py`；获奖人导入页与通知设置页 |
| AC-11～18 | `test_phase4.py`、`test_phase5.py`；含真实 MySQL 同码并发与快照测试 |
| AC-19～20 | `test_phase2.py`、`test_phase3.py`、`test_phase5.py`；分别下载 CSV/XLSX 检查 |
| AC-21 | `test_phase4.py`；公开响应无 `Set-Cookie` |
| AC-22 | `./dev.sh` 后检查 5177、8007、worker，再按 `Ctrl+C` |
| AC-23 | 在已配置服务器运行 `./deploy.sh`，检查健康接口与 `pm2 status` |
