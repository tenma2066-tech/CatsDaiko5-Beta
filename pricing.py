"""料金の計算（サーバー側の正）。画面（templates/main.html の renderCart）の見積もりはこれに合わせる。
金額が画面とずれないことは test_price_parity.py（ブラウザ）で確かめる。料金そのものは管理画面で変える（PRICES を書き換える）。
app.py から移した（2026-11-23、docs/AUDIT_PLAN.md C1）。app.py からも同じ名前で使える。"""
import json
import os

import engine

PRICES = {"chara": 50, "crash": 50, "ban_guarantee": 500, "clone": 100, "other": 25, "playtime10": 10, "restart": 50,
          # ツムツム代行（別の大メニュー。1メニューごとの料金）
          "tsum_coin": 50, "tsum_coin_max": 50, "tsum_level_max": 50, "tsum_score": 50, "tsum_score_max": 50,
          "tsum_tsum_lv": 50, "tsum_tsum_lv_pick": 50, "tsum_all_lv": 300, "tsum_medal": 50, "tsum_medal_max": 50,
          "tsum_nickname": 50, "tsum_box": 100, "tsum_premium": 100, "tsum_pickup": 100, "tsum_premium_plus": 100, "tsum_guest_create": 30,
          # ぷにぷに代行（3つ目の大メニュー）
          "puni_account": 50, "puni_aged": 100, "puni_farm_10": 50, "puni_hour": 100,
          "puni_hitodama": 50, "puni_coin_gacha": 60, "puni_stage_clear": 50,
          "puni_coin_gacha_normal": 50, "puni_missions": 30, "puni_presents": 30,
          "puni_deck": 30, "puni_level_open": 50,
          # ボク殺3代行（4つ目の大メニュー。金額は未設定＝0円で追加し、管理パネルの料金変更（price_set）で決める。
          # 設定されるまでは /api/boku/order が注文を断る。既存キーの金額は変えていない）
          "boku_all_servants": 0, "boku_all_artifacts": 0, "boku_coin": 0, "boku_ruby": 0, "boku_relic": 0,
          "boku_god_ball": 0, "boku_all_materials": 0, "boku_skills": 0, "boku_vip": 0, "boku_player_lv": 0,
          "boku_ad_packs": 0, "boku_monthly": 0,
          # プロスピA新エンジン（psp2。5つ目の大メニュー。金額は未設定＝0円で追加し、管理パネルの料金変更（price_set）で決める。
          # 設定されるまでは /api/psp2/order が注文を断る。既存キーの金額は変えていない）
          "psp2_vroad": 0, "psp2_account": 0, "psp2_stone": 0,
          # 試練はエナジー予算ティア別（予算は上のティアへ切り上げ。全ティア未設定＝0円）
          "psp2_trial_50": 0, "psp2_trial_100": 0, "psp2_trial_200": 0,
          "psp2_trial_375": 0, "psp2_trial_750": 0,
          # ファンパレ代行（phanpara。金額は未設定＝0円で追加し、管理パネルの料金変更（price_set）で決める。
          # 設定されるまでは /api/phanpara/order が注文を断る。既存キーの金額は変えていない）
          "phanpara_full": 0, "phanpara_tower": 0, "phanpara_story": 0,
          "phanpara_bosses": 0, "phanpara_initial": 0,
          # チケット（クーポンコード式。全部門で使える）
          "ticket_once": 1000, "ticket_day": 500, "ticket_unlimited": 9800,
          # ソースコード購入（このお店の仕組み一式の zip）
          "source_code": 5000}
