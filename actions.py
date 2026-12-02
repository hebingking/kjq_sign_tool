"""Sign-in actions mapped from captured APIs."""
from __future__ import annotations

import random
import time
from typing import Any, Callable

import client
from client import post_form
from models import Account, AppConfig, current_month

LogFn = Callable[[str], None]

# ---------------------------------------------------------------------------
# 关于「限时签到」：它不是第三个接口，就是角色签到那两条（2026-10-02 已确认）
#   查询（活动/奖池/是否已签）→ POST /encourage/signIn/initSignInV2
#   提交（限时签到本体）      → POST /encourage/signIn/v2（带 reqMonth）
# 所以这里不再单独实现，由 init_sign_in_v2() + sign_in_v2() 承担。
# 日志里的 code=1501「初始化失败，未查询到活动配置」= reqMonth 与该活动月份不匹配。
# ---------------------------------------------------------------------------


def _step_sleep(cfg: AppConfig, log: LogFn, label: str = "") -> None:
    """Sleep between two API calls inside one account chain."""
    lo = float(getattr(cfg, "step_delay_min", 1.0) or 0)
    hi = float(getattr(cfg, "step_delay_max", 3.0) or 0)
    if hi < lo:
        hi = lo
    if hi <= 0 and lo <= 0:
        return
    delay = random.uniform(lo, hi) if hi > lo else lo
    if delay <= 0:
        return
    tag = f"（{label}后）" if label else ""
    log(f"接口间隔 {delay:.2f}s {tag}")
    time.sleep(delay)


def _ok(status: int, body: object) -> tuple[bool, str]:
    if status != 200:
        return False, f"HTTP {status}"
    if isinstance(body, dict):
        code = body.get("code")
        msg = str(body.get("msg") or body.get("message") or "")
        # 1511：今日已签，视为成功（避免自动任务反复标失败）
        if str(code) == "1511" or "重复签到" in msg:
            return True, f"code={code} {msg}".strip()
        if code is not None and str(code) != "200":
            return False, f"code={code} {msg}".strip()
        return True, f"code={code} {msg}".strip()
    return True, str(body)[:120]


def resolve_req_month(acc: Account) -> tuple[str, str]:
    """决定 reqMonth 与其来源说明。

    只有用户显式「锁定月份」（req_month_locked=True 且填了值）时才用字面值；
    其余一律按请求时刻取当前月。这样即使配置里残留旧月份，也不会再报 1501。
    """
    manual = (acc.req_month or "").strip()
    if bool(getattr(acc, "req_month_locked", False)) and manual:
        return manual, "账户锁定"
    return current_month(), "当前月自动"


def role_sign_state(data: dict) -> dict:
    """把 initSignInV2 的 data 归一成补签需要的字段。

    返回 {is_sig, omission(漏签天数), expend(单次消耗库洛币), expend_num(可补次数)}。
    """
    def _int(v: Any, default: int = 0) -> int:
        try:
            return int(v)
        except (TypeError, ValueError):
            return default

    raw_sig = data.get("isSigIn") if isinstance(data, dict) else None
    if raw_sig in (True, 1, "1", "true", "True"):
        is_sig: bool | None = True
    elif raw_sig in (False, 0, "0", "false", "False"):
        is_sig = False
    else:
        is_sig = None
    return {
        "is_sig": is_sig,
        "omission": _int(data.get("omissionNnm") if isinstance(data, dict) else None, 0),
        "expend": _int(data.get("expendGold") if isinstance(data, dict) else None, 0),
        "expend_num": _int(data.get("expendNum") if isinstance(data, dict) else None, 0),
    }


def get_total_gold(cfg: AppConfig, acc: Account, log: LogFn) -> tuple[bool, str, int | None]:
    """POST /encourage/gold/getTotalGold — 库洛币余额."""
    log(f"[{acc.name}] 库洛币 POST /encourage/gold/getTotalGold")
    status, body = post_form(cfg, acc, "/encourage/gold/getTotalGold", {})
    log(f"[{acc.name}] 库洛币 -> {status} {_snip(body)}")
    ok, msg = _ok(status, body)
    gold = None
    if isinstance(body, dict) and isinstance(body.get("data"), dict):
        g = body["data"].get("goldNum")
        if g is not None:
            try:
                gold = int(g)
            except (TypeError, ValueError):
                gold = None
    return ok, msg, gold


