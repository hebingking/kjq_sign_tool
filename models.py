"""Shared data structures for kjq_sign_tool."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any


def current_month() -> str:
    """当前月份两位字符串（如 10），供 /encourage/signIn/v2 的 reqMonth 使用。"""
    return f"{datetime.now().month:02d}"


def _as_bool(v: Any, default: bool = False) -> bool:
    """旧配置 / JSON 里可能是 "false"、"0"、None，统一转 bool。"""
    if isinstance(v, bool):
        return v
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return bool(v)
    s = str(v).strip().lower()
    if s in ("1", "true", "yes", "y", "on"):
        return True
    if s in ("0", "false", "no", "n", "off", ""):
        return False
    return default


# 设备/协议级参数默认值（空字段加载时回填）
# 注意：
#   - req_month 不在这里 —— 留空表示「每次请求按当前月份」，避免写死导致跨月不更新
#   - user_id / role_id / server_id 也不在这里 —— 它们是账号数据，
#     userId 由 /user/sdkLogin 响应自动写入，roleId/serverId 由 /user/role/findUserDefaultRole 获取
DEFAULT_BUSINESS = {
    "mobile": "13800000000",
    "dev_code": "436CA9AE005EEBE348CD57783931322456E9017E",
    "distinct_id": "a5793cd2-a507-49b4-912d-c7bc8f257ed8",
    "game_id_sign": "2",
    "game_id_role": "3",
}


@dataclass
class Account:
    # 默认值来自抓包资料（可按账户再改）
    id: str = ""
    name: str = "新账户"
    selected: bool = True
    token: str = ""
    cookie: str = ""
    mobile: str = "13800000000"
    dev_code: str = "436CA9AE005EEBE348CD57783931322456E9017E"
    distinct_id: str = "a5793cd2-a507-49b4-912d-c7bc8f257ed8"
    # 账号数据：登录成功后由 sdkLogin 响应写入，不预置任何人的值
    user_id: str = ""
    game_id_sign: str = "2"
    game_id_role: str = "3"
    # 角色数据：由 /user/role/findUserDefaultRole 获取（界面「获取roleId」）
    server_id: str = ""
    role_id: str = ""
    # 留空 = 每次请求自动取当前月份（推荐）；也可手填其它月份用于补签
    req_month: str = ""
    # 只有置 True 才认 req_month 的字面值；False（默认）时一律按请求时刻取当前月。
    # 旧版没有这个开关，界面会把「显示的当月」回写成字面值，跨月后变成写死的上月 → 1501。
    req_month_locked: bool = False
    last_success_date: str = ""
    last_login_at: str = ""
    # 库洛币余额（查询 getTotalGold 后保存，可能过期）
    gold_num: str = ""
    gold_updated_at: str = ""

    def fill_empty_business_defaults(self) -> None:
        """业务参数为空时，用抓包默认值补齐（token/cookie 不强制填）。"""
        for field_name, default_val in DEFAULT_BUSINESS.items():
            current = getattr(self, field_name, "")
            if current is None or str(current).strip() == "":
                setattr(self, field_name, default_val)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Account":
        # accept both snake and legacy camel keys
        alias = {
            "devCode": "dev_code",
            "distinctId": "distinct_id",
            "userId": "user_id",
            "gameIdSign": "game_id_sign",
            "gameIdRole": "game_id_role",
            "serverId": "server_id",
            "roleId": "role_id",
            "reqMonth": "req_month",
            "reqMonthLocked": "req_month_locked",
            "lastSuccessDate": "last_success_date",
            "lastLoginAt": "last_login_at",
            "goldNum": "gold_num",
            "goldUpdatedAt": "gold_updated_at",
        }
        data = {}
        for k, v in d.items():
            data[alias.get(k, k)] = v
        known = {f for f in cls.__dataclass_fields__}
        # 未提供的字段保留 dataclass 默认值
        base = cls()
        kwargs = {k: v for k, v in data.items() if k in known}
        for k, v in kwargs.items():
            setattr(base, k, v)
        # JSON 里可能是字符串形式的布尔值，统一规整
        base.selected = _as_bool(base.selected, True)
        base.req_month_locked = _as_bool(base.req_month_locked, False)
        base.fill_empty_business_defaults()
        return base


DEFAULT_APP = {
    "channelId": "6",
    "source": "android",
    "version": "3.3.0",
    "versionCode": "30300",
    "userAgent": "okhttp/3.11.0",
    "countryCode": "US",
    "lang": "en",
    "model": "sdk_gphone64_x86_64",
    "osVersion": "34",
    "ip": "10.0.2.15",
}


@dataclass
class AppConfig:
    base_url: str = "https://api.kurobbs.com"
    reward: bool = True
    task_center: bool = True
    task_center_only_query: bool = False
    # 签到前先调 /user/signIn/info，已签则跳过提交（仅社区签 /user/signIn）
    check_sign_info_first: bool = True
    # 角色签到 / 限时签到（同一对接口）：
    #   initSignInV2 查询（活动名、活动期、是否已签）→ signIn/v2 提交（限时签到本体）
    # 两者是同一链，不再区分开关；isSigIn=true 时会跳过提交避免重复签。
    enable_role_sign: bool = False
    # isSigIn=false 且有漏签、库洛币足够时是否补签
    enable_makeup_sign: bool = False
    # 补签消耗库洛币/次（与接口 expendGold 一致，可覆盖）
    makeup_cost_gold: int = 200
    # 读 getTaskProcess 后，未完成的日常任务是否自动执行（浏览/点赞/分享）
    enable_auto_daily_tasks: bool = True
    # 拉帖子列表参数
    forum_id: str = "9"
    forum_search_type: str = "3"
    forum_page_size: int = 20
    auto_enabled: bool = False
    auto_start: str = "08:00"
    auto_end: str = "09:30"
    auto_strategy: str = "random"  # random | start
    delay_min: int = 3
    delay_max: int = 15
    # 同一账户内，每个接口调用之间的间隔（秒），可调
    step_delay_min: float = 2.0
    step_delay_max: float = 5.0
    # 一次性迁移标记：老版本把 reqMonth 写死成 "09"，升级后清一次（之后改成「锁定」开关控制）
    month_auto_migrated: bool = False
    # 自动签到：每日计划时刻（YYYY-MM-DD / HH:MM:SS）与兜底轮询间隔
    planned_date: str = ""
    planned_time: str = ""
    last_auto_run_date: str = ""
    watchdog_sec: int = 300
    token_paths: list[str] = field(
        default_factory=lambda: [
            "data.token",
            "data.userToken",
            "data.user_token",
            "data.accessToken",
        ]
    )
    user_id_paths: list[str] = field(
        default_factory=lambda: ["data.userId", "data.user_id", "data.uid"]
    )
    app: dict = field(default_factory=lambda: dict(DEFAULT_APP))
    accounts: list[Account] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "tasks": {
                "reward": self.reward,
                "task_center": self.task_center,
                "task_center_only_query": self.task_center_only_query,
                "check_sign_info_first": self.check_sign_info_first,
                "enable_role_sign": self.enable_role_sign,
                "enable_makeup_sign": self.enable_makeup_sign,
                "makeup_cost_gold": self.makeup_cost_gold,
                "enable_auto_daily_tasks": self.enable_auto_daily_tasks,
                "forum_id": self.forum_id,
                "forum_search_type": self.forum_search_type,
                "forum_page_size": self.forum_page_size,
            },
            "month_auto_migrated": self.month_auto_migrated,
            "auto": {
                "enabled": self.auto_enabled,
                "start": self.auto_start,
                "end": self.auto_end,
                "strategy": self.auto_strategy,
                "delaySec": [self.delay_min, self.delay_max],
                "stepDelaySec": [self.step_delay_min, self.step_delay_max],
                "plannedDate": self.planned_date,
                "plannedTime": self.planned_time,
                "lastAutoRunDate": self.last_auto_run_date,
                "watchdogSec": self.watchdog_sec,
            },
            "app": self.app,
            "token_paths": self.token_paths,
            "user_id_paths": self.user_id_paths,
            "accounts": [a.to_dict() for a in self.accounts],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "AppConfig":
        cfg = cls()
        cfg.base_url = d.get("base_url") or d.get("baseUrl") or cfg.base_url
        tasks = d.get("tasks") or {}
        cfg.reward = bool(tasks.get("reward", True))
        cfg.task_center = bool(tasks.get("task_center", tasks.get("taskCenter", True)))
        cfg.task_center_only_query = bool(
            tasks.get("task_center_only_query", tasks.get("taskCenterOnlyQuery", False))
        )
        cfg.check_sign_info_first = bool(
            tasks.get("check_sign_info_first", tasks.get("checkSignInfoFirst", True))
        )
        # enable_loop_sign 是 2026-10-02 的临时字段（限时签到后来确认与角色签到同接口），
        # 保留为兼容别名：任一为 true 即视为启用该签到链。
        cfg.enable_role_sign = bool(
            tasks.get("enable_role_sign", tasks.get("enableRoleSign", False))
            or tasks.get("enable_loop_sign", tasks.get("enableLoopSign", False))
        )
        cfg.enable_makeup_sign = bool(tasks.get("enable_makeup_sign", tasks.get("enableMakeupSign", False)))
        try:
            cfg.makeup_cost_gold = int(tasks.get("makeup_cost_gold", tasks.get("makeupCostGold", 200)))
        except (TypeError, ValueError):
            cfg.makeup_cost_gold = 200
        cfg.enable_auto_daily_tasks = bool(
            tasks.get("enable_auto_daily_tasks", tasks.get("enableAutoDailyTasks", True))
        )
        cfg.forum_id = str(tasks.get("forum_id", tasks.get("forumId", "9")) or "9")
        cfg.forum_search_type = str(tasks.get("forum_search_type", tasks.get("forumSearchType", "3")) or "3")
        try:
            cfg.forum_page_size = int(tasks.get("forum_page_size", tasks.get("forumPageSize", 20)) or 20)
        except (TypeError, ValueError):
            cfg.forum_page_size = 20
        auto = d.get("auto") or {}
        cfg.auto_enabled = bool(auto.get("enabled", False))
        cfg.auto_start = auto.get("start") or cfg.auto_start
        cfg.auto_end = auto.get("end") or cfg.auto_end
        cfg.auto_strategy = auto.get("strategy") or cfg.auto_strategy
        delay = auto.get("delaySec") or auto.get("delay_sec") or [3, 15]
        if isinstance(delay, (list, tuple)) and len(delay) >= 2:
            cfg.delay_min, cfg.delay_max = int(delay[0]), int(delay[1])
        step = auto.get("stepDelaySec") or auto.get("step_delay_sec") or [1.0, 3.0]
        if isinstance(step, (list, tuple)) and len(step) >= 2:
            try:
                cfg.step_delay_min = max(0.0, float(step[0]))
                cfg.step_delay_max = max(cfg.step_delay_min, float(step[1]))
            except (TypeError, ValueError):
                pass
        cfg.month_auto_migrated = bool(d.get("month_auto_migrated", False))
        cfg.planned_date = str(auto.get("plannedDate") or auto.get("planned_date") or "")
        cfg.planned_time = str(auto.get("plannedTime") or auto.get("planned_time") or "")
        cfg.last_auto_run_date = str(
            auto.get("lastAutoRunDate") or auto.get("last_auto_run_date") or ""
        )
        try:
            cfg.watchdog_sec = int(auto.get("watchdogSec") or auto.get("watchdog_sec") or 300)
        except (TypeError, ValueError):
            cfg.watchdog_sec = 300
        if cfg.watchdog_sec < 30:
            cfg.watchdog_sec = 300
        if isinstance(d.get("app"), dict):
            merged = dict(DEFAULT_APP)
            merged.update(d["app"])
            cfg.app = merged
        if d.get("token_paths"):
            cfg.token_paths = list(d["token_paths"])
        if d.get("user_id_paths"):
            cfg.user_id_paths = list(d["user_id_paths"])
        accounts_raw = d.get("accounts") or []
        cfg.accounts = [Account.from_dict(x) for x in accounts_raw]
        return cfg