PRICE_LABELS = {"chara": "キャラ指定（1体・1項目ごと）", "crash": "クラッシュ解除（1件）", "ban_guarantee": "バン保証",
                "clone": "アカウント複製", "other": "それ以外のメニュー（1件）", "playtime10": "プレイ時間（10分ごと）",
                "restart": "初期垢作成（リスタートパック・基本料金）",
                "tsum_coin": "ツム：コイン指定", "tsum_coin_max": "ツム：コインMAX",
                "tsum_level_max": "ツム：プレイヤーレベルMAX", "tsum_score": "ツム：スコア指定",
                "tsum_score_max": "ツム：スコアMAX", "tsum_tsum_lv": "ツム：ツムレベルMAX",
                "tsum_tsum_lv_pick": "ツム：指定ツムをレベルMAX", "tsum_all_lv": "ツム：全ツムをレベルMAX",
                "tsum_medal": "ツム：メダル指定", "tsum_medal_max": "ツム：メダルMAX", "tsum_nickname": "ツム：ニックネーム変更",
                "tsum_box": "ツム：セレクトBOX完売",
                "tsum_premium": "ツム：プレミアム完売", "tsum_pickup": "ツム：ピックアップガチャMAX", "tsum_premium_plus": "ツム：プレミアムBOX+", "tsum_guest_create": "ツム：ゲストアカウント生成",
                "puni_account": "ぷに：アカウント作成（1件）", "puni_aged": "ぷに：久垢作成（1件）",
                "puni_farm_10": "ぷに：自動周回（10周ごと）", "puni_hour": "ぷに：回し放題（1時間ごと）",
                "puni_hitodama": "ぷに：ひとだま補充", "puni_coin_gacha": "ぷに：コインガチャ回し切り",
                "puni_stage_clear": "ぷに：ステージクリア（1マップ単発）",
                "puni_coin_gacha_normal": "ぷに：通常コインガチャ回し切り", "puni_missions": "ぷに：ミッション報酬受取",
                "puni_presents": "ぷに：プレゼント受取", "puni_deck": "ぷに：最強編成", "puni_level_open": "ぷに：レベル上限解放",
                "boku_all_servants": "ボク殺：全下僕", "boku_all_artifacts": "ボク殺：全アーティファクト",
                "boku_coin": "ボク殺：コイン", "boku_ruby": "ボク殺：ルビー", "boku_relic": "ボク殺：時のかけら",
                "boku_god_ball": "ボク殺：神玉", "boku_all_materials": "ボク殺：全素材", "boku_skills": "ボク殺：全スキル",
                "boku_vip": "ボク殺：VIP", "boku_player_lv": "ボク殺：基本攻撃力", "boku_ad_packs": "ボク殺：広告破壊パック",
                "boku_monthly": "ボク殺：月額会員",
                "psp2_vroad": "プロスピ（新）：Vロード周回", "psp2_account": "プロスピ（新）：アカウント作成",
                "psp2_stone": "プロスピ（新）：石垢作成",
                "psp2_trial_50": "プロスピ（新）：試練アイテム周回（エナジー予算50ティア）",
                "psp2_trial_100": "プロスピ（新）：試練アイテム周回（エナジー予算100ティア）",
                "psp2_trial_200": "プロスピ（新）：試練アイテム周回（エナジー予算200ティア）",
                "psp2_trial_375": "プロスピ（新）：試練アイテム周回（エナジー予算375ティア）",
                "psp2_trial_750": "プロスピ（新）：試練アイテム周回（エナジー予算750ティア）",
                "phanpara_full": "ファンパレ：廻珠回収フルセット",
                "phanpara_tower": "ファンパレ：夢幻廻楼全踏破",
                "phanpara_story": "ファンパレ：ストーリー全クリア",
                "phanpara_bosses": "ファンパレ：強敵邂逅",
                "phanpara_initial": "ファンパレ：石垢在庫販売（廻珠約71,000級）",
                "ticket_once": "チケット：1回なんでも無料", "ticket_day": "チケット：期間無料（1日・長いほど割安になる基準）",
                "ticket_unlimited": "チケット：期間無料（無制限）",
                "source_code": "ソースコード購入（一式・zip）"}
PT_KEY = "プレイ時間+分"          # qty に入れる「プレイ時間を増やす（分）」の特別なキー
PT_MIN_MINUTES = 60
PT_MAX_MINUTES = 2147483647 // (30 * 60)   # セーブの上限（1/30秒単位の int）を超えない
RESTART_KEY = "初期垢作成（リスタートパック）"   # others に入れる特別な項目
COUPON_MIN = 200                  # 200円以上の購入で発行・利用
COUPON_DAYS = 30

# ---- チケット・支援BOX（docs/TICKETS.md）
TICKET_MAX_DAYS = 30             # 期間チケットは 1〜30日。その上は「無制限」
TICKET_CURVE = 0.7               # 期間の料金 = 1日の料金 × 日数^0.7（長いほど1日あたりが安い）
TICKET_ONCE_DAYS = 180           # 1回無料チケットの有効期限
SUPPORT_MIN = 100                # 支援BOX：100円から
SUPPORT_MAX = 100000
SUPPORT_COUPON_PCT = 30          # 1回の支援ごとに 30%引きクーポン
SUPPORT_COUPON_DAYS = 90
SOURCE_KEEP_DAYS = 30            # ソースコード購入：購入から30日は、注文番号でもう一度ダウンロードできる
NOT_SERVICE_PREFIXES = ("ticket_", "source_")   # 代行メニューではない料金（Q&A の料金一覧・比較グラフの初期値から外す）