def init_sign_in_v2(cfg: AppConfig, acc: Account, log: LogFn) -> tuple[bool, str, dict]:
    """POST /encourage/signIn/initSignInV2 — 角色签到状态（gameId=3）."""
    data = {
        "gameId": acc.game_id_role or "3",
        "serverId": acc.server_id or "",
        "roleId": acc.role_id or "",
        "userId": acc.user_id or "",
    }
    log(
        f"[{acc.name}] 角色签到状态 POST /encourage/signIn/initSignInV2 "
        f"gameId={data['gameId']} roleId={data['roleId']}"
    )
    status, body = post_form(cfg, acc, "/encourage/signIn/initSignInV2", data)
    log(f"[{acc.name}] initSignInV2 -> {status} {_snip(body, 240)}")
    ok, msg = _ok(status, body)
    data_obj = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else {}
    return ok, msg, data_obj or {}


def sign_in_v2(cfg: AppConfig, acc: Account, log: LogFn) -> tuple[bool, str, dict]:
    """POST /encourage/signIn/v2 — 角色签到日历/状态（gameId=3）.

    reqMonth：只有锁定月份时才用账户字面值，否则每次请求取当前月（跨月自动更新）。
    """
    month, src = resolve_req_month(acc)
    data = {
        "gameId": acc.game_id_role or "3",
        "serverId": acc.server_id or "",
        "roleId": acc.role_id or "",
        "userId": acc.user_id or "",
        "reqMonth": month,
    }
    log(
        f"[{acc.name}] 角色签到v2 POST /encourage/signIn/v2 "
        f"gameId={data['gameId']} roleId={data['roleId']} reqMonth={month}（{src}）"
    )
    if src == "账户锁定" and month != current_month():
        log(f"[{acc.name}] 注意：锁定月份 {month} 与当前月 {current_month()} 不同，接口可能返回 1501")
    status, body = post_form(cfg, acc, "/encourage/signIn/v2", data)
    log(f"[{acc.name}] signIn/v2 -> {status} {_snip(body, 240)}")
    ok, msg = _ok(status, body)
    data_obj = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else {}
    return ok, msg, data_obj or {}


