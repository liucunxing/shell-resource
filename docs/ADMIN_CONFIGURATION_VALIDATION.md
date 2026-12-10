# 管理员配置补齐与验收（2026-11-15）

## 交付行为

- 用户与权限页提供用户Excel模板下载/上传；项目配置页提供当前规划版本Initiative归属模板下载/上传。解析在现有Worker执行，ExcelJS不进入UI包。
- 上传先进行本地逐行校验和服务端事务预览，确认后整批提交。取消无写入，任一行失败整批回滚。文件类型/大小、公式、重复键、必填字段、整数元预算、人员权限和版本并发均校验。Initiative模板绑定目标版本，含空ID新增行的旧版本模板也不能跨版使用。
- 用户导入按邮箱新增/更新，既有项目负责人的身份字段沿已有规则限制；未列出的用户不删除。负责人覆盖只拒绝本次新增或恶化的缺口，不让无关历史缺口拦截管理层用户新增。至少保留一个启用管理员，模拟视角拒绝写入。
- 项目清单通过顶部统一编辑。2026-12-09起，统一保存时变化原因选填，Excel导入变化原因选填，处理新增、变更及明确选择移除的缺失项目。校验错误展示项目名及对应字段并自动定位，预算空值不转换为0。保存配置使相应项目须重新提交，并撤销相关部门确认。版本保留原发布与开放状态，原分配与历史提交快照保留。
- 组织与枚举页按当前名称维护部门、资源大类及图例颜色，新增时只填写名称。系统保留内部标识以关联改名前的项目、人员和历史记录。移除的条目可在「显示已移除项」中恢复。颜色使用六位 HEX，清空后恢复默认颜色。Initiative 按稳定编号使用默认颜色。
- 经销商主数据按 PCMO、CRTO、B2B、OEM 四列展示，列内按 SD 展开 Active 名单，点击名称可查看该 Sector 下的经销商明细。
- 用户负责的Initiative每行两个组件，名称不在组件内部换行，可打开详情，色彩取管理员配置。

## 接口

- `POST /api/v1/workbench/admin/users/import`：expected_revision为用户配置指纹，items为用户配置数组，preview默认为true；用户列表返回revision。
- `POST /api/v1/workbench/planning-versions/{version_id}/initiatives/import`：expected_revision为规划版本revision，items为项目数组，preview默认为true。
- `AdminConfigDTO.legendColors`写入`workspace_config.reference.displaySettings.legendColors`，`state.legendColors`对各角色返回；保存沿用config revision和审计，无新增数据库表。

## 验证

- 前端67文件/400项测试通过，TypeScript及生产构建通过，bundle检查通过，ExcelJS仍只有一个Worker依赖副本。
- 后端全量pytest通过；最终历史缺口兼容修正另跑15项针对测试通过；全目录Ruff、Mypy通过。
- 浏览器使用8021独立本地SQLite合成环境：两种模板实际下载，错误用户文件阻止确认；合法用户/Initiative实际预览和提交，刷新后保留；Initiative取消不写入，错版本模板拒绝。
- 2026-11-15验收时，项目原因为空会定位到原因输入框，补齐后保存成功。三类色彩保存刷新后保留，Owner卡片颜色与部门色点实际更新。用户标签两列、不换行且下钻成功，390px窄屏无页面横向溢出。
- 截图：`output/playwright/admin-users-import-tags.png`、`output/playwright/admin-legend-colors.png`。文件样例位于`output/admin-import/`，均为example.test合成账号，未进入Git。

仅本地合成数据交互和自动化验证，不代表远端部署、真实SSO或业务UAT。真实PG未被导入测试写入。原target来源核查与待确认单位/期间不属于本次改动。

## 人员编辑中的项目改派

`PUT /api/v1/workbench/admin/users/{user_id}` 可在原有人员字段之外提交 `assignments`。它包含当前规划版本的 `version_id`、打开编辑窗口时的 `expected_revision`，以及 `transfers` 数组。每项使用 `budget_id` 和接任人的 `owner_email`。只有实际改派的项目才进入数组。接任人须启用并具有项目所属部门和业务线的授权。管理员可将项目分配给正在编辑的人员，或将该人员已有的项目转给其他符合范围的负责人。

人员与项目改派在同一事务中保存。版本修订冲突返回 409，人员权限或项目校验失败会回滚整批修改。省略 `assignments` 时仅更新人员。改派记录进入操作审计。


2026-12-10：Initiative 导入预览合并展示新增、变动和模板缺失项目，缺失项目默认勾选保留；取消勾选并确认后软删除，保留分配与历史快照，并使受影响部门重新确认。支持按变化类型筛选及全部保留缺失项目；版本 revision 防止过期导入。


2026-12-10：项目配置编辑表右侧提供移除按钮和提示；未开始项目显示普通确认，其他状态显示对应业务状态后确认。确认后软删除并保留历史，未保存新增行仅从编辑草稿中移除，其他草稿保持。
