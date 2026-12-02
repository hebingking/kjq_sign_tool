# 库街区签到工具 v2（多账户）

测试用途：多账户、手动 Token/Cookie、验证码登录（不发短信）、可选自动签到。

## 运行

```bat
cd D:\apk-work\kjq_sign_tool
"C:\Users\Administrator\AppData\Local\Xiaomi MiMo\..." 
```

使用本机 Python（标准库即可）：

```bat
python main.py
```

或：

```bat
D:\app\mimo\Xiaomi MiMo\resources\runtimes\win32-x64\python\python.exe main.py
```

## 业务参数默认值（来自抓包，可按账户改）

| 字段 | 默认值 |
|------|--------|
| mobile | `13800000000`（占位，需填自己的） |
| devCode | `436CA9AE005EEBE348CD57783931322456E9017E` |
| distinct_id | `a5793cd2-a507-49b4-912d-c7bc8f257ed8` |
| userId | `28774289` |
| gameId（奖励签到） | `2` |
| gameId（角色/日历） | `3` |
| serverId | `76402e5b20be2c39f095a152090afddc` |
| roleId | `127114631` |
| reqMonth | **留空 = 每次请求自动取当前月**（不再写死 `09`；要补上个月的漏签再手填，如 `09`） |

新添加的账户会自动带上上述默认值；**Token 仍需登录或手填**。登录成功后会用响应覆盖 `userId`（若能解析到）。

## 接口间隔

- **账户间隔秒**：多个账户之间（默认 3–15s）  
- **接口间隔秒**：同一账户内每个接口之间（默认 1–3s，**可调**）  

界面「自动签到」栏可修改；`config.json` 里为 `auto.delaySec` / `auto.stepDelaySec`。

## 使用步骤

1. **添加账户**，填写名称  
2. **凭证二选一**  
   - 手动粘贴 App 抓包得到的 `token`（Cookie 可空）  
   - 或：手机上接收短信 → 填 **手机号 + 验证码** → **登录并写入Token**  
3. 勾选 **奖励签到** / **任务中心签到**（不勾不执行）  
4. 右侧勾选参与执行的账户  
5. **立即签到** 或打开 **自动签到** + 时间范围  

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

- `reqMonth` **必须是当前月份**（`10` = 10 月），否则返回 `code=1501 初始化失败，未查询到活动配置`；本工具留空即自动取当前月。
- `initSignInV2` 返回 `isSigIn=true` 时**不再提交** `signIn/v2`，避免重复签到。
- `code=1501` 在活动期外属正常，工具按「跳过」记录而非 FAIL。

## 配置

`config.json` 与本程序同目录，保存账户与自动签到设置。

## 说明

- **不会**调用发送验证码接口；请用手机收短信。  
- 仅建议自有测试账号；存在服务端风控/限流风险。  
- 网页 Cookie/Token 不能替代 App 登录后的 token。