def find_user_default_role(cfg: AppConfig, acc: Account, log: LogFn) -> tuple[bool, str, dict]:
    """POST /user/role/findUserDefaultRole — 拉取默认游戏角色，用于回填 roleId 等."""
    data = {}
    # 部分环境可传 gameId；先空 Body，失败可再带 gameId
    log(f"[{acc.name}] 获取角色 POST /user/role/findUserDefaultRole")
    status, body = post_form(cfg, acc, "/user/role/findUserDefaultRole", data)
    log(f"[{acc.name}] findUserDefaultRole -> {status} {_snip(body, 260)}")
    ok, msg = _ok(status, body)
    picked: dict = {}
    if not ok or not isinstance(body, dict):
        return ok, msg, picked
    data_obj = body.get("data") if isinstance(body.get("data"), dict) else {}
    roles = data_obj.get("defaultRoleList") or data_obj.get("roleList") or []
    if not isinstance(roles, list) or not roles:
        # 单个角色对象
        if isinstance(data_obj, dict) and (data_obj.get("id") or data_obj.get("roleId")):
            roles = [data_obj]
    want_game = str(acc.game_id_role or "3")
    chosen = None
    for r in roles:
        if not isinstance(r, dict):
            continue
        gid = str(r.get("gameId") if r.get("gameId") is not None else "")
        is_def = r.get("isDefault")
        if gid == want_game and (is_def is True or is_def == 1 or is_def == "1"):
            chosen = r
            break
    if chosen is None:
        for r in roles:
            if isinstance(r, dict) and str(r.get("gameId") if r.get("gameId") is not None else "") == want_game:
                chosen = r
                break
    if chosen is None and roles:
        r0 = roles[0]
        if isinstance(r0, dict):
            chosen = r0
    if not chosen:
        return ok, msg or "响应中无角色列表", picked

    def _id(obj: dict) -> str:
        # 优先 roleId，再 id（列表项里 id 可能是另一套主键）
        for k in ("roleId", "role_id", "id"):
            if obj.get(k) is not None and str(obj.get(k)).strip():
                return str(obj.get(k)).strip()
        return ""

    # 若有独立 roleId 字段，优先用于 picked
    picked_role = ""
    if isinstance(chosen, dict):
        for k in ("roleId", "role_id"):
            if chosen.get(k) is not None and str(chosen.get(k)).strip():
                picked_role = str(chosen.get(k)).strip()
                break
    picked = {
        "roleId": picked_role or _id(chosen),
        "roleRecordId": str(chosen.get("id") or ""),
        "gameId": str(chosen.get("gameId") if chosen.get("gameId") is not None else acc.game_id_role or ""),
        "serverId": str(
            chosen.get("serverId")
            or chosen.get("server_id")
            or chosen.get("gameServerId")
            or ""
        ),
        "userId": str(chosen.get("userId") or ""),
        "roleName": str(chosen.get("roleName") or chosen.get("name") or ""),
        "serverName": str(chosen.get("serverName") or ""),
        "isDefault": chosen.get("isDefault"),
        "raw_keys": sorted(list(chosen.keys()))[:24],
    }
    log(
        f"[{acc.name}] 解析角色 roleId={picked['roleId']} gameId={picked['gameId']} "
        f"serverId={picked['serverId']} name={picked['roleName']} isDefault={picked['isDefault']}"
    )
    return ok, msg, picked


def reple_sign_in_v2(cfg: AppConfig, acc: Account, log: LogFn) -> tuple[bool, str]:
    """POST /encourage/signIn/repleSigInV2 — 角色补签（消耗库洛币）.

    补签同样带 reqMonth：默认按当前月；要补上个月请勾「锁定月份」并手填（如 09）。
    """
    month, src = resolve_req_month(acc)
    data = {
        "gameId": acc.game_id_role or "3",
        "serverId": acc.server_id or "",
        "roleId": acc.role_id or "",
        "userId": acc.user_id or "",
        "reqMonth": month,
    }
    log(f"[{acc.name}] 补签 POST /encourage/signIn/repleSigInV2 reqMonth={month}（{src}）")
    status, body = post_form(cfg, acc, "/encourage/signIn/repleSigInV2", data)
    log(f"[{acc.name}] 补签 -> {status} {_snip(body)}")
    return _ok(status, body)


def makeup_sign_until_clear(
    cfg: AppConfig,
    acc: Account,
    log: LogFn,
    start_omission: int | None = None,
    max_rounds: int = 5,
) -> dict:
    """连续补签，每次补完复查漏签天数，直到补完或没有进展。

    - 一次补签可能只补 1 天，也可能一次补齐，所以每轮都复查。
    - 复查发现漏签数没有下降就停止，避免重复扣库洛币。
    返回 {ok, done(成功提交次数), remaining(剩余漏签), detail}
    """
    client.clear_offline(acc)
    done = 0
    prev = start_omission
    remaining = start_omission
    for _ in range(max(1, int(max_rounds))):
        if client.is_offline(acc):
            return {
                "ok": False,
                "done": done,
                "remaining": remaining,
                "detail": "账号已掉线（登录过期），补签中止，请重新登录后再试",
            }
        ok, msg = reple_sign_in_v2(cfg, acc, log)
        if not ok:
            if client.is_offline(acc):
                return {
                    "ok": False,
                    "done": done,
                    "remaining": remaining,
                    "detail": "账号已掉线（登录过期），补签中止，请重新登录后再试",
                }
            return {
                "ok": False,
                "done": done,
                "remaining": remaining,
                "detail": f"第 {done + 1} 次补签失败：{msg}",
            }
        done += 1
        _step_sleep(cfg, log, "repleSigInV2")
        ok2, msg2, d2 = init_sign_in_v2(cfg, acc, log)
        if not ok2:
            return {
                "ok": True,
                "done": done,
                "remaining": remaining,
                "detail": f"补签提交成功 {done} 次；复查状态失败：{msg2}",
            }
        remaining = role_sign_state(d2)["omission"]
        log(f"[{acc.name}] 补签复查：第 {done} 次后剩余漏签 {remaining}")
        if remaining <= 0:
            return {
                "ok": True,
                "done": done,
                "remaining": 0,
                "detail": f"补签完成：共提交 {done} 次，漏签已清零",
            }
        if prev is not None and remaining >= prev:
            return {
                "ok": True,
                "done": done,
                "remaining": remaining,
                "detail": (
                    f"补签提交 {done} 次后剩余仍为 {remaining} 天，"
                    f"接口可能限制每天可补次数（expendNum），可稍后再试"
                ),
            }
        prev = remaining
        _step_sleep(cfg, log, "initSignInV2")
    return {
        "ok": True,
        "done": done,
        "remaining": remaining,
        "detail": f"已达单轮上限 {max_rounds} 次，剩余漏签 {remaining}；可再次点击补签",
    }


