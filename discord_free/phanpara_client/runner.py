"""廻珠回収ランナー（実証済み収集手順の製品化）。

2026-12-13 の実測（使い捨て垢で残高71,040まで回収）で確定した手順を、
メニュー単位のフェーズとして実行する。

安全装置:
- 制限系（HTTP 403/429、制限コード、CAPTCHA/NeedReCaptcha 系、未知の
  警告205、UserParam.Restricted）は即 StopAll（管理者通知対象）。
- 205/Code25 は AP不足として回復フロー（無料→アイテム→廻珠の順。
  廻珠消費は上限ガード付きで、消費量を結果に残す）。
- 同一項目の再試行は初回＋1回まで。
- 進捗はサーバー状態が正。再実行しても済んだ分は飛ばす（冪等）。
- 停止指示・時間上限は項目の合間に確認する。
"""

from __future__ import annotations

import copy
import time
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
SLEEP = 0.3

# 制限系コード（AccountBan / IntegrityViolated / UserRestricted 系）。
RESTRICTION_CODES = (1000002003, 1020210003)

# メニュー -> フェーズ列（順序は実測の最速回収順に準拠）
MENU_PHASES = {
    "full": ("story", "gaiden", "tower", "tower_extra", "secret",
             "special", "bosses"),
    "tower": ("tower", "tower_extra", "secret"),
    "story": ("story", "gaiden"),
    "bosses": ("bosses",),
    "initial": ("story", "gaiden", "tower", "tower_extra", "secret",
                "special", "bosses"),
}

PHASE_LABELS = {
    "story": "ストーリー", "gaiden": "外伝", "tower": "夢幻廻楼",
    "tower_extra": "夢幻廻楼・異相", "secret": "夢幻廻楼・秘境",
    "special": "スペシャルクエスト", "bosses": "強敵邂逅",
    "tutorial": "チュートリアル初期化", "claim": "報酬回収",
}


class StopAll(Exception):
    """制限・警告系。即停止して管理者通知する。"""


class PhaseStop(Exception):
    """項目単位の失敗。フェーズを止める（再開可能）。"""


class VersionStop(PhaseStop):
    """HTTP 426（アプリのバージョン拒否）。再試行しても直らない。

    制限系（StopAll）と違い注文を確定失敗にはしない。environment_data と
    鍵を新バージョンへ更新すれば、経過保存からそのまま再開できる
    （2026-12-16 の v4.1.0 更新で実証）。橋渡し側は code="version_outdated"
    として生産を一時停止し、管理者に更新を促す。"""