def ticket_period_price(days: int) -> int:
    """期間チケットの料金。days=0 は無制限。10円単位に切り上げ、無制限の料金を超えない。"""
    import math
    unlimited = int(PRICES.get("ticket_unlimited", 0))
    days = int(days)
    if days == 0:
        return unlimited
    if not 1 <= days <= TICKET_MAX_DAYS:
        raise ValueError("days")
    raw = math.ceil(PRICES.get("ticket_day", 0) * days ** TICKET_CURVE / 10) * 10
    return min(raw, unlimited) if unlimited else raw

CRASH_ITEMS = ("ガマトトのクラッシュ修正", "オトート砲台のクラッシュ修正")

def _one_legend_tier(subs):
    """同じレジェンドの段階は、いちばん上だけを残す（下の段階は含まれるので、二重に料金を取らない）。"""
    best = {}
    for x in subs:
        t = engine.LEGEND_TIERS.get(x)
        if t and (t[0] not in best or t[1] > engine.LEGEND_TIERS[best[t[0]]][1]):
            best[t[0]] = x
    return [x for x in subs if x not in engine.LEGEND_TIERS or best.get(engine.LEGEND_TIERS[x][0]) == x]

def _load_event_maps():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "event_maps.json"), encoding="utf-8") as f:
            return json.load(f)["maps"]
    except (OSError, ValueError, KeyError):
        return []


_ALL_EVENT_MAPS = _load_event_maps()                # イベント・コラボステージの一覧（ゲームデータから作成）
EVENT_BY_ID = {m["id"]: m for m in _ALL_EVENT_MAPS}  # 実行用（支払い済みの古い注文のため、コラボも残す）
EVENT_MAPS = [m for m in _ALL_EVENT_MAPS if m.get("cat") != "コラボ"]   # 選べるのはイベントステージだけ（コラボは外す）
EVENT_SELECTABLE = {m["id"] for m in EVENT_MAPS}
EV_PREFIX = "EV:"                                   # 注文の中では「その他」に EV:マップ番号 として入れる


def _event_ids(others):
    out = []
    for x in others:
        if str(x).startswith(EV_PREFIX) and str(x)[3:].isdigit() and int(str(x)[3:]) in EVENT_BY_ID:
            out.append(int(str(x)[3:]))
    return out


def _legend_kinds(subs):
    return {engine.LEGEND_TIERS[x][0] for x in subs if x in engine.LEGEND_TIERS}

DB_OFFSET = 1

def chara_units(cat_nums, cat_settings) -> int:
    """キャラ1体ごとに、設定した項目（レベル・形態・本能）1つにつき1件。設定なし（解放のみ）は1件。
    レベルは本体レベルと＋値をまとめて1件とする。cat_settings のキーはセーブ内部ID（番号-1）。"""
    total = 0
    for n in cat_nums:
        s = (cat_settings or {}).get(n - DB_OFFSET) or {}
        k = (1 if ("base_level" in s or "plus_level" in s) else 0) + (1 if "form" in s else 0) + (1 if s.get("talents_all") else 0)
        total += max(1, k)
    return total