def sign_in_info(cfg: AppConfig, acc: Account, log: LogFn) -> tuple[bool, str, dict]:
    """POST /user/signIn/info — 查询今日签到状态. Body: gameId=2."""
    data = {"gameId": acc.game_id_sign or "2"}
    log(f"[{acc.name}] 签到状态 POST /user/signIn/info gameId={data['gameId']}")
    status, body = post_form(cfg, acc, "/user/signIn/info", data)
    log(f"[{acc.name}] 签到状态 -> {status} {_snip(body)}")
    ok, msg = _ok(status, body)
    info = body if isinstance(body, dict) else {}
    data_obj = info.get("data") if isinstance(info.get("data"), dict) else {}
    return ok, msg, data_obj


def reward_sign_in(cfg: AppConfig, acc: Account, log: LogFn) -> tuple[bool, str]:
    """POST /user/signIn — 社区每日签到 / 奖励签到."""
    data = {
        "gameId": acc.game_id_sign or "2",
        "geeTestData": "",
    }
    log(f"[{acc.name}] 奖励签到 POST /user/signIn gameId={data['gameId']}")
    status, body = post_form(cfg, acc, "/user/signIn", data)
    log(f"[{acc.name}] 奖励签到 -> {status} {body}")
    return _ok(status, body)


def forum_list(cfg: AppConfig, acc: Account, log: LogFn) -> tuple[bool, str, list[dict]]:
    """POST /forum/list — 取帖子列表，供浏览/点赞/分享."""
    data = {
        "forumId": getattr(cfg, "forum_id", "9") or "9",
        "gameId": acc.game_id_role or "3",
        "pageIndex": "1",
        "pageSize": str(getattr(cfg, "forum_page_size", 20) or 20),
        "searchType": getattr(cfg, "forum_search_type", "3") or "3",
        "timeType": "0",
        "topicId": "0",
    }
    log(f"[{acc.name}] 帖子列表 POST /forum/list forumId={data['forumId']} gameId={data['gameId']}")
    status, body = post_form(cfg, acc, "/forum/list", data)
    ok, msg = _ok(status, body)
    posts: list[dict] = []
    if isinstance(body, dict) and isinstance(body.get("data"), dict):
        pl = body["data"].get("postList") or []
        if isinstance(pl, list):
            posts = [p for p in pl if isinstance(p, dict) and p.get("postId")]
    log(f"[{acc.name}] 帖子列表 -> {status} count={len(posts)}")
    return ok, msg, posts


def get_post_detail(cfg: AppConfig, acc: Account, post_id: str, log: LogFn) -> tuple[bool, str]:
    """POST /forum/getPostDetail — 浏览帖子详情（日常任务「浏览」）."""
    data = {
        "isOnlyPublisher": "0",
        "postId": str(post_id),
        "showOrderType": "2",
    }
    log(f"[{acc.name}] 浏览详情 POST /forum/getPostDetail postId={post_id}")
    status, body = post_form(cfg, acc, "/forum/getPostDetail", data)
    log(f"[{acc.name}] 浏览详情 -> {status} {_snip(body, 120)}")
    return _ok(status, body)