class Runner:
    def __init__(self, client, masters, *, ap_spend_cap: int = 1000,
                 spent_so_far: int = 0, on_event=None, should_stop=None,
                 log=None):
        self.client = client
        self.masters = masters
        self.pid = client.player_id
        self.suites = None
        self.refreshed = False
        self.ap_spend_cap = ap_spend_cap
        self.currency_spent = spent_so_far
        self.on_event = on_event or (lambda phase, info: None)
        self.should_stop = should_stop or (lambda: False)
        self.log = log or (lambda *a: None)
        self._qc = 0

    # ---------- 基本通信 ----------
    def _check_stop(self):
        if self.should_stop():
            raise PhaseStop("停止指示または時間上限")

    def call(self, method, path, op, body=None, allow_fail=False, retries=1,
             no_refresh=False):
        """(status, payload) を返す。再試行は最大1回（合計2回まで）。

        205/Code25（AP不足）は呼び出し側へ返して回復させる。
        それ以外の警告・制限・CAPTCHA系は StopAll。"""
        retries = max(0, min(int(retries), 1))
        last = None
        failures = 0
        for _attempt in range(retries + 2):
            self._check_stop()
            url = self.client.env.api_base_url + path
            req = self.client._request(method, url, op, body)
            resp = self.client._send(req)
            payload = self.client.last_payload
            err = None
            if isinstance(payload, dict) and ("Code" in payload or "code" in payload):
                err = {"Code": payload.get("Code", payload.get("code")),
                       "Message": payload.get("Message", payload.get("message"))}
            code = err["Code"] if err else None
            message = str(err["Message"] or "") if err else ""
            low = message.lower()
            if resp.status == 205 and code == 25:
                self.log(f"AP不足 {method} {op}")
                time.sleep(SLEEP)
                return resp.status, payload
            if resp.status == 205:
                raise StopAll(f"未知の警告 {method} {op} HTTP 205 err={err}")
            if resp.status == 426:
                raise VersionStop(
                    f"バージョン拒否 {method} {op} HTTP 426 err={err}"
                    "（アプリ更新に追従が必要です）")
            if code in RESTRICTION_CODES or resp.status in (403, 429):
                raise StopAll(f"制限系応答 {method} {op} HTTP {resp.status} err={err}")
            if code == 11 or "captcha" in low or "recaptcha" in low:
                raise StopAll(f"CAPTCHA系応答 {method} {op} HTTP {resp.status} err={err}")
            if resp.status == 200:
                time.sleep(SLEEP)
                return resp.status, payload
            if resp.status == 401 and not self.refreshed and not no_refresh:
                r = self.client.refresh()
                self.refreshed = True
                if r.status == 200:
                    continue
                raise StopAll("セッション更新（refresh）に失敗")
            last = (resp.status, err)
            failures += 1
            self.log(f"失敗 {method} {op} HTTP {resp.status} err={err} 試行={failures}")
            if failures <= retries:
                time.sleep(1)
                continue
            break
        if allow_fail:
            return last[0], None
        raise PhaseStop(f"{method} {op} 失敗 HTTP {last[0]} err={last[1]}")

    def fetch_suites(self, one_shot=False):
        st, s = self.call("GET", f"/users/{self.pid}/suites", "UserSuitesIndex",
                          retries=0 if one_shot else 1, no_refresh=one_shot)
        if st != 200 or not isinstance(s, dict):
            raise PhaseStop(f"状態取得に失敗 HTTP {st}")
        self.suites = s
        if (s.get("UserParam") or {}).get("Restricted"):
            raise StopAll("UserParam.Restricted=true（制限中）")
        return s

    def balance(self, suites=None):
        s = suites or self.suites or {}
        return sum(i.get("Amount", 0) or 0 for i in s.get("UserItems", [])
                   if i.get("ItemType") == 1512)

    def ap(self, suites=None):
        s = suites or self.suites or {}
        return (s.get("UserParam") or {}).get("Ap")

    def summary(self) -> dict:
        """サーバー実数での完了検証用サマリ。"""
        s = self.fetch_suites()
        param = s.get("UserParam") or {}
        return {
            "balance": self.balance(s),
            "level": param.get("Level"),
            "ap": param.get("Ap"),
            "restricted": bool(param.get("Restricted")),
            "cleared_seq": (s.get("UserMainQuest") or {}).get(
                "ClearedProgressSequence"),
            "tower_max_floor": (s.get("UserTowerState") or {}).get("MaxFloor"),
            "currency_spent": self.currency_spent,
        }

    def _event(self, phase, **info):
        info.setdefault("balance", self.balance(self.suites) if self.suites else None)
        info.setdefault("currency_spent", self.currency_spent)
        try:
            self.on_event(phase, info)
        except Exception:  # noqa: BLE001  進捗通知の失敗で作業を止めない
            pass

    # ---------- AP回復 ----------
    @staticmethod
    def _date_changed(epoch):
        if not epoch:
            return True
        return datetime.fromtimestamp(epoch, JST).date() != datetime.now(JST).date()

    def _daily_count(self, suites, daily_type):
        for r in suites.get("UserDailyCounts") or []:
            if r.get("DailyCountType") == daily_type:
                return copy.deepcopy(r)
        return {"UserDailyCountId": None, "DailyCountType": daily_type,
                "Count": 0, "LastCountedAt": 0}

    def _daily_after(self, current, increment):
        after = copy.deepcopy(current)
        if self._date_changed(after.get("LastCountedAt") or 0):
            after["Count"] = increment
        else:
            after["Count"] = (after.get("Count") or 0) + increment
        after["LastCountedAt"] = int(time.time())
        return after

    def _consume_rows(self, suites, method, require_count):
        """消費前後のアイテム行を作る。廻珠は無料(1512)→有償(1511)の順。"""
        items = suites.get("UserItems") or []
        after, current = [], []
        remaining = require_count
        cost = 0
        if method == 1:
            ordered = [i for i in items if i.get("ItemType") == 1512 and (i.get("Amount") or 0) > 0]
            ordered += [i for i in items if i.get("ItemType") == 1511 and (i.get("Amount") or 0) > 0]
        elif method == 2:
            ordered = [i for i in items if i.get("ItemType") == 1526 and (i.get("Amount") or 0) > 0]
        else:
            return [], [], 0
        for row in ordered:
            if remaining <= 0:
                break
            amount = row.get("Amount") or 0
            used = min(amount, remaining)
            cur = copy.deepcopy(row)
            nxt = copy.deepcopy(row)
            nxt["Amount"] = amount - used
            current.append(cur)
            after.append(nxt)
            remaining -= used
            if method == 1:
                cost += used
        if remaining > 0:
            raise PhaseStop(f"回復の消費分が不足 method={method} remaining={remaining}")
        return after, current, cost

    def _free_recovery_available(self, suites):
        now = int(time.time())
        used_row = self._daily_count(suites, 2)
        used = 0 if self._date_changed(used_row.get("LastCountedAt") or 0) \
            else (used_row.get("Count") or 0)
        for c in self.masters.table("CampaignMasters"):
            if c.get("CampaignTargetType") == 10 and c.get("CampaignBonusType") == 6 \
                    and (c.get("PublishedAt") or 0) <= now <= (c.get("ClosedAt") or 0):
                return max(0, (c.get("BonusValue") or 0) - used)
        return 0

    def recover_ap(self, needed_ap=1, reason=""):
        """APを1回回復する。無料キャンペーン→回復アイテム→廻珠の順。

        廻珠消費は注文全体の上限（ap_spend_cap）を超える場合は実行せず
        PhaseStop（管理者判断に回す）。消費量は currency_spent に積む。"""
        s = self.suites or self.fetch_suites()
        param = s.get("UserParam") or {}
        before_bal = self.balance(s)
        free_count = self._free_recovery_available(s)
        item_amount = sum(i.get("Amount") or 0 for i in s.get("UserItems", [])
                          if i.get("ItemType") == 1526)
        if free_count > 0:
            method, require_count = 3, 1
        elif item_amount > 0:
            method, require_count = 2, 1
        else:
            method = 1
            daily = self._daily_count(s, 1)
            used = 0 if self._date_changed(daily.get("LastCountedAt") or 0) \
                else (daily.get("Count") or 0)
            rows = self.masters.table("ApRequiredCurrencyMasters")
            row = next((r for r in rows if r.get("Times") == used + 1), rows[-1])
            require_count = row.get("Amount") or 0
            if self.currency_spent + require_count > self.ap_spend_cap:
                raise PhaseStop(
                    f"AP回復の廻珠消費が上限（{self.ap_spend_cap}）を超えるため停止"
                    f"（消費済み{self.currency_spent}＋今回{require_count}）")
        after_items, current_items, _cost = self._consume_rows(
            s, method, require_count)
        daily_type = 2 if method == 3 else 1
        current_daily = self._daily_count(s, daily_type)
        body = {
            "PlayerId": self.pid,
            "RecoveryMethodType": method,
            "CurrentUserParam": copy.deepcopy(param),
            "UserItems": after_items,
            "CurrentUserItems": current_items,
            "UserDailyBonusPassCount": None,
            "CurrentUserDailyBonusPassCount": None,
            "UserDailyCount": self._daily_after(current_daily, 1),
            "CurrentUserDailyCount": current_daily,
        }
        st, payload = self.call(
            "PUT", f"/users/{self.pid}/params/{param['UserParamId']}/recovery",
            "UserRecovery", body, allow_fail=True, retries=0)
        if st != 200 or not isinstance(payload, dict):
            raise PhaseStop(f"AP回復に失敗 method={method} HTTP {st}")
        s2 = self.fetch_suites()
        actual_cost = max(0, before_bal - self.balance(s2)) if method == 1 else 0
        self.currency_spent += actual_cost
        self.log(f"AP回復 method={method} 廻珠消費={actual_cost} 累計={self.currency_spent}")
        return actual_cost

    # ---------- 報酬回収 ----------
    def claim_presents(self):
        total = 0
        for page in range(1, 21):
            st, payload = self.call(
                "GET",
                f"/users/{self.pid}/presents?page={page}&term-type=1&sort=desc",
                "UserPresentsIndex", allow_fail=True)
            if st != 200 or not isinstance(payload, dict):
                break
            presents = payload.get("UserPresents") or []
            if not presents:
                break
            ids = [p["UserPresentId"] for p in presents]
            s = self.suites or self.fetch_suites()
            body = {"PlayerId": self.pid, "UserPresentIds": ids,
                    "CurrentUserParam": s["UserParam"]}
            max_page = payload.get("MaxPage") or page
            st, payload = self.call("DELETE", f"/users/{self.pid}/presents",
                                    "UserPresentsReceive", body, allow_fail=True)
            if st != 200:
                break
            if isinstance(payload, dict):
                if payload.get("UserParam"):
                    s["UserParam"] = payload["UserParam"]
                if payload.get("UserItems") is not None:
                    cur = {(i.get("ItemType"), i.get("ItemId")): i
                           for i in s.get("UserItems", [])}
                    for i in payload.get("UserItems") or []:
                        cur[(i.get("ItemType"), i.get("ItemId"))] = i
                    s["UserItems"] = list(cur.values())
            total += len(ids)
            if page >= max_page:
                break
        return total

    def _claim_mission_like(self, table, id_key, step_id_key, ach_key,
                            path, op, ids_field, cur_field, after_field):
        s = self.fetch_suites()
        steps_by = {}
        for stp in self.masters.table(table):
            steps_by.setdefault(stp[id_key], []).append(stp)
        for v in steps_by.values():
            v.sort(key=lambda x: (x["StartSequence"], x[step_id_key]))
        done = 0
        for ach in list(s.get(ach_key, [])):
            steps = steps_by.get(ach[id_key], [])
            achieved = min(ach.get("Progress", 0) or 0, len(steps))
            recv = ach.get("RewardReceived", 0) or 0
            if achieved <= recv:
                continue
            ids = [x[step_id_key] for x in steps[recv:achieved]]
            after = dict(ach)
            after["RewardReceived"] = achieved
            body = {"PlayerId": self.pid, ids_field: ids,
                    cur_field: [ach], after_field: [after],
                    "CurrentUserParam": s["UserParam"]}
            st, payload = self.call("POST", path, op, body,
                                    allow_fail=True, retries=0)
            if st != 200:
                continue
            done += len(ids)
            if isinstance(payload, dict) and payload.get("UserParam"):
                s["UserParam"] = payload["UserParam"]
        return done

    def claim_all(self, label):
        self.fetch_suites()
        n1 = self.claim_presents()
        n2 = self._claim_mission_like(
            "MissionStepMasters", "MissionId", "MissionStepId",
            "UserMissionAchievements", f"/users/{self.pid}/missions/rewards",
            "UserMissionRewardsReceive", "MissionStepIds",
            "CurrentUserMissionAchievements", "UserMissionAchievements")
        n2 += self._claim_mission_like(
            "EventMissionStepMasters", "EventMissionId", "EventMissionStepId",
            "UserEventMissionAchievements",
            f"/users/{self.pid}/event-missions/rewards",
            "UserEventMissionRewardsReceive", "EventMissionStepIds",
            "CurrentUserEventMissionAchievements",
            "UserEventMissionAchievements")
        n3 = self.claim_presents()
        self.fetch_suites()
        self.log(f"報酬回収[{label}] プレゼント={n1}+{n3} ミッション={n2} "
                 f"残高={self.balance(self.suites)}")
        self._event("claim", label=label)
        return self.balance(self.suites)

    # ---------- バトル記録・デッキ ----------
    @staticmethod
    def make_record(battle, turns=3, total_damage=None):
        enemies = [e for w in battle.get("BattleWaves", [])
                   for e in w.get("BattleEnemies", [])]
        total_hp = sum(e["MaxHitPoint"] for e in enemies)
        dmg_total = total_damage if total_damage is not None else total_hp
        mains = [c for c in battle.get("BattleCharacters", [])
                 if c.get("BattlePositionType") == 1] \
            or battle.get("BattleCharacters", [])
        per = dmg_total // max(len(mains), 1)
        char_scores = []
        for i, c in enumerate(mains):
            dmg = per if i < len(mains) - 1 else dmg_total - per * (len(mains) - 1)
            char_scores.append({
                "CardId": c["CardId"], "DealDamage": dmg,
                "ExcessiveDealDamage": 0, "ReceivedDamage": 100,
                "ExcessiveReceivedDamage": 0, "Heal": 0,
                "ExcessiveHeal": 0, "MaxDealDamage": max(dmg // 3, 1),
                "MaxExcessiveDealDamage": 0})
        scores = [
            {"Key": 1, "Value": max((cs["MaxDealDamage"] for cs in char_scores), default=0)},
            {"Key": 2, "Value": dmg_total},
            {"Key": 3, "Value": 100},
            {"Key": 4, "Value": 100 * len(mains)},
            {"Key": 5, "Value": 200},
            {"Key": 6, "Value": 0},
            {"Key": 7, "Value": turns},
            {"Key": 8, "Value": len(enemies)},
            {"Key": 9, "Value": 0},
            {"Key": 10, "Value": 0},
        ]
        return {"BattleToken": battle["BattleToken"],
                "BattleRecordScores": scores,
                "BattleCharacterScores": char_scores}

    def deck_cards(self, s):
        deck_ids = [dc["UserCardId"] for d in s.get("UserDecks", [])
                    for dc in d.get("UserDeckCards", [])]
        cards = [c for c in s.get("UserCards", []) if c["UserCardId"] in deck_ids]
        return cards or s.get("UserCards", [])[:5]

    def ensure_deck(self, deck_type):
        """対象デッキが無ければ作成し、メインデッキの編成を写す。

        デッキ種別: Tower=9 / TowerExtra=20 / 属性=12 / Special=3 など。
        対象デッキが無いとバトル開始が500になる（実測）。"""
        s = self.suites or self.fetch_suites()
        decks = s.get("UserDecks") or []
        for d in decks:
            if d.get("DeckType") == deck_type and any(
                    c.get("UserCardId") for c in d.get("UserDeckCards") or []):
                return d
        main = next((d for d in decks if d.get("DeckType") == 1),
                    decks[0] if decks else None)
        if not main:
            raise PhaseStop(f"デッキ種別{deck_type}を用意できません（メインデッキなし）")
        cur = next((d for d in decks if d.get("DeckType") == deck_type), None)
        if not cur:
            st, payload = self.call("POST", f"/users/{self.pid}/decks",
                                    "UserDeckCreate",
                                    {"PlayerId": self.pid, "DeckType": deck_type},
                                    allow_fail=True, retries=0)
            if st != 200 or not isinstance(payload, dict):
                raise PhaseStop(f"デッキ作成に失敗 種別{deck_type} HTTP {st}")
            cur = payload.get("UserDeck")
            if not cur:
                s = self.fetch_suites()
                cur = next((d for d in s.get("UserDecks") or []
                            if d.get("DeckType") == deck_type), None)
            if not cur:
                raise PhaseStop(f"デッキ作成後に見つかりません 種別{deck_type}")
        after = copy.deepcopy(cur)
        main_cards = sorted(main.get("UserDeckCards") or [],
                            key=lambda c: c.get("LaneNumber") or 0)
        after_cards = sorted(after.get("UserDeckCards") or [],
                             key=lambda c: c.get("LaneNumber") or 0)
        for i, mc in enumerate(main_cards):
            if i < len(after_cards):
                after_cards[i]["UserCardId"] = mc.get("UserCardId")
        after["UserDeckCards"] = after_cards
        st, _payload = self.call(
            "PUT", f"/users/{self.pid}/decks/{cur['UserDeckId']}",
            "UserDeckUpdate",
            {"PlayerId": self.pid, "CurrentUserDeck": cur, "UserDeck": after},
            allow_fail=True, retries=0)
        if st != 200:
            raise PhaseStop(f"デッキ編成に失敗 種別{deck_type} HTTP {st}")
        self.fetch_suites()
        return cur

    # ---------- ストーリー ----------
    def _quest_type(self, quest):
        loc = {row["MainQuestLocationId"]: row["MainQuestChapterId"]
               for row in self.masters.table("MainQuestLocationMasters")}
        chap = {row["MainQuestChapterId"]: row["MainQuestChapterType"]
                for row in self.masters.table("MainQuestChapterMasters")}
        return chap.get(loc.get(quest["MainQuestLocationId"]))

    def phase_story(self):
        quests = sorted(self.masters.table("MainQuestMasters"),
                        key=lambda x: x["ProgressSequence"])
        contents = {}
        for c in self.masters.table("MainQuestContentMasters"):
            contents.setdefault(c["MainQuestId"], []).append(c)
        for v in contents.values():
            v.sort(key=lambda x: x["Sequence"])
        bc = {b["MainQuestBattleContentId"]: b
              for b in self.masters.table("MainQuestBattleContentMasters")}
        max_seq = quests[-1]["ProgressSequence"] if quests else 0
        s = self.fetch_suites()
        start_seq = (s["UserMainQuest"].get("ClearedProgressSequence") or 0) + 1
        self.log(f"ストーリー開始 seq={start_seq}/{max_seq} 残高={self.balance(s)}")
        done = 0
        for q in quests:
            seq = q["ProgressSequence"]
            if seq < start_seq:
                continue
            try:
                self._story_quest(q, contents, bc)
                done += 1
            except PhaseStop:
                s2 = self.fetch_suites()
                if (s2["UserMainQuest"].get("ClearedProgressSequence") or 0) >= seq:
                    done += 1
                    continue
                if self._story_recover_complete(q):
                    done += 1
                    continue
                raise
            if done % 10 == 0:
                self._event("story", seq=seq, max_seq=max_seq)
            if done % 50 == 0:
                self.claim_all(f"story-seq{seq}")
        self.fetch_suites()
        cleared = self.suites["UserMainQuest"].get("ClearedProgressSequence") or 0
        self._event("story", seq=cleared, max_seq=max_seq, finished=True)
        return {"done": done, "cleared_seq": cleared, "max_seq": max_seq}

    def _story_recover_complete(self, q):
        seq, qid = q["ProgressSequence"], q["MainQuestId"]
        s2 = self.suites or self.fetch_suites()
        ach2 = [a for a in s2["UserMainQuestAchievements"]
                if a["MainQuestId"] == qid]
        if not ach2 or s2["UserMainQuest"].get("PlayingMainQuestId") != qid:
            return False
        qtype = self._quest_type(q)
        prog2 = [p for p in s2["UserMainQuestProgresses"]
                 if p["MainQuestChapterType"] == qtype]
        if not prog2:
            return False
        umid = s2["UserMainQuest"]["UserMainQuestId"]
        self.call("PUT", f"/users/{self.pid}/main-quests/{umid}",
                  "UserMainQuestComplete",
                  {"PlayerId": self.pid, "UserMainQuest": s2["UserMainQuest"],
                   "UserMainQuestAchievement": ach2[0],
                   "UserMainQuestProgress": prog2[0]},
                  allow_fail=True, retries=0)
        s3 = self.fetch_suites()
        return (s3["UserMainQuest"].get("ClearedProgressSequence") or 0) >= seq

    def _story_quest(self, q, contents, bc):
        seq, qid = q["ProgressSequence"], q["MainQuestId"]
        qcontents = contents.get(qid, [])
        cost = sum((bc[c["MainQuestBattleContentId"]].get("ChallengedCost") or 0)
                   for c in qcontents
                   if c["MainQuestContentType"] == 1
                   and c.get("MainQuestBattleContentId") in bc)
        self._qc += 1
        s = self.fetch_suites() if (self.suites is None or self._qc % 10 == 1) \
            else self.suites
        if (s["UserMainQuest"].get("ClearedProgressSequence") or 0) >= seq:
            return
        umq = s["UserMainQuest"]
        umid = umq["UserMainQuestId"]
        if umq.get("PlayingMainQuestId") != qid:
            st, payload = self.call(
                "POST", f"/users/{self.pid}/main-quests/{umid}",
                "UserMainQuestPlay",
                {"PlayerId": self.pid, "MainQuestId": qid, "UserMainQuest": umq},
                allow_fail=True, retries=0)
            if st == 200 and isinstance(payload, dict) and payload.get("UserMainQuest"):
                s["UserMainQuest"] = payload["UserMainQuest"]
                if payload.get("UserMainQuestAchievement"):
                    ach0 = payload["UserMainQuestAchievement"]
                    s["UserMainQuestAchievements"] = [
                        a for a in s["UserMainQuestAchievements"]
                        if a["MainQuestId"] != qid] + [ach0]
            else:
                s = self.fetch_suites()
            umq = s["UserMainQuest"]
            if umq.get("PlayingMainQuestId") != qid:
                if (umq.get("ClearedProgressSequence") or 0) >= seq:
                    return
                raise PhaseStop(f"クエスト開始 seq={seq} HTTP {st}")
        ach = [a for a in s["UserMainQuestAchievements"] if a["MainQuestId"] == qid]
        if not ach:
            raise PhaseStop(f"クエスト seq={seq} の状態がありません")
        cur = {"UserMainQuest": umq, "UserMainQuestAchievement": ach[0]}
        cur_seq = ach[0].get("PlayingContentSequence") or 0
        # 高速路: コンテンツ実行なしでクエスト完了が通ることがある（実測）
        qtype = self._quest_type(q)
        prog0 = [p for p in s["UserMainQuestProgresses"]
                 if p["MainQuestChapterType"] == qtype]
        if prog0:
            st, payload = self.call(
                "PUT", f"/users/{self.pid}/main-quests/{umid}",
                "UserMainQuestComplete",
                {"PlayerId": self.pid, **cur, "UserMainQuestProgress": prog0[0]},
                allow_fail=True, retries=0)
            if st == 200:
                if isinstance(payload, dict) and payload.get("UserMainQuest"):
                    s["UserMainQuest"] = payload["UserMainQuest"]
                    s["UserMainQuest"]["ClearedProgressSequence"] = seq
                if isinstance(payload, dict) and payload.get("UserMainQuestProgress"):
                    np = payload["UserMainQuestProgress"]
                    s["UserMainQuestProgresses"] = [
                        np if p["MainQuestChapterType"] == np["MainQuestChapterType"]
                        else p for p in s["UserMainQuestProgresses"]]
                return
        for c in qcontents:
            if c["Sequence"] < cur_seq:
                continue
            ct = c["MainQuestContentType"]
            if ct in (2, 3, 4):
                for method, op in (("POST", "UserMainQuestStoryPlay"),
                                   ("PUT", "UserMainQuestStoryComplete")):
                    st, payload = self.call(
                        method, f"/users/{self.pid}/main-quests/{umid}/story", op,
                        {"PlayerId": self.pid, **cur}, allow_fail=True, retries=0)
                    if st == 200 and isinstance(payload, dict):
                        cur.update({k: payload[k] for k in cur if k in payload})
                    else:
                        s = self.fetch_suites()
                        ach = [a for a in s["UserMainQuestAchievements"]
                               if a["MainQuestId"] == qid]
                        if ach:
                            cur = {"UserMainQuest": s["UserMainQuest"],
                                   "UserMainQuestAchievement": ach[0]}
            elif ct in (1, 5):
                kind = "battle" if ct == 1 else "scenario-battle"
                play_op = "UserMainQuestBattlePlay" if ct == 1 \
                    else "UserMainQuestScenarioBattlePlay"
                comp_op = "UserMainQuestBattleComplete" if ct == 1 \
                    else "UserMainQuestScenarioBattleComplete"
                body = {"PlayerId": self.pid, "UserBattle": s["UserBattle"],
                        **cur, "SkippedBeforeBattleSequence": True}
                if ct == 1:
                    body["SupportedPlayerId"] = None
                st, payload = self.call(
                    "POST", f"/users/{self.pid}/main-quests/{umid}/{kind}",
                    play_op, body, allow_fail=True, retries=0)
                if st == 205:   # AP不足 → 回復して1回だけ再試行
                    self.recover_ap(cost or 5, reason=f"story-seq{seq}")
                    s = self.suites
                    ach = [a for a in s["UserMainQuestAchievements"]
                           if a["MainQuestId"] == qid]
                    if ach:
                        cur = {"UserMainQuest": s["UserMainQuest"],
                               "UserMainQuestAchievement": ach[0]}
                    body = {"PlayerId": self.pid, "UserBattle": s["UserBattle"],
                            **cur, "SkippedBeforeBattleSequence": True}
                    if ct == 1:
                        body["SupportedPlayerId"] = None
                    st, payload = self.call(
                        "POST", f"/users/{self.pid}/main-quests/{umid}/{kind}",
                        play_op, body, allow_fail=True, retries=0)
                if st != 200 or not isinstance(payload, dict):
                    raise PhaseStop(f"バトル開始 seq={seq} HTTP {st}")
                battle, ub = payload["Battle"], payload["UserBattle"]
                cur.update({k: payload[k] for k in cur if k in payload})
                record = self.make_record(battle)
                comp_body = {"PlayerId": self.pid, "UserBattle": ub, **cur,
                             "BattleRecord": record}
                if ct == 1:
                    comp_body.update({
                        "UserCards": self.deck_cards(s),
                        "UserParam": s["UserParam"],
                        "UserSupportCardCount": s["UserSupportCardCount"]})
                st, payload = self.call(
                    "PUT",
                    f"/users/{self.pid}/main-quests/{umid}/{kind}/{battle['BattleId']}/complete",
                    comp_op, comp_body, allow_fail=True, retries=0)
                if st == 200 and isinstance(payload, dict):
                    cur.update({k: payload[k] for k in cur if k in payload})
                    if payload.get("UserParam"):
                        s["UserParam"] = payload["UserParam"]
                    if payload.get("UserBattle"):
                        s["UserBattle"] = payload["UserBattle"]
                else:
                    s = self.fetch_suites()
                    ach = [a for a in s["UserMainQuestAchievements"]
                           if a["MainQuestId"] == qid]
                    if ach:
                        cur = {"UserMainQuest": s["UserMainQuest"],
                               "UserMainQuestAchievement": ach[0]}
        for attempt in range(2):
            if attempt == 1:
                s = self.fetch_suites()
            if (s["UserMainQuest"].get("ClearedProgressSequence") or 0) >= seq:
                return
            ach = [a for a in s["UserMainQuestAchievements"]
                   if a["MainQuestId"] == qid]
            prog = [p for p in s["UserMainQuestProgresses"]
                    if p["MainQuestChapterType"] == qtype]
            if not prog:
                raise PhaseStop(f"クエスト完了 seq={seq} の状態がありません")
            ach_use = ach[0] if ach else cur["UserMainQuestAchievement"]
            st, payload = self.call(
                "PUT", f"/users/{self.pid}/main-quests/{umid}",
                "UserMainQuestComplete",
                {"PlayerId": self.pid, "UserMainQuest": s["UserMainQuest"],
                 "UserMainQuestAchievement": ach_use,
                 "UserMainQuestProgress": prog[0]},
                allow_fail=True, retries=0)
            if st == 200:
                if isinstance(payload, dict) and payload.get("UserMainQuest"):
                    s["UserMainQuest"] = payload["UserMainQuest"]
                return
        s = self.fetch_suites()
        if (s["UserMainQuest"].get("ClearedProgressSequence") or 0) >= seq:
            return
        raise PhaseStop(f"クエスト完了 seq={seq} が反映されません")

    # ---------- 汎用バトルクエスト（外伝／スペシャル） ----------
    def battle_quest(self, kind, quest_id, state_key, ach_key, play_path,
                     complete_path, play_op, complete_op, extra_play=None):
        """complete は開始前状態のエコーが正規形（実測）。"""
        s = self.suites or self.fetch_suites()
        state = s[state_key]
        body = {"PlayerId": self.pid, "UserBattle": s["UserBattle"],
                state_key: state}
        if extra_play:
            body.update(extra_play)
        st, payload = self.call("POST", play_path, play_op, body,
                                allow_fail=True, retries=0)
        if st == 205:
            self.recover_ap(5, reason=f"{kind}-{quest_id}")
            s = self.suites
            state = s[state_key]
            body = {"PlayerId": self.pid, "UserBattle": s["UserBattle"],
                    state_key: state}
            if extra_play:
                body.update(extra_play)
            st, payload = self.call("POST", play_path, play_op, body,
                                    allow_fail=True, retries=0)
        if st != 200 or not isinstance(payload, dict):
            raise PhaseStop(f"{kind} {quest_id} 開始 HTTP {st}")
        battle, ub = payload["Battle"], payload["UserBattle"]
        if payload.get(state_key):
            state = payload[state_key]
            s[state_key] = state
        ach = payload.get(ach_key)
        record = self.make_record(battle)
        body = {"PlayerId": self.pid, "UserBattle": ub,
                "UserCards": self.deck_cards(s), "UserParam": s["UserParam"],
                state_key: state, ach_key: ach,
                "ClearedAchievement": 7, "BattleRecord": record}
        if kind == "gaiden":
            body["UserSupportCardCount"] = s["UserSupportCardCount"]
        st, payload = self.call("PUT", complete_path, complete_op, body)
        if isinstance(payload, dict):
            if payload.get("UserParam"):
                s["UserParam"] = payload["UserParam"]
            if payload.get("UserBattle"):
                s["UserBattle"] = payload["UserBattle"]
            if payload.get(state_key):
                s[state_key] = payload[state_key]
        return payload

    def phase_gaiden(self):
        quests = sorted(self.masters.table("MainExtraQuestMasters"),
                        key=lambda x: x["MainExtraQuestId"])
        s = self.fetch_suites()
        if not s.get("UserMainExtraQuest"):
            # 新規垢では外伝の状態が未作成（None）。アプリと同じ作成APIで用意する。
            st, payload = self.call(
                "POST", f"/users/{self.pid}/main-extra-quests",
                "UserMainExtraQuestCreate", {"PlayerId": self.pid},
                allow_fail=True, retries=0)
            if st == 200 and isinstance(payload, dict) and payload.get("UserMainExtraQuest"):
                s["UserMainExtraQuest"] = payload["UserMainExtraQuest"]
            else:
                s = self.fetch_suites()
            if not s.get("UserMainExtraQuest"):
                self._event("gaiden", done=0, finished=True, skipped=True)
                return {"done": 0, "skipped": True}
        cleared = {a["MainExtraQuestId"]
                   for a in s.get("UserMainExtraQuestAchievements") or []
                   if a.get("Cleared")}
        done = 0
        for q in quests:
            qid = q["MainExtraQuestId"]
            if qid in cleared:
                continue
            umid = self.suites["UserMainExtraQuest"]["UserMainExtraQuestId"]
            self.battle_quest(
                "gaiden", qid, "UserMainExtraQuest",
                "UserMainExtraQuestAchievement",
                f"/users/{self.pid}/main-extra-quests/{umid}",
                f"/users/{self.pid}/main-extra-quests/{umid}/complete",
                "UserMainExtraQuestPlay", "UserMainExtraQuestComplete",
                extra_play={"MainExtraQuestId": qid, "SupportedPlayerId": None})
            done += 1
            if done % 10 == 0:
                self.fetch_suites()
                self._event("gaiden", done=done)
        self.fetch_suites()
        self._event("gaiden", done=done, finished=True)
        return {"done": done}

    def phase_special(self):
        s = self.fetch_suites()
        cleared = {a["SpecialQuestId"]
                   for a in s.get("UserSpecialQuestAchievements") or []
                   if (a.get("ClearedCount") or 0) > 0}
        if not s.get("UserSpecialQuest"):
            # 作成APIは実在しない（endpoints/dump.cs に UserSpecialQuestCreate
            # 相当なし。あるのは {userSpecialQuestId} 付きの play/complete のみ）。
            # 未作成なら推測で叩かず、外伝と同じく飛ばして後続を続ける
            # （None参照で例外→pending繰り返しになる形を避ける）。
            self.log("スペシャルクエストの状態が未作成のため飛ばします"
                     "（作成APIなし）")
            self._event("special", done=0, finished=True, skipped=True)
            return {"done": 0, "skipped": True, "cleared": len(cleared)}
        self.ensure_deck(3)
        s = self.suites
        quests = sorted(self.masters.table("SpecialQuestMasters"),
                        key=lambda x: x["SpecialQuestId"])
        done = 0
        for _ in range(3):   # 解放チェーンがあるため複数パス
            progress = False
            for q in quests:
                qid = q["SpecialQuestId"]
                if qid in cleared:
                    continue
                state = self.suites.get("UserSpecialQuest")
                if not state:
                    self.log("スペシャルクエストの状態が消えたため飛ばします")
                    self._event("special", done=done, finished=True,
                                skipped=True)
                    return {"done": done, "skipped": True,
                            "cleared": len(cleared)}
                umid = state["UserSpecialQuestId"]
                try:
                    self.battle_quest(
                        "special", qid, "UserSpecialQuest",
                        "UserSpecialQuestAchievement",
                        f"/users/{self.pid}/special-quests/{umid}",
                        f"/users/{self.pid}/special-quests/{umid}/complete",
                        "UserSpecialQuestPlay", "UserSpecialQuestComplete",
                        extra_play={"SpecialQuestId": qid})
                    cleared.add(qid)
                    done += 1
                    progress = True
                    self.fetch_suites()
                except PhaseStop as e:
                    self.log(f"スペシャル {qid} 失敗: {e}")
                    self.fetch_suites()
            if not progress:
                break
        self._event("special", done=done, finished=True)
        return {"done": done, "cleared": len(cleared)}

    # ---------- 夢幻廻楼 ----------
    def tower_battle(self, stage_id, master_type):
        s = self.suites
        state = s["UserTowerState"]
        _st, payload = self.call(
            "POST",
            f"/users/{self.pid}/tower-states/{state['UserTowerStateId']}/battle",
            "UserTowerBattlePlay",
            {"PlayerId": self.pid, "TowerStageId": stage_id,
             "UserBattle": s["UserBattle"], "TowerStageMasterType": master_type,
             "UserTowerState": state})
        battle, ub = payload["Battle"], payload["UserBattle"]
        if payload.get("UserTowerState"):
            state = payload["UserTowerState"]
        record = self.make_record(battle)
        _st, payload = self.call(
            "PUT",
            f"/users/{self.pid}/tower-states/{state['UserTowerStateId']}/battle/{battle['BattleId']}/complete",
            "UserTowerBattleComplete",
            {"PlayerId": self.pid, "UserBattle": ub,
             "UserCards": self.deck_cards(s), "UserTowerState": state,
             "BattleRecord": record, "TowerStageUnlockedIds": []})
        if isinstance(payload, dict):
            if payload.get("UserTowerState"):
                s["UserTowerState"] = payload["UserTowerState"]
            if payload.get("UserBattle"):
                s["UserBattle"] = payload["UserBattle"]
        return payload

    def _require_tower_unlocked(self):
        s = self.suites or self.fetch_suites()
        if s.get("UserTowerState"):
            return
        # 新規垢では夢幻廻楼の状態が未作成（None）。外伝と同じく、アプリの
        # 作成API（POST /users/{playerId}/tower-states・UserTowerCreate・
        # Request は PlayerId のみ）で用意してから進む。tower／tower_extra／
        # secret はすべてここを通る。
        st, payload = self.call(
            "POST", f"/users/{self.pid}/tower-states",
            "UserTowerCreate", {"PlayerId": self.pid},
            allow_fail=True, retries=0)
        if st == 200 and isinstance(payload, dict) and payload.get("UserTowerState"):
            s["UserTowerState"] = payload["UserTowerState"]
            if payload.get("UserTowerStages") is not None:
                s["UserTowerStages"] = payload["UserTowerStages"]
        else:
            s = self.fetch_suites()
        if not s.get("UserTowerState"):
            raise PhaseStop(
                "夢幻廻楼の状態を作成できませんでした"
                f"（作成API HTTP {st}・ストーリー進行が必要です）")

    def phase_tower(self):
        stages = sorted(self.masters.table("TowerStageMasters"),
                        key=lambda x: x["Floor"])
        self.fetch_suites()
        self._require_tower_unlocked()
        self.ensure_deck(9)
        s = self.suites
        max_floor = (s.get("UserTowerState") or {}).get("MaxFloor", 0) or 0
        top = stages[-1]["Floor"] if stages else 0
        done = 0
        for stg in stages:
            if stg["Floor"] <= max_floor:
                continue
            self.tower_battle(stg["TowerStageId"], 1)
            done += 1
            if done % 10 == 0:
                self.fetch_suites()
                self._event("tower", floor=stg["Floor"], top=top)
        self.fetch_suites()
        reached = (self.suites.get("UserTowerState") or {}).get("MaxFloor")
        self._event("tower", floor=reached, top=top, finished=True)
        return {"done": done, "max_floor": reached, "top": top}

    def phase_tower_extra(self):
        self.fetch_suites()
        self._require_tower_unlocked()
        self.ensure_deck(20)
        stages = sorted(
            [x for x in self.masters.table("TowerExtraStageMasters")
             if x["ResetGroup"] == 2], key=lambda x: x["Floor"])
        s = self.fetch_suites()
        if not s.get("UserTowerExtraState"):
            self.call("POST", f"/users/{self.pid}/tower-extra-states",
                      "UserTowerExtraCreate", {"PlayerId": self.pid})
            s = self.fetch_suites()
        cleared = {x.get("TowerExtraStageId")
                   for x in s.get("UserTowerExtraStages", [])
                   if x.get("ClearedStage") or x.get("Cleared")}
        done = 0
        for stg in stages:
            if stg["TowerExtraStageId"] in cleared:
                continue
            state = self.suites["UserTowerExtraState"]
            _st, payload = self.call(
                "POST",
                f"/users/{self.pid}/tower-extra-states/{state['UserTowerExtraStateId']}/battle",
                "UserTowerExtraBattlePlay",
                {"PlayerId": self.pid,
                 "TowerExtraStageId": stg["TowerExtraStageId"],
                 "UserBattle": self.suites["UserBattle"],
                 "UserTowerExtraState": state})
            battle, ub = payload["Battle"], payload["UserBattle"]
            if payload.get("UserTowerExtraState"):
                state = payload["UserTowerExtraState"]
            record = self.make_record(battle)
            _st, payload = self.call(
                "PUT",
                f"/users/{self.pid}/tower-extra-states/{state['UserTowerExtraStateId']}/battle/{battle['BattleId']}/complete",
                "UserTowerExtraBattleComplete",
                {"PlayerId": self.pid, "UserBattle": ub,
                 "UserCards": self.deck_cards(self.suites),
                 "UserTowerExtraState": state, "BattleRecord": record})
            if isinstance(payload, dict):
                if payload.get("UserTowerExtraState"):
                    self.suites["UserTowerExtraState"] = payload["UserTowerExtraState"]
                if payload.get("UserBattle"):
                    self.suites["UserBattle"] = payload["UserBattle"]
            done += 1
            if done % 10 == 0:
                self._event("tower_extra", done=done)
        self.fetch_suites()
        self._event("tower_extra", done=done, finished=True)
        return {"done": done}

    def phase_secret(self):
        stages = sorted(self.masters.table("TowerSecretStageMasters"),
                        key=lambda x: x["Floor"])
        self.fetch_suites()
        self._require_tower_unlocked()
        done, skipped = 0, []
        for stg in stages:
            try:
                self.tower_battle(stg["TowerSecretStageId"], 2)
                done += 1
            except PhaseStop as e:
                # 編成条件などで進めない階は飛ばす（実測: 最終階は要ガチャ）
                skipped.append(stg["Floor"])
                self.log(f"秘境 {stg['Floor']}階 スキップ: {e}")
                self.fetch_suites()
        self.fetch_suites()
        self._event("secret", done=done, skipped=skipped, finished=True)
        return {"done": done, "skipped": skipped}

    # ---------- 強敵邂逅 ----------
    def phase_bosses(self):
        self.fetch_suites()
        self.ensure_deck(12)
        stages = [x for x in self.masters.table("AttributeBattleStageMasters")
                  if x["AttributeBattleStageGroupId"] == 5]
        stages.sort(key=lambda x: (x["DifficultyType"], x["AttributeType"]))
        s = self.fetch_suites()
        if not s.get("UserAttributeBattleState"):
            self.call("POST", f"/users/{self.pid}/attribute-battle-states",
                      "UserAttributeBattleCreate", {"PlayerId": self.pid})
            s = self.fetch_suites()
        done, skipped = 0, 0
        for stg in stages:
            state = self.suites["UserAttributeBattleState"]
            try:
                _st, payload = self.call(
                    "POST",
                    f"/users/{self.pid}/attribute-battle-states/{state['UserAttributeBattleStateId']}/battle",
                    "UserAttributeBattleBattlePlay",
                    {"PlayerId": self.pid,
                     "AttributeBattleStageId": stg["AttributeBattleStageId"],
                     "UserBattle": self.suites["UserBattle"],
                     "UserAttributeBattleState": state}, retries=0)
            except PhaseStop as e:
                # ストック不足・累計ダメージ条件などで開始できない分は飛ばす
                skipped += 1
                self.log(f"強敵 {stg['AttributeBattleStageId']} 開始不可: {e}")
                self.fetch_suites()
                continue
            battle, ub = payload["Battle"], payload["UserBattle"]
            if payload.get("UserAttributeBattleState"):
                state = payload["UserAttributeBattleState"]
            ach = payload.get("UserAttributeBattleAchievement")
            if ach is None:
                for a in self.suites.get("UserAttributeBattleAchievements", []):
                    if a.get("AttributeBattleStageId") == stg["AttributeBattleStageId"]:
                        ach = a
            total_damage = stg["LimitDamage"]
            record = self.make_record(
                battle, turns=stg.get("TurnLimit") or 17,
                total_damage=total_damage)
            try:
                _st, payload = self.call(
                    "PUT",
                    f"/users/{self.pid}/attribute-battle-states/{state['UserAttributeBattleStateId']}/battle/{battle['BattleId']}/complete",
                    "UserAttributeBattleBattleComplete",
                    {"PlayerId": self.pid, "AttributeBattleBattleResultType": 1,
                     "UserBattle": ub,
                     "UserCards": self.deck_cards(self.suites),
                     "UserAttributeBattleState": state,
                     "UserAttributeBattleAchievement": ach,
                     "BattleRecord": record, "TotalDamage": total_damage},
                    retries=0)
            except PhaseStop as e:
                skipped += 1
                self.log(f"強敵 {stg['AttributeBattleStageId']} 完了不可: {e}")
                self.fetch_suites()
                continue
            if isinstance(payload, dict):
                if payload.get("UserAttributeBattleState"):
                    self.suites["UserAttributeBattleState"] = \
                        payload["UserAttributeBattleState"]
                if payload.get("UserBattle"):
                    self.suites["UserBattle"] = payload["UserBattle"]
            done += 1
            self.fetch_suites()
            self._event("bosses", done=done, skipped=skipped)
        self._event("bosses", done=done, skipped=skipped, finished=True)
        return {"done": done, "skipped": skipped}

    # ---------- チュートリアル初期化（初期垢） ----------
    def tutorial_init(self):
        """新規垢のチュートリアル初期化（Skip 1回＋初期プレゼント回収）。

        正規手順は実証済み（2026-12-13）: POST
        /users/{playerId}/tutorials/{userTutorialId}/skip に
        {PlayerId, CurrentUserTutorial(before無変更),
        UserTutorial(after: ActivatedTutorial=900)}。
        名前設定は登録DTOで完結済みのため、初期化は Skip のみ。
        Skip 後はデッキが自動生成され、初期プレゼント（DELETE /presents
        で受取）で残高が入る（実測約8,150。うち7,500はキャンペーン系で
        時期変動あり）。既に完了済み（900）なら Skip は飛ばす。"""
        s = self.fetch_suites()
        tutorial = s.get("UserTutorial") or {}
        step = tutorial.get("ActivatedTutorial")
        if step != 900:
            after = copy.deepcopy(tutorial)
            after["ActivatedTutorial"] = 900
            st, payload = self.call(
                "POST",
                f"/users/{self.pid}/tutorials/{tutorial.get('UserTutorialId')}/skip",
                "UserTutorialSkip",
                {"PlayerId": self.pid,
                 "CurrentUserTutorial": copy.deepcopy(tutorial),
                 "UserTutorial": after},
                allow_fail=True, retries=0)
            if st != 200:
                # 応答が失敗でもサーバー側で処理済みのことがある（既知パターン）
                s = self.fetch_suites()
                if (s.get("UserTutorial") or {}).get("ActivatedTutorial") != 900:
                    raise PhaseStop(f"チュートリアルSkipに失敗 HTTP {st}")
            s = self.fetch_suites()
            step = (s.get("UserTutorial") or {}).get("ActivatedTutorial")
            if step != 900:
                raise PhaseStop(f"チュートリアルSkip後も未完了です（ステップ={step}）")
        received = self.claim_presents()
        s = self.fetch_suites()
        self._event("tutorial", step=step, presents=received)
        return {"step": step, "presents": received,
                "balance": self.balance(s)}

    # ---------- メニュー実行 ----------
    def run_menu(self, menu: str) -> dict:
        phases = MENU_PHASES[menu]
        results = {}
        self.fetch_suites()
        start_balance = self.balance(self.suites)
        self._event("start", menu=menu, start_balance=start_balance)
        for phase in phases:
            self._check_stop()
            self._event(phase, started=True)
            results[phase] = getattr(self, f"phase_{phase}")()
            self.claim_all(phase)
        summary = self.summary()
        summary["start_balance"] = start_balance
        summary["phases"] = results
        self._event("done", **{k: v for k, v in summary.items()
                               if k != "phases"})
        return summary