def compute_amount(items, subs, others, qty, cat_nums, clone, integrity_only, cat_settings=None) -> tuple[int, list]:
    """サーバー側で金額を決める（ブラウザの金額は信用しない）。戻り値は (合計, 内訳)。"""
    if integrity_only:
        return PRICES["ban_guarantee"], [("バン保証（セーブの検査・修復）", 1, PRICES["ban_guarantee"])]
    if clone:
        return PRICES["clone"], [("アカウント複製", 1, PRICES["clone"])]
    crash = [x for x in others if x in CRASH_ITEMS]
    restart = RESTART_KEY in others
    pt_min = int(qty.get(PT_KEY, 0) or 0)
    plain_qty = {k for k in qty if k != PT_KEY}
    events = _event_ids(others)
    plain_others = [x for x in others if x not in CRASH_ITEMS and x != RESTART_KEY and not str(x).startswith(EV_PREFIX)]
    # 種類ごとの数量指定（「マタタビ#3」など）は、元の項目1件としてまとめて数える
    legend = [x for x in subs if x in engine.LEGEND_TIERS]
    legend_units = sum(engine.LEGEND_TIERS[x][1] for x in legend)   # レジェンドは段階が上がるごとに1件分（+25円）ずつ高くなる
    other_n = len(set(items) | {str(k).split("#")[0] for k in plain_qty}) + len(subs) - len(legend) + len(plain_others)
    rows = [("初期垢作成（リスタートパック）", 1 if restart else 0, PRICES["restart"]),
            ("レジェンドストーリー（段階ごとに1件分）", legend_units, PRICES["other"]),
            ("イベントステージ（1マップごと）", len(events), PRICES["other"]),
            ("キャラ指定（レベル・形態・本能など1項目ずつ）", chara_units(cat_nums, cat_settings), PRICES["chara"]),
            ("クラッシュ解除", len(crash), PRICES["crash"]),
            ("プレイ時間（10分ごと）", pt_min // 10, PRICES["playtime10"]),
            ("その他の項目", other_n, PRICES["other"])]
    rows = [r for r in rows if r[1]]
    return sum(n * p for _, n, p in rows), rows


def compute_tsum_amount(menus, qty=None) -> tuple[int, list]:
    """ツムツム代行の金額を決める（サーバー側の正）。戻り値は (合計, 内訳)。
    メニュー1件ごとに料金がかかる。数量（コインの枚数など）では値段は変わらない。"""
    import tsum_service
    rows = []
    for key in tsum_service.sort_menus(menus or []):
        price = PRICES.get(tsum_service.MENUS[key]["price"], 0)
        rows.append((f"ツムツム：{tsum_service.menu_label(key)}", 1, price))
    return sum(n * p for _, n, p in rows), rows


def compute_boku_amount(menus) -> tuple[int, list]:
    """ボク殺3代行の金額を決める（サーバー側の正）。戻り値は (合計, 内訳)。
    メニュー1件ごとに料金がかかる。料金は PRICES の boku_*（未設定は0円）。
    合計が0円の間は注文を受け付けない（/api/boku/order 側で断る）。"""
    from discord_free import boku
    rows = []
    for key in boku.MENU_ORDER:
        if key in (menus or []):
            rows.append((f"ボク殺3：{boku.MENUS[key][1]}", 1, int(PRICES.get(boku.price_key(key), 0) or 0)))
    return sum(n * p for _, n, p in rows), rows


def compute_psp2_amount(menu, energy_budget=None) -> tuple[int, list]:
    """プロスピA新エンジン（psp2）代行の金額を決める（サーバー側の正）。戻り値は (合計, 内訳)。
    注文は1件につき1メニュー。料金は PRICES の psp2_*（未設定は0円）。
    試練だけエナジー予算ティア別：予算は上のティアへ切り上げ、750を超えた分は
    追加ティアを足す（psp2.trial_tiers_for_budget）。必要なティアのどれか1つでも
    未設定（0円）なら合計は0で、注文を受け付けない（/api/psp2/order 側で断る）。"""
    from discord_free import psp2
    if menu not in psp2.MENUS:
        return 0, []
    if menu == "trial":
        budget = energy_budget if isinstance(energy_budget, int) else psp2.TRIAL_ENERGY_BUDGET_DEFAULT
        tiers = psp2.trial_tiers_for_budget(budget)
        rows = [(f"プロスピ（新）：{psp2.MENUS[menu][1]}（エナジー予算{tier}ティア）", 1,
                 int(PRICES.get(psp2.trial_price_key(tier), 0) or 0)) for tier in tiers]
        if any(p <= 0 for _, _, p in rows):
            return 0, rows
        return sum(p for _, _, p in rows), rows
    price = int(PRICES.get(psp2.price_key(menu), 0) or 0)
    return price, [(f"プロスピ（新）：{psp2.MENUS[menu][1]}", 1, price)]


def compute_phanpara_amount(menu) -> tuple[int, list]:
    """ファンパレ代行の金額を決める（サーバー側の正）。戻り値は (合計, 内訳)。
    注文は1件につき1メニュー。料金は PRICES の phanpara_*（未設定は0円）。
    0円の間は注文を受け付けない（/api/phanpara/order 側で断る）。"""
    from discord_free import phanpara
    if menu not in phanpara.MENUS:
        return 0, []
    price = int(PRICES.get(phanpara.price_key(menu), 0) or 0)
    return price, [(f"ファンパレ：{phanpara.MENUS[menu][1]}", 1, price)]


def compute_puni_amount(menus, qty=None) -> tuple[int, list]:
    """ぷにぷに代行の金額を決める（サーバー側の正）。戻り値は (合計, 内訳)。
    puni_farm は 10周ごとに1件、puni_unlimited は 1時間ごとに1件、
    puni_account/puni_aged は作成件数ぶん、ほかは 1件固定。
    件数の計算規則そのものは puni_service.pricing_units が決める。"""
    import puni_service
    rows = []
    for price_key, units in puni_service.pricing_units(menus or [], qty or {}):
        label = puni_service.MENUS.get(
            next((k for k, v in puni_service.MENUS.items() if v["price"] == price_key), ""), {}
        ).get("label") or PRICE_LABELS.get(price_key, price_key)
        price = PRICES.get(price_key, 0)
        rows.append((f"ぷにぷに：{label}", units, price))
    return sum(n * p for _, n, p in rows), rows