def _post_author_id(post: dict) -> str:
    # /forum/list 实测作者字段为 userId
    for k in (
        "userId",
        "toUserId",
        "publisherUserId",
        "publisherId",
        "uid",
        "authorId",
        "createUserId",
    ):
        v = post.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""


def forum_like(cfg: AppConfig, acc: Account, post: dict, log: LogFn) -> tuple[bool, str]:
    """POST /forum/like — 点赞帖子（日常任务「点赞」）."""
    post_id = str(post.get("postId") or "")
    forum_id = str(post.get("gameForumId") or post.get("forumId") or getattr(cfg, "forum_id", "15") or "15")
    game_id = str(post.get("gameId") or acc.game_id_role or "3")
    to_uid = _post_author_id(post)
    data = {
        "forumId": forum_id,
        "gameId": game_id,
        "likeType": "1",
        "operateType": "1",
        "postCommentId": "0",
        "postCommentReplyId": "0",
        "postId": post_id,
        "postType": "1",
        "toUserId": to_uid,
    }
    log(f"[{acc.name}] 点赞 POST /forum/like postId={post_id} forumId={forum_id} toUserId={to_uid}")
    status, body = post_form(cfg, acc, "/forum/like", data)
    log(f"[{acc.name}] 点赞 -> {status} {_snip(body, 120)}")
    return _ok(status, body)


def share_task(cfg: AppConfig, acc: Account, post_id: str, log: LogFn) -> tuple[bool, str]:
    """POST /encourage/level/shareTask — 分享任务上报."""
    data = {
        "gameId": acc.game_id_role or "3",
        "postId": str(post_id),
    }
    log(f"[{acc.name}] 分享任务 POST /encourage/level/shareTask postId={post_id}")
    status, body = post_form(cfg, acc, "/encourage/level/shareTask", data)
    log(f"[{acc.name}] 分享任务 -> {status} {_snip(body, 120)}")
    return _ok(status, body)


def _task_remain(task: dict) -> int:
    try:
        need = int(task.get("needActionTimes") or 0)
    except (TypeError, ValueError):
        need = 0
    try:
        done = int(task.get("completeTimes") or 0)
    except (TypeError, ValueError):
        done = 0
    # process 有时是 0~1 的浮点
    try:
        proc = float(task.get("process") or 0)
    except (TypeError, ValueError):
        proc = 0.0
    if need > 0 and done >= need:
        return 0
    if need > 0 and proc >= 1.0:
        return 0
    return max(0, need - done)


