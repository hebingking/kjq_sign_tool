# 库街区签到工具 v2（多账户）

测试用途：多账户、手动 Token/Cookie、验证码登录（不发短信）、可选自动签到。

> 仅供自有测试账号使用。签到逻辑由抓包还原，存在服务端风控风险，请自行评估。

## 功能

- 多账户管理，逐账户勾选是否参与执行
- 社区签到 / 任务中心 / 角色限时签到（`initSignInV2` + `signIn/v2`）
- **补签**：查询漏签天数与库洛币余额 → 确认后循环补到清零（无进展即停，避免重复扣币）
- **掉线提醒**：接口返回 `code=220 登录已过期` 时，声音 + 托盘气泡 + 置顶弹窗；同一账号 10 分钟内只提醒一次
- **掉线短路**：当前账号后续接口不再请求，其他账号不受影响
- 定时调度：时间窗口内随机/定点执行 + 5 分钟兜底轮询
- 系统托盘：关闭窗口可最小化后台运行

## 运行

仅需 Python 3.9+ 标准库（tkinter + urllib），可选 `pystray` + `pillow` 启用托盘：

```bat
pip install pystray pillow   :: 可选，装不上时自动降级为任务栏最小化
python main.py
```

打包（单文件、无控制台）：

```bat
pip install pyinstaller
pyinstaller kjq_sign_tool.spec
```

## 参数来源

只有设备级参数预置在代码里；**账号与角色数据全部由接口返回，不预置任何人的值**。

| 字段 | 来源 |
|------|------|
| mobile | 登录时自己填（代码里仅为占位 `13800000000`） |
| devCode | 设备指纹，默认值可直接用 |
| distinct_id | 设备指纹，默认值可直接用 |
| userId | **登录成功后**由 `/user/sdkLogin` 响应自动写入 |
| roleId | **点「获取roleId」**由 `/user/role/findUserDefaultRole` 自动写入 |
| serverId | 同上，随 roleId 一起写入 |
| gameId（奖励签到 / 角色日历） | 协议常量 `2` / `3` |
| reqMonth | 默认不写死，每次请求取当前月；补上个月漏签时勾选「锁定月份」再填，如 `09` |

> 手动粘贴 token 的用户：userId 可从 token 对应的账号信息里得到，或直接走一次「获取roleId」；
> 未填 userId / roleId / serverId 时，角色签到相关接口会失败。

## 接口间隔

- **账户间隔秒**：多个账户之间（默认 3–15s）  
- **接口间隔秒**：同一账户内每个接口之间（默认 1–3s，**可调**）  

界面「自动签到」栏可修改；`config.json` 里为 `auto.delaySec` / `auto.stepDelaySec`。

## 使用步骤

1. **添加账户**，填写名称  
2. **凭证二选一**  
   - 手动粘贴 App 抓包得到的 `token`（Cookie 可空）  
   - 或：手机上接收短信 → 填 **手机号 + 验证码** → **登录并写入Token**（成功后自动写入 `userId`）  
3. 点 **获取roleId** → 自动写入 `roleId` / `serverId`  
4. 勾选 **奖励签到** / **任务中心签到**（不勾不执行）  
5. 右侧勾选参与执行的账户  
6. **立即签到** 或打开 **自动签到** + 时间范围  

## 接口（默认）

| 勾选项 | 接口 |
|--------|------|
| **限时签到 / 角色签到 v2** | `POST /encourage/signIn/initSignInV2`（查询）→ `POST /encourage/signIn/v2`（提交，带 `reqMonth`） |
| 奖励签到 | `POST /user/signIn` |
| 任务中心签到 | `POST /encourage/level/getTaskProcess`；未勾「仅查询」时同时调用 `/user/signIn` |
| 登录 | `POST /user/sdkLogin`（body: mobile, code, devCode, gameList） |

### 「限时签到」不是独立接口（2026-10-02 确认）

限时签到活动期内的签到，走的就是**角色签到那一对接口**，没有单独的 URL：

| 抓包 | 接口 | 作用 |
|------|------|------|
| 图二（`loopSignName` / `eventStartTimes` / `signInGoodsConfigs` / `isSigIn`） | `POST /encourage/signIn/initSignInV2` | **查询**：活动名、活动期、奖池档位、今日是否已签 |
| 图一（`todayList` / `tomorrowList`） | `POST /encourage/signIn/v2` | **提交**：限时签到本体，返回今/明奖励 |

要点：

- `reqMonth` **必须是当前月份**（`10` = 10 月），否则返回 `code=1501 初始化失败，未查询到活动配置`；本工具默认按请求时刻取当前月，只有勾选「锁定月份」时才用指定值。
- `initSignInV2` 返回 `isSigIn=true` 时**不再提交** `signIn/v2`，避免重复签到。
- `code=1501` 在活动期外属正常，工具按「跳过」记录而非 FAIL。

## 配置

`config.json` 与本程序同目录，保存账户与自动签到设置。首次运行会自动生成一份默认配置；
仓库内另附 `config.example.json`（示例，`token` / `cookie` 为空、手机号为占位符），需要时可复制：

```bat
copy config.example.json config.json
```

> **注意**：`config.json` 含账号 token / cookie / 手机号，已在 `.gitignore` 中排除，**不要提交到仓库**。
> 日志 `run.log` 同样不入库。

`verify_chain.py`（接口连通性自测）的凭证从环境变量读取，不硬编码：

```bat
set KJQ_TOKEN=eyJ...
set KJQ_COOKIE=user_token=eyJ...
python verify_chain.py
```

## 说明

- **不会**调用发送验证码接口；请用手机收短信。  
- 仅建议自有测试账号；存在服务端风控/限流风险。  
- 网页 Cookie/Token 不能替代 App 登录后的 token。