def run_daily_tasks_from_process(
    cfg: AppConfig,
    acc: Account,
    task_data: dict,
    log: LogFn,
    results: list,
) -> None:
    """根据 getTaskProcess 结果，对未完成日常任务调用对应接口."""
    if not getattr(cfg, "enable_auto_daily_tasks", True):
        log(f"[{acc.name}] 未开启自动日常任务，跳过")
        return

    daily = []
    if isinstance(task_data, dict):
        # 响应结构：{code, data:{dailyTask:[...], growTask:[...]}}
        data_obj = task_data.get("data") if isinstance(task_data.get("data"), dict) else task_data
        daily = data_obj.get("dailyTask") or []
    if not isinstance(daily, list) or not daily:
        log(f"[{acc.name}] dailyTask 为空，无自动任务")
        return

    # 汇总未完成项
    pending_browse = pending_like = pending_share = 0
    for t in daily:
        if not isinstance(t, dict):
            continue
        remark = str(t.get("remark") or "")
        remain = _task_remain(t)
        if remain <= 0:
            continue
        if "浏览" in remark:
            pending_browse = max(pending_browse, remain)
        elif "点赞" in remark:
            pending_like = max(pending_like, remain)
        elif "分享" in remark:
            pending_share = max(pending_share, remain)
        elif "签到" in remark:
            log(f"[{acc.name}] 任务「{remark}」未完成，由社区签到链处理")
        else:
            log(f"[{acc.name}] 未识别任务「{remark}」 remain={remain}，跳过自动执行")

    log(
        f"[{acc.name}] 日常任务待做: 浏览={pending_browse} 点赞={pending_like} 分享={pending_share}"
    )
    if pending_browse <= 0 and pending_like <= 0 and pending_share <= 0:
        results.append(("日常任务", True, "均已完成或无匹配项"))
        return

    need_posts = max(pending_browse, pending_like, pending_share)
    ok_l, msg_l, posts = forum_list(cfg, acc, log)
    results.append(("帖子列表", ok_l, f"{msg_l} n={len(posts)}"))
    _step_sleep(cfg, log, "forum/list")
    if client.is_offline(acc):
        results.append(("日常任务", False, "已掉线，跳过浏览/点赞/分享"))
        log(f"[{acc.name}] 已掉线，跳过日常任务（浏览/点赞/分享）")
        return
    if not posts:
        results.append(("日常任务", False, "无可用帖子"))
        return

    # 浏览
    for i in range(min(pending_browse, len(posts))):
        if client.is_offline(acc):
            results.append(("日常任务", False, "浏览过程中掉线，已中止"))
            return
        pid = posts[i % len(posts)].get("postId")
        ok, msg = get_post_detail(cfg, acc, str(pid), log)
        results.append((f"浏览帖子{i+1}", ok, msg))
        if i < pending_browse - 1:
            _step_sleep(cfg, log, "getPostDetail")

    if pending_browse > 0 and (pending_like > 0 or pending_share > 0):
        _step_sleep(cfg, log, "browse done")

    # 点赞（不同帖子，isLike=0 优先）
    like_candidates = [p for p in posts if not p.get("isLike")] or posts
    like_candidates = like_candidates[: max(pending_like, 0)]
    for i, post in enumerate(like_candidates):
        if pending_like <= 0:
            break
        if client.is_offline(acc):
            results.append(("日常任务", False, "点赞过程中掉线，已中止"))
            return
        ok, msg = forum_like(cfg, acc, post, log)
        results.append((f"点赞{i+1}", ok, msg))
        if i < len(like_candidates) - 1:
            _step_sleep(cfg, log, "forum/like")

    if pending_like > 0 and pending_share > 0:
        _step_sleep(cfg, log, "like done")

    # 分享（用列表靠后的帖子，避免与浏览完全同一帖）
    if pending_share > 0 and not client.is_offline(acc):
        share_post = posts[min(len(posts) - 1, max(0, len(posts) // 2))]
        pid = str(share_post.get("postId") or "")
        ok, msg = share_task(cfg, acc, pid, log)
        results.append(("分享任务", ok, msg))

    if client.is_offline(acc):
        results.append(("日常任务", False, "已掉线，跳过任务复查"))
        return

    # 复查任务进度
    _step_sleep(cfg, log, "share/like")
    ok_r, msg_r, data_r = task_center_process(cfg, acc, log)
    results.append(("任务复查", ok_r, msg_r))
    if isinstance(data_r, dict) and isinstance(data_r.get("data"), dict):
        for t in (data_r["data"].get("dailyTask") or []):
            if isinstance(t, dict):
                log(
                    f"[{acc.name}] 复查 {t.get('remark')}: "
                    f"{t.get('completeTimes')}/{t.get('needActionTimes')} "
                    f"process={t.get('process')}"
                )


def task_center_process(cfg: AppConfig, acc: Account, log: LogFn) -> tuple[bool, str, dict]:
    """POST /encourage/level/getTaskProcess — 任务中心进度查询."""
    data = {
        "gameId": "0",
        "userId": acc.user_id or "",
    }
    log(f"[{acc.name}] 任务中心查询 POST /encourage/level/getTaskProcess userId={data['userId']}")
    status, body = post_form(cfg, acc, "/encourage/level/getTaskProcess", data)
    log(f"[{acc.name}] 任务中心查询 -> {status} {_snip(body)}")
    ok, msg = _ok(status, body)
    return ok, msg, body if isinstance(body, dict) else {}


def _snip(body: object, n: int = 180) -> str:
    s = str(body)
    return s if len(s) <= n else s[:n] + "..."


def run_checked_actions(
    cfg: AppConfig,
    acc: Account,
    log: LogFn,
) -> dict:
    """
    Execute only checked task types for one account.
    If both reward and task_center (with submit) are on, call /user/signIn once.
    """
    want_reward = bool(cfg.reward)
    want_task = bool(cfg.task_center)
    task_only_query = bool(cfg.task_center_only_query)
    want_role = bool(getattr(cfg, "enable_role_sign", False))
    want_makeup = bool(getattr(cfg, "enable_makeup_sign", False))

    # 掉线状态只对「本次执行」有效：每次进入都重新探测，
    # 避免 token 已恢复却因为上次的掉线标记而一个请求都不发。
    client.clear_offline(acc)

    results: list[tuple[str, bool, str]] = []
    if not want_reward and not want_task and not want_role and not want_makeup:
        return {
            "ok": False,
            "detail": "未勾选任何签到项目（奖励/任务中心/角色签到v2/角色补签）",
            "results": [],
        }

    def _summary(extra: str = "") -> dict:
        """汇总结果；extra 用于说明提前终止的原因。"""

        def _mark(name: str, ok: bool, msg: str) -> str:
            if ok and "跳过" in msg:
                return f"{name}:跳过"
            return f"{name}:{'OK' if ok else 'FAIL'}"

        overall = any(ok for _, ok, _ in results) if results else False
        detail = "; ".join(_mark(n, o, m) for n, o, m in results)
        if extra:
            detail = f"{detail} | {extra}" if detail else extra
        return {
            "ok": overall,
            "results": results,
            "detail": detail,
            "offline": client.is_offline(acc),
        }

    def _stop_if_offline(stage: str) -> bool:
        """掉线后不再打后续接口：每个阶段开始前检查一次。"""
        if not client.is_offline(acc):
            return False
        log(f"[{acc.name}] 已掉线，跳过「{stage}」及之后的所有请求")
        return True

    # Submit community sign-in at most once
    need_submit = want_reward or (want_task and not task_only_query)
    skip_submit = False
    if need_submit and getattr(cfg, "check_sign_info_first", True):
        ok_i, msg_i, data_i = sign_in_info(cfg, acc, log)
        results.append(("签到状态info", ok_i, msg_i))
        has = data_i.get("hasSignIn")
        cont = data_i.get("continueDays")
        if ok_i and has is True:
            skip_submit = True
            log(f"[{acc.name}] info: 已签到 hasSignIn=true continueDays={cont}，跳过提交")
        if ok_i and want_task:
            _step_sleep(cfg, log, "signIn/info")

    if _stop_if_offline("社区签到提交"):
        return _summary("已掉线，终止本账号后续请求")

    if need_submit and not skip_submit:
        ok, msg = reward_sign_in(cfg, acc, log)
        label = "奖励签到" if want_reward and not want_task else "签到提交"
        if want_reward and want_task and not task_only_query:
            label = "签到提交(奖励+任务)"
        results.append((label, ok, msg))
        if want_task:
            _step_sleep(cfg, log, label)
    elif need_submit and skip_submit:
        results.append(("签到提交", True, "info显示已签到，跳过"))

    if _stop_if_offline("任务中心"):
        return _summary("已掉线，终止本账号后续请求")

    if want_task:
        ok, msg, body_obj = task_center_process(cfg, acc, log)
        results.append(("任务中心查询", ok, msg))
        # 读完进度后：未完成的浏览/点赞/分享等自动执行
        if ok and getattr(cfg, "enable_auto_daily_tasks", True):
            _step_sleep(cfg, log, "getTaskProcess")
            run_daily_tasks_from_process(cfg, acc, body_obj, log, results)

    if _stop_if_offline("角色签到/补签"):
        return _summary("已掉线，终止本账号后续请求")

    # 角色签到链（gameId=3）：initSignInV2 + signIn/v2；可选补签
    if getattr(cfg, "enable_role_sign", False):
        ok_i2, msg_i2, d2 = init_sign_in_v2(cfg, acc, log)
        results.append(("角色签到initV2", ok_i2, msg_i2))
        if _stop_if_offline("角色签到v2 / 库洛币 / 补签"):
            return _summary("已掉线，终止本账号后续请求")
        is_sig = d2.get("isSigIn")
        omission = d2.get("omissionNnm")
        expend = d2.get("expendGold")
        try:
            omission_n = int(omission) if omission is not None else 0
        except (TypeError, ValueError):
            omission_n = 0
        try:
            expend_n = int(expend) if expend is not None else int(getattr(cfg, "makeup_cost_gold", 200))
        except (TypeError, ValueError):
            expend_n = int(getattr(cfg, "makeup_cost_gold", 200))
        log(
            f"[{acc.name}] 角色签 isSigIn={is_sig} omission={omission} "
            f"expendGold={expend} sigInNum={d2.get('sigInNum')} repleNum={d2.get('repleNum')}"
        )
        activity = d2.get("loopSignName") or "角色签到"
        period = f"{d2.get('eventStartTimes') or '?'} ~ {d2.get('eventEndTimes') or '?'}"
        if ok_i2 and (is_sig is True or is_sig == 1 or is_sig == "1"):
            # initSignInV2 已表明今日已签 → 不再提交 /encourage/signIn/v2，避免重复签
            log(f"[{acc.name}] 限时签到（{activity}）今日已签，跳过提交")
            results.append(("角色签到v2(限时)", True, "initSignInV2 显示今日已签，跳过提交"))
            _step_sleep(cfg, log, "initSignInV2(已签跳过)")
        else:
            # 角色签到 v2 = 限时签到本体（活动期：{activity}）
            log(f"[{acc.name}] 限时签到（{activity}）活动期 {period}")
            _step_sleep(cfg, log, "initSignInV2")
            ok_v2, msg_v2, d_v2 = sign_in_v2(cfg, acc, log)
            if not ok_v2 and "1501" in msg_v2:
                # 1501 = 未查询到活动配置：多因 reqMonth 与活动月份不符（或活动期外）
                msg_v2 = f"{msg_v2}（跳过：检查 reqMonth 是否当前月 / 活动期 {period}）"
                log(f"[{acc.name}] {msg_v2}")
                results.append(("角色签到v2(限时)", True, msg_v2))
            else:
                results.append(("角色签到v2(限时)", ok_v2, msg_v2))
            if isinstance(d_v2, dict) and d_v2:
                today = d_v2.get("todayList") or []
                goods = ", ".join(
                    f"{g.get('goodsId')}x{g.get('goodsNum')}" for g in today if isinstance(g, dict)
                )
                log(
                    f"[{acc.name}] 限时签到奖励 今日={goods or '无'} "
                    f"明日={len(d_v2.get('tomorrowList') or [])} 项"
                )
            _step_sleep(cfg, log, "signIn/v2")

        ok_g, msg_g, gold = get_total_gold(cfg, acc, log)
        results.append(("库洛币", ok_g, f"{msg_g} goldNum={gold}"))
        _step_sleep(cfg, log, "getTotalGold")
        if getattr(cfg, "enable_makeup_sign", False):
            gold_ok = gold is not None and gold >= expend_n
            if ok_i2 and is_sig is False and omission_n > 0 and gold_ok:
                ok_r, msg_r = reple_sign_in_v2(cfg, acc, log)
                results.append(("角色补签", ok_r, msg_r))
            elif ok_i2 and is_sig is True:
                results.append(("角色补签", True, "今日已角色签到，跳过补签"))
            elif ok_i2 and not gold_ok:
                results.append(("角色补签", True, f"库洛币不足(需{expend_n}/有{gold})，跳过"))
            elif ok_i2:
                results.append(("角色补签", True, f"跳过：无漏签 omission={omission}"))
    else:
        log(f"[{acc.name}] 角色签到链未启用(enable_role_sign=false)，跳过 initSignInV2 / signIn/v2")

    return _summary()
