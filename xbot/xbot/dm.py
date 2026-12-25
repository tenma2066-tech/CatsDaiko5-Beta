"""DM の自動返信：決まりと台帳（画面の操作は dmpage.py）。

だいじにしていること：
- 迷ったら返さない。返さなかったものは、必ず「未対応」か「要対応」に残して知らせる（だまって放っておかない）
- 人（オーナー）が話している会話には入らない
- 同じメッセージに 2 回返さない。送る直前に台帳へ書き、そのあと何が起きても送り直さない
- 記録に、相手の名前や文を書かない（会話の短い番号だけ）"""
import hashlib
import random
import re
import time
from datetime import datetime

from . import ai, aiuse, control, health, logic, posting, store
from .browser import AccountLocked, Blocked, BrowserMissing, Canceled, LayoutChanged, NotLoggedIn, Unsure
from .dmpage import Changed, DMPage

OLD_SEC = 24 * 3600              # これより古い文には返さない
HUMAN_SEC = 7 * 86400            # 人が手で返した会話から、自動が離れる長さ
LOOK_ONLY_SEC = 3 * 86400        # これだけ間があいたら、はじめの 1 回は見るだけ
RUN_MAX_SEC = 10 * 60            # 1 回の確認の長さの上限
OPEN_FAIL_STOP = 3               # 1 つも読めないまま、会話を開けないのがこの数続いたら、画面の変わり目とみて打ち切る（同じ会話だけなら、この回数で人に渡す）
SCAN_MAX = 40                    # 一覧を下へ読み進める上限
UNREAD_SEC = 3600                # 未読のしるしだけを理由に、同じ会話をまた開くまでの間
BLOCK_REST = (6 * 3600, 24 * 3600)   # 断られたときの休み（1 回目・2 回目。3 回目は止めて、オーナーを待つ）
REQUESTS_MAX = 3                 # 1 回に許可するリクエスト
AUTO_OLD_SEC = 7 * 86400         # 全自動：これより古い文には、もう返さない（終わった話を蒸し返さない）
AUTO_HAND_SEC = 6 * 3600         # 全自動：人が手で返したあと、自動が待つ長さ
AUTO_CONV_MAX = 5                # 全自動：同じ会話に 1 日に返す上限（自動返信どうしの言い合いを止める）
AUTO_TEXT = {      # 全自動で、AI に書かせない返事。約束・金額は書かない
    "trouble": "ご連絡ありがとうございます。ご不便をおかけしていたら申し訳ありません。\nご注文・お支払い・アカウントのことは、この DM では確認できません。お手数ですが、Discord のサーバーでチケットを開いてお知らせください。そちらで内容を確認します。\n{link}",
    "picture": "ありがとうございます。この DM では画像などの中身を確認できません。ご用件を文字で送っていただくか、Discord のサーバーでお知らせください。招待リンクが開けなかったときも、こちらの新しいリンクからお入りください。\n{link}",
    "price": "ご連絡ありがとうございます。お値段の変更は、この DM ではお約束できません。いまの料金は Discord のサーバーで見られます。ご相談は、サーバーでチケットを開いてお知らせください。\n{link}",
    "ask": "ご連絡ありがとうございます。くわしいご案内は、Discord のサーバーで行っています。こちらからお問い合わせください。\n{link}"}
AUTO_LATE = "お返事が遅くなり、申し訳ありません。\n"
AUTO_NOTE = "※自動返信です。止めたいときは「停止」と送ってください"
PRICE_RE = re.compile(r"値下げ|値引|割引|安くな|安くし|安くで|まけて|おまけ|足りな(い|く)|無料で|タダで|ただで")     # 値段の相談
GROUP_RE = re.compile(r"g\d+")     # グループの会話の番号
PIN_WHY = "チャットの暗証番号が要ります（Discord の「🐦 X自動化」→「🔢 チャットの暗証番号」から入れてください）"

STOP_EXACT = {"停止", "ストップ", "stop", "止めて", "とめて", "やめて", "止めてください", "やめてください", "配信停止", "停止してください", "停止で", "停止お願いします", "いらない", "不要"}
STOP_RE = re.compile(r"(自動返信|自動の返信|返信|返事|メッセージ|dm|連絡|送って(くる|こない)).{0,8}(止め|とめ|やめ|停止|いりません|いらない|不要|こないで)|送らないで|送ってこないで|連絡してこないで")
TROUBLE_RE = re.compile(r"返金|払い戻|払った|払いました|支払い?(済|まし|った)|送金した|入金した|届かな|届いてな|届きませ|来な(い|く)|来てな|来ませ|まだ(です|来|届|終|か|でしょう)|いつ(終わ|届|来|になり|まで)|遅い|"
                        r"詐欺|騙|だまさ|通報|警察|消費者|弁護士|訴え|苦情|クレーム|最悪|ふざけ|ひどい|ban|垢バン|凍結|停止され|消えた|消えて|消され|ログインでき|入れな(い|く)|不具合|失敗|間違|違う(もの|の|やつ)|バグ|キャンセル|取り?消し|トラブル|問題が")


def tag(conv) -> str:
    """記録に書く、会話の短い番号（相手は分からない）。"""
    return hashlib.sha256(str(conv).encode()).hexdigest()[:6]


def _at(m):
    try:
        return datetime.fromisoformat(str(m.get("at") or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# ---------------------------------------------------------------- 決まり（画面にも台帳にも触らない）
def wants_stop(text) -> bool:
    t = re.sub(r"[\s。、！!.,…]+", "", logic.norm(text))
    return t in STOP_EXACT or (len(t) <= 40 and bool(STOP_RE.search(t)))


def owner_of(conv, now) -> tuple:
    """(いまの持ち主, これより前の手の返事は、もう数えない時刻)。人の期限（until）は、数えた返事から HUMAN_SEC あと。"""
    owner, until = conv.get("owner") or "auto", float(conv.get("until") or 0)
    if owner == "human" and until:
        return ("auto" if now > until else "human"), until - HUMAN_SEC
    return owner, until if owner == "auto" else 0


def after_seen(msgs, conv) -> list:
    """前に見た所（last_key）より後の文。見つからなければ全部（画像の番号が前の形のままの台帳も、ここで全部を見直す）。"""
    for i in range(len(msgs) - 1, -1, -1):
        if msgs[i]["key"] == conv.get("last_key"):
            return msgs[i + 1:]
    return msgs


def waiting(msgs, conv, now) -> list:
    """最後の自分側の文より後の、相手の文（続けて送られた分を、まとめて見る）。人が見ている会話では、前に知らせた分をくり返さない。"""
    n = next((i for i, m in enumerate(reversed(msgs)) if m["mine"]), len(msgs))
    new = after_seen(msgs, conv)
    return [m for m in msgs[len(msgs) - n:] if owner_of(conv, now)[0] == "auto" or m in new]


def _started(th, replied_before) -> bool:
    return bool(th.get("start") and th.get("first_mine") and not replied_before)


def by_hand(th, conv, *, now, sent, replied_before) -> list:
    """台帳に無い自分側の文＝人が手で返した分。お店から話しかけた最初の 1 通は、数えない。"""
    if replied_before and not conv.get("last_key"):
        return []
    back = owner_of(conv, now)[1]
    first = th["msgs"][0] if _started(th, replied_before) else None
    return [m for m in after_seen(th["msgs"], conv) if m["mine"] and m is not first and m["key"] not in sent and not (_at(m) and _at(m) <= back)]


def is_trouble(m) -> bool:
    return bool(TROUBLE_RE.search(logic.norm(m["text"])))


def decide(th, conv, *, now, fresh_since, rule, sent, cooling, full, replied_before, seen=False) -> tuple:
    """この会話をどうするか：(すること, わけ)。すること＝none・item（未対応に残す）・handoff（要対応）・stop・human・reply。
    conv＝台帳の行（owner・until・last_key）。until＝自動に戻る（戻した）時刻。sent＝自動で送った文の番号・fresh_since＝時刻の分からない文を新しいとみてよい時刻（無ければ None）
    rule＝当てはまったルール（要対応のルールを優先）・seen＝最後の文が、もう未対応か要対応に入っている"""
    msgs, last, new = th["msgs"], th["msgs"][-1], after_seen(th["msgs"], conv)
    owner = owner_of(conv, now)[0]
    pressed = float(conv.get("until") or 0) if (conv.get("owner") or "auto") == "auto" else 0      # 「自動返信に戻す」を押した時刻
    if any(wants_stop(m["text"]) for m in new if not m["mine"] and not (_at(m) and _at(m) <= pressed)):
        return "stop", "自動返信を止めてほしいという連絡"
    if last["mine"]:
        return ("human", "手で返した会話") if owner == "auto" and by_hand(th, conv, now=now, sent=sent, replied_before=replied_before) else ("none", "")
    if seen or last["key"] == conv.get("last_key"):      # 一度見て、返さないと決めた文。下書きで返事を作っただけの文は last_key を進めないので、ここに当たらない
        return "none", ""
    if any(is_trouble(m) for m in waiting(msgs, conv, now)):
        return "handoff", "お金・トラブル・注文のことのようです"
    if rule and rule["kind"] == "handoff":
        return "handoff", f"ルール「{rule['name']}」に当てはまります"
    return hold(th, conv, now=now, fresh_since=fresh_since, sent=sent, cooling=cooling, full=full, replied_before=replied_before)


def hold(th, conv, *, now, fresh_since, sent, cooling, full, replied_before) -> tuple:
    """最後の文に、いま返してよいか。よければ reply、だめなら、することとわけ。"""
    last, at = th["msgs"][-1], _at(th["msgs"][-1])
    if last["kind"] != "text" or not last["text"]:
        return "item", "画像やスタンプなど、文字でないメッセージ"
    if (now - at > OLD_SEC) if at else not fresh_since:
        return "item", "1 日より前に来たメッセージ" if at else "いつ来たか分からないメッセージ"
    owner = owner_of(conv, now)[0]
    if owner != "auto":
        return "item", {"human": "人が話している会話の続き", "handoff": "要対応にした会話の続き", "stopped": "自動返信を止めた相手から"}.get(owner, "人が見る会話")
    if _started(th, replied_before):
        return "item", "お店から話しかけた会話への返事"
    if by_hand(th, conv, now=now, sent=sent, replied_before=replied_before):
        return "human", "手で返した会話の続き"
    if cooling:
        return "item", "自動で返したばかりの相手から、続きのメッセージ"
    if full:
        return "item", "1 時間に返す数の上限に達しています"
    return "reply", ""


# ---------------------------------------------------------------- 台帳
def rules():
    with store.db() as d:
        return [dict(r) for r in d.execute("SELECT * FROM rules WHERE enabled=1")]


def _conv(key) -> dict:
    with store.db() as d:
        r = d.execute("SELECT * FROM dm_convs WHERE conv=?", (key,)).fetchone()
    return dict(r) if r else {}


def _save(key, **kw):
    kw["updated"] = time.time()
    with store.tx() as d:
        d.execute("INSERT OR IGNORE INTO dm_convs(conv, updated) VALUES(?,?)", (key, kw["updated"]))
        d.execute("UPDATE dm_convs SET " + ", ".join(f"{k}=?" for k in kw) + " WHERE conv=?", (*kw.values(), key))


def _item(key, m, who, why) -> int:
    """未対応の一覧に足す（同じメッセージは 1 回だけ）。足したら 1。"""
    with store.db() as d:
        return d.execute("INSERT OR IGNORE INTO dm_items(conv, msg_key, who, why, snippet, at) VALUES(?,?,?,?,?,?)",
                         (key, m["key"], who or None, why, (m["text"] or "（文字なし）")[:200], time.time())).rowcount


def _handoff(key, m, who, why, rule_id=None) -> int:
    """要対応（パネルと Sala の受信箱に出る表）に足して、すぐ知らせる。足したら 1。"""
    with store.db() as d:
        new = d.execute("INSERT OR IGNORE INTO handoffs(conv, msg_hash, who, rule_id, snippet, at) VALUES(?,?,?,?,?,?)",
                        (key, m["key"], who or None, rule_id, (m["text"] or "（文字なし）")[:200], time.time())).rowcount
    if new:
        store.log("warn", "handoff", f"要対応の DM が来ました：{why}（会話 {tag(key)}・自動では返しません）")
    return new


def _seen(key, msg_key) -> tuple:
    """(未対応に入っているか, 要対応に入っているか)。対応ずみにした分も入る。"""
    with store.db() as d:
        return (d.execute("SELECT 1 FROM dm_items WHERE conv=? AND msg_key=?", (key, msg_key)).fetchone() is not None,
                d.execute("SELECT 1 FROM handoffs WHERE conv=? AND msg_hash=?", (key, msg_key)).fetchone() is not None)


def _replied(key):
    """(この会話に自動で返したことがあるか, 最後に返した時刻)"""
    with store.db() as d:
        t = d.execute("SELECT MAX(at) AS t FROM replied WHERE conv=? AND dry=0", (key,)).fetchone()["t"]
    return t is not None, t


def _claim(key, m, rule, who) -> bool:
    """このメッセージに返す権利を取る（送る直前）。もう返してあれば False。"""
    with store.tx() as d:
        if d.execute("SELECT 1 FROM replied WHERE conv=? AND msg_hash=? AND dry=0", (key, m["key"])).fetchone():
            return False
        d.execute("INSERT INTO replied(conv, msg_hash, rule_id, at, dry, who) VALUES(?,?,?,?,0,?) ON CONFLICT(conv, msg_hash) DO UPDATE SET "
                  "rule_id=excluded.rule_id, at=excluded.at, dry=0, who=excluded.who", (key, m["key"], rule["id"] if rule else None, time.time(), who or None))
    return True


# ---------------------------------------------------------------- 1 つの会話
def _write(s, th, rule, who, **kw):
    """返事の文を作る：(すること, 文, わけ)。AI がだめなら、決まった文は送らず人に渡す。"""
    must = logic.render_reply(rule["reply"], who) if rule else ""
    if not (s.get("ai_reply") and ai.enabled()):
        return ("reply", must, "") if must.strip() else ("item", "", "当てはまる返信ルールがありません")
    hist = [{"mine": m["mine"], "text": m["text"] or "（画像など）"} for m in th["msgs"]]      # 続けて送られた文は、ai.py が 1 つにまとめて渡す
    try:
        res, yen = ai.write_reply(s.get("ai_persona") or "", s.get("ai_facts") or "", th["msgs"][-1]["text"], who or "", must, history=hist, **kw)
    except ai.AIError as e:
        aiuse.used("dm", e.yen, ok=False, why=str(e))
        return "handoff", "", "AI が返事を作れませんでした"
    aiuse.used("dm", yen)
    if res["action"] == "reply":
        return "reply", res["text"], ""
    return ("handoff", "", ai.HANDOFF_WHY) if res["action"] == "handoff" else ("item", "", "AI は「返事はいらない」と判断：" + (res["reason"] or "あいさつ・宣伝など"))


def _waiting_items() -> set:
    """全自動にする前から、未対応に残っている会話（開けなかった分と、全自動が残した分は除く）。ここから片づける。"""
    with store.db() as d:
        return {r["conv"] for r in d.execute("SELECT DISTINCT conv FROM dm_items WHERE done=0 AND msg_key NOT LIKE 'open:%' AND msg_key NOT LIKE 'auto:%'")}


def auto_text(kind, rs) -> str:
    """AI に書かせない決まった文。リンクは、返信ルールにある物を使う。"""
    link = next((u for r in rs for u in ai.URL_RE.findall(r["reply"] or "")), "")
    return AUTO_TEXT[kind].format(link=link or "（リンクは、プロフィールにあります）")


def plan_auto(th, conv, *, now, sent, fresh_since, times, full, waiting_item, rule) -> tuple:
    """全自動のとき、この会話をどうするか：(すること, わけ)。
    none＝何もしない・later＝次の回にまた見る・stop・item＝人に残す・again＝案内したのに続いているトラブル・trouble／picture＝決まった文・write＝AI が書く"""
    msgs, last = th["msgs"], th["msgs"][-1]
    owner, pressed = conv.get("owner") or "auto", float(conv.get("until") or 0) if (conv.get("owner") or "auto") == "auto" else 0
    if owner == "stopped":
        return "none", ""
    n = next((i for i, m in enumerate(reversed(msgs)) if m["mine"]), len(msgs))
    pend, new = msgs[len(msgs) - n:], after_seen(msgs, conv)
    if any(wants_stop(m["text"]) for m in msgs if not m["mine"] and (m in new or m in pend) and not (_at(m) and _at(m) <= pressed)):
        return "stop", ""
    if last["mine"] or last["key"] == conv.get("last_key") and not waiting_item:
        return "none", ""
    at = _at(last)
    if at and now - at > AUTO_OLD_SEC:
        return "none", ""
    if not at and not fresh_since:
        return "item", "いつ来たか分からないメッセージ"
    if any(m["mine"] and m["key"] not in sent and now - (_at(m) or 0) < AUTO_HAND_SEC for m in msgs):
        return "later", "人が返したばかり"
    if full:
        return "later", "1 時間に返す数の上限"
    if sum(t >= now - 86400 for t in times) >= AUTO_CONV_MAX:
        return "item", "同じ相手への自動の返事が、1 日の上限に達しています"
    if any(is_trouble(m) for m in pend) or rule and rule["kind"] == "handoff":
        return ("again" if said_trouble(msgs) else "trouble"), ""
    if any(m["kind"] == "text" and m["text"] for m in pend):
        return "write", ""
    if any(m.get("media") for m in pend):
        return "picture", ""
    return ("none", "") if all(m.get("emoji") for m in pend) else ("item", "読み取れないメッセージ")


def said_trouble(msgs) -> bool:
    """見えている会話の中で、もうチケットへ案内したか。"""
    flat = lambda t: "".join((t or "").split())      # noqa: E731
    said = flat(AUTO_TEXT["trouble"].split("{")[0])
    return any(m["mine"] and said in flat(m["text"]) for m in msgs)


def _handle_auto(b, s, rs, key, th, counts, *, manual, fresh_since) -> bool:
    """全自動：読んだ会話を、人に回さずに片づける。戻り値は、返事を送ったか。"""
    now, dry = time.time(), bool(s["dry_run"])
    msgs, who, last, conv = th["msgs"], th.get("who") or "", th["msgs"][-1], _conv(key)

    def settled(**kw):      # 片づいた：前の未対応も閉じる
        with store.db() as d:
            d.execute("UPDATE dm_items SET done=1 WHERE conv=? AND done=0", (key,))
        _save(key, last_key=last["key"], last_at=now, who=who, **kw)
    if GROUP_RE.fullmatch(str(key)):
        settled()
        return False
    before, _ = _replied(key)
    with store.db() as d:
        sent = {r["key"] for r in d.execute("SELECT key FROM dm_sent WHERE conv=?", (key,))}
        hour = [r["at"] for r in d.execute("SELECT at FROM replied WHERE at>=? AND dry=0", (now - 3600,))]
        times = [r["at"] for r in d.execute("SELECT at FROM replied WHERE conv=? AND dry=0", (key,))]
        done = d.execute("SELECT 1 FROM replied WHERE conv=? AND msg_hash=? AND dry=0", (key, last["key"])).fetchone()
    if done and not last["mine"]:      # 送れたか分からないまま止まった分：もう一度は送らない
        counts["handoff"] += _handoff(key, last, who, "返事を送る途中で止まりました")
        settled()
        return False
    first = not any(m["mine"] for m in msgs)
    n = next((i for i, m in enumerate(reversed(msgs)) if m["mine"]), len(msgs))
    texts = [m["text"] for m in msgs[len(msgs) - n:] if m["kind"] == "text" and m["text"]]
    picks = [logic.pick_rule(rs, t, first) for t in [*texts, "\n".join(texts)]] if texts else [None]
    rule = next((r for r in picks if r and r["kind"] == "handoff"), picks[-1])
    act, why = plan_auto(th, conv, now=now, sent=sent, fresh_since=fresh_since, times=times, full=not logic.can_reply(hour, now, int(s["max_replies_hour"])),
                         waiting_item=key in _waiting_items(), rule=rule)
    if act == "later":      # しるしを空にして、次の回にまた開く
        counts["again"] += 1
        return False
    if act == "none":
        settled()
        return False
    if act == "stop":
        settled(owner="stopped", until=None)
        store.log("info", "dm", f"会話 {tag(key)}：止めてほしいと連絡があったので、もう自動では返しません")
        return False
    if act == "item":
        settled()
        counts["items"] += _item(key, {**last, "key": "auto:" + last["key"]}, who, why)
        return False
    if act == "write":
        price = "price" if any(PRICE_RE.search(logic.norm(t)) for t in texts) else ""
        act, text, why = _write(s, th, rule, who, solo=True)
        if act == "item" and why.startswith("AI は"):      # 宣伝・あいさつだけ
            settled()
            return False
        if why == ai.HANDOFF_WHY:      # 返金・苦情など、人が答えたほうがよいと AI が言った
            act = "again" if said_trouble(msgs) else price or "trouble"
        elif act != "reply":
            act = price or "ask"
    if act == "again":
        settled()
        counts["handoff"] += _handoff(key, last, who, "Discord へ案内したあとも、お金・トラブルの話が続いています")
        return False
    if act != "reply":
        text = auto_text(act, rs)
    if now - (_at(last) or now) > OLD_SEC:
        text = AUTO_LATE + text
    if not before:
        text = text.rstrip() + "\n\n" + AUTO_NOTE

    def claim():
        cur = store.get_all()
        ok = not cur["paused"] and not cur["dry_run"] and cur["dm_full_auto"] and (manual or cur["dm_enabled"]) and (_conv(key).get("owner") or "auto") != "stopped"
        return ok and _claim(key, last, rule, who)
    try:
        new = b.send(text, last["key"], dry, before_send=claim)
    except Changed:      # 送る直前に会話が進んだ：次の回に読み直す
        counts["again"] += 1
        return False
    except Unsure:
        counts["replied"] += 1
        counts["handoff"] += _handoff(key, last, who, "返事を送りましたが、届いたか確かめられませんでした", rule["id"] if rule else None)
        settled(owner="auto", until=None)
        return True
    counts["replied"] += 1
    if dry:
        store.log("info", "dm", f"会話 {tag(key)}：返信を下書きしました（送っていません）")
        return False
    with store.db() as d:
        d.execute("INSERT OR IGNORE INTO dm_sent(conv, key, at) VALUES(?,?,?)", (key, new, time.time()))
    settled(owner="auto", until=None)
    store.log("info", "dm", f"会話 {tag(key)}：" + ("お金・トラブルの話なので、Discord のチケットへ案内しました" if act == "trouble" else "返信しました"))
    control.stop.wait(random.uniform(20, 60))   # 続けて返さない
    return True


def _handle(b, s, rs, key, th, counts, *, look, manual, fresh_since) -> bool:
    """読んだ会話を、決まりに沿って片づける。look＝見るだけ（返さない）。戻り値は、返事を送ったか（下書きは数えない）。"""
    if s.get("dm_full_auto"):
        return _handle_auto(b, s, rs, key, th, counts, manual=manual, fresh_since=fresh_since)
    now, dry = time.time(), bool(s["dry_run"])
    msgs, who = th["msgs"], th.get("who") or ""
    last, conv = msgs[-1], _conv(key)
    if GROUP_RE.fullmatch(str(key)):
        if not last["mine"]:
            counts["items"] += _item(key, last, who, "グループの会話")
        _save(key, last_key=last["key"], last_at=now, who=who)
        return False
    before, last_reply = _replied(key)
    with store.db() as d:
        sent = {r["key"] for r in d.execute("SELECT key FROM dm_sent WHERE conv=?", (key,))}
        times = [r["at"] for r in d.execute("SELECT at FROM replied WHERE at>=? AND dry=0", (now - 3600,))]
        done = d.execute("SELECT 1 FROM replied WHERE conv=? AND msg_hash=? AND dry=0", (key, last["key"])).fetchone()
    in_items, in_handoffs = _seen(key, last["key"])
    if done and not last["mine"] and not in_handoffs:      # 返す権利を取ったあとで止まった分：送れたか分からないので、もう一度は送らず、人に渡す
        counts["handoff"] += _handoff(key, last, who, "返事を送る途中で止まりました")
        _save(key, last_key=last["key"], last_at=now, who=who, owner="handoff", until=None)
        return False
    pend, first = waiting(msgs, conv, now), not any(m["mine"] for m in msgs)
    texts = [m["text"] for m in pend if m["kind"] == "text" and m["text"]]
    picks = [logic.pick_rule(rs, t, first) for t in [*texts, "\n".join(texts)]] if texts else [None]
    rule = next((r for r in picks if r and r["kind"] == "handoff"), picks[-1])
    known = {"now": now, "sent": sent, "replied_before": before}
    may = {**known, "fresh_since": fresh_since, "cooling": logic.in_cooldown(last_reply, now, float(s["reply_cooldown_hours"])),
           "full": not logic.can_reply(times, now, int(s["max_replies_hour"]))}
    act, why = decide(th, conv, rule=rule, seen=in_items or in_handoffs, **may)
    text, owner, base = "", {}, conv.get("owner") or "auto"
    # 人の返事があれば、返す・返さないに関係なく、しばらく入らない（人の会話なら、いちばん新しい返事から数え直す。短くはしない）
    hand = by_hand(th, conv, **known)
    if hand and base == "human":
        owner = {"owner": "human", "until": max(float(conv.get("until") or 0), (_at(hand[-1]) or now) + HUMAN_SEC, now + HUMAN_SEC if owner_of(conv, now)[0] == "auto" else 0)}
    elif base == "auto" and (hand or look and before and not conv.get("last_key") and any(m["mine"] and (_at(m) or 0) > last_reply + 600 for m in msgs)):
        owner = {"owner": "human", "until": now + HUMAN_SEC}
    if look and act in ("reply", "human"):      # はじめの 1 回：返事待ちは未対応へ
        act, why = ("none", "") if last["mine"] else ("item", "自動返信を（また）始める前から待っていたメッセージ")
    # 返事を送る間ぎわに、入れちがいで来た文（最後は自分の返事なので、ここで拾わないと残らない）
    late = [m for m in after_seen(msgs, conv) if not m["mine"]] if act == "none" and last["key"] in sent and any(m["key"] == conv.get("last_key") for m in msgs) else []
    if late:
        m = next(filter(is_trouble, late), None)
        if m and base == "auto":
            owner = {"owner": "handoff", "until": None}
        counts["handoff" if m else "items"] += _handoff(key, m, who, "お金・トラブル・注文のことのようです") if m else _item(key, late[-1], who, "返事と入れちがいに来たメッセージ")
    if act == "reply":
        act, text, why = _write(s, th, rule, who)
    elif act == "handoff" and rule and rule["kind"] == "handoff" and (rule["reply"] or "").strip() and not before and not look and hold(th, conv, **may)[0] == "reply":
        text = logic.render_reply(rule["reply"], who)      # 「担当が確かめます」など、要対応のときの決まった文
    # 要対応の一覧には、最後の文だけでなく、わけになった文も見せる
    hit = next((m for m in pend if is_trouble(m) or (logic.pick_rule(rs, m["text"], first) or {"kind": ""})["kind"] == "handoff"), last)
    shown = last if hit is last else {**last, "text": hit["text"][:120] + " ／ " + (last["text"] or "（文字なし）")}
    if act == "stop":
        owner = {"owner": "stopped", "until": None}
        store.log("info", "dm", f"会話 {tag(key)}：止めてほしいと連絡があったので、もう自動では返しません")
        if pend and (hit is not last or is_trouble(last)):      # 停止といっしょに来た、ほかの用件も残す
            counts["handoff"] += _handoff(key, shown, who, "お金・トラブル・注文のことのようです")
        elif not last["mine"] and not wants_stop(last["text"]):
            counts["items"] += _item(key, last, who, "自動返信を止めた相手から")
    elif act == "human":
        if not last["mine"]:
            counts["items"] += _item(key, last, who, why)
    elif act == "handoff":
        if base == "auto":
            owner = {"owner": "handoff", "until": None}
        counts["handoff"] += _handoff(key, shown, who, why, rule["id"] if rule else None)
    elif act == "item":
        counts["items"] += _item(key, last, who, why)
    if text:
        if not before:
            text = text.rstrip() + "\n\n" + AUTO_NOTE

        def claim():
            cur = store.get_all()
            ok = not cur["paused"] and not cur["dry_run"] and (manual or cur["dm_enabled"]) and (_conv(key).get("owner") or "auto") == (conv.get("owner") or "auto")
            return ok and _claim(key, last, rule, who)
        try:
            new = b.send(text, last["key"], dry, before_send=claim)
            if dry:
                store.log("info", "dm", f"会話 {tag(key)}：返信を下書きしました（送っていません）")
            else:
                with store.db() as d:
                    d.execute("INSERT OR IGNORE INTO dm_sent(conv, key, at) VALUES(?,?,?)", (key, new, time.time()))
                store.log("info", "dm", f"会話 {tag(key)}：{'返信しました' if act == 'reply' else '要対応の決まった文を送りました'}")
            counts["replied"] += 1
        except Changed:      # 送る直前に会話が進んだ：今回は何もせず、次の回に読み直す
            counts["again"] += 1
            return False
        except Unsure:
            counts["replied"] += 1
            counts["handoff"] += _handoff(key, last, who, "返事を送りましたが、届いたか確かめられませんでした", rule["id"] if rule else None)
            owner = {"owner": "handoff", "until": None}
    # 自分の返事ではなく、返した相手の文までを「見た」とする（送る間ぎわに入った文も、次の回に見る）。下書きの返事は、見たことにしない
    _save(key, last_at=now, who=who, **owner, **({} if act == "reply" and dry else {"last_key": last["key"]}))
    if text and not dry:
        control.stop.wait(random.uniform(20, 60))   # 続けて返さない
    return bool(text) and not dry


# ---------------------------------------------------------------- 1 回の確認
class _Stop(Exception):
    """途中で切り上げる。"""


def _first_seen(keys, new) -> dict:
    """リクエストを初めて見た時刻 {会話の短い番号: 時刻}（0＝いつのものか分からない＝古い扱い）。一覧は新しい順なので、
    もう知っている物より下から出てきた物は、前からあった物とみる。一覧から消えた分は忘れる。"""
    old = (store.get("status") or {}).get("dm_req_seen")
    out, below = {}, old is None      # はじめて見る一覧は、全部いつのものか分からない
    for k in map(tag, keys):
        below = below or k in old
        out[k] = old[k] if old and k in old else 0 if below else new
    store.update_status(dm_req_seen=out)
    return out


def _chats(b, s, rs, rows, same, mark, st, counts, point, **kw):
    """一覧のうち、動きのあった会話（最後の文が変わった・未読のしるしがある）を、上から順に片づける。"""
    now = time.time()
    unread = {k: t for k, t in (st.get("dm_unread") or {}).items() if now - t < UNREAD_SEC}      # しるしだけを理由に開いた時刻
    todo = [r for r in rows if not same(r) or r["unread"] and tag(r["key"]) not in unread and not _seen(r["key"], "open:" + r["sig"])[0]]
    if not todo:
        if st.get("dm_more"):
            store.update_status(dm_more=False)
        return
    store.update_status(dm_more=True)      # 途中で切り上げたら、残ったままになる
    fails, bad = dict(st.get("dm_open_fails") or {}), []

    def settle() -> bool:
        """読めなかった会話の始末。ほかの会話は読めた回か、同じ会話が 3 回目なら、人に渡す。全部片づいたら True。"""
        left = 0
        for r in bad:
            k = tag(r["key"])
            fails[k] = fails.get(k, 0) + 1
            if counts["opened"] or fails[k] >= OPEN_FAIL_STOP:
                fails.pop(k)
                counts["items"] += _item(r["key"], {"key": "open:" + r["sig"], "text": ""}, _conv(r["key"]).get("who"), "開けなかった会話")
                _save(r["key"], sig=r["sig"] + mark)
            else:
                left += 1
        store.update_status(dm_open_fails=dict(list(fails.items())[-50:]))
        return not left
    try:
        for i, r in enumerate(todo):
            point()
            if i:
                b.open_inbox()
            if same(r):
                unread[tag(r["key"])] = time.time()
                store.update_status(dm_unread=unread)
            try:
                th = b.open_chat(r["key"])
            except Exception as e:  # noqa: BLE001
                if isinstance(e, (Blocked, AccountLocked, BrowserMissing)) or isinstance(e, NotLoggedIn) and not isinstance(e, LayoutChanged):
                    raise
                counts["open_fail"] += 1
                bad.append(r)
                store.log("warn", "dm", f"会話 {tag(r['key'])} を開けませんでした（{type(e).__name__}）")
                if not counts["opened"] and len(bad) >= OPEN_FAIL_STOP:
                    if isinstance(e, LayoutChanged):
                        raise
                    raise RuntimeError(f"会話を開けないのが {len(bad)} 回続きました") from e
                continue
            counts["opened"] += 1
            fails.pop(tag(r["key"]), None)
            again = counts["again"]
            replied = _handle(b, s, rs, r["key"], th, counts, **kw)
            # 返した会話・読み直す会話は、しるしを空にして次の回に必ず 1 回開く（すぐあとに同じ文が来ても、一覧の見た目は変わらないため）
            _save(r["key"], sig="" if replied or counts["again"] > again else r["sig"] + mark)
    except (_Stop, Canceled):
        settle()
        raise
    store.update_status(dm_more=not settle())


def run(s, manual=False, yield_to_post=None) -> dict:
    """DM を確認する。戻り値は件数（yielded＝予約投稿などにゆずって切り上げた・look＝見るだけだった）。全体の故障は例外で出る。"""
    started = time.time()
    rs, dry = rules(), bool(s["dry_run"])
    st = store.get("status") or {}
    last_ok = float(health.get("dm")["last_ok"] or 0)
    auto = bool(s.get("dm_full_auto"))
    look = not auto and (started - last_ok > LOOK_ONLY_SEC or not st.get("dm_look_done"))      # 全自動は、古さを文ごとに見るので、見るだけの回は要らない
    left = _waiting_items() if auto else set()
    counts = {"chats": 0, "opened": 0, "replied": 0, "handoff": 0, "items": 0, "requests": 0, "accepted": 0, "again": 0, "open_fail": 0, "yielded": False, "look": look}
    if look:
        store.update_status(dm_look_done=False, dm_req_seen=None)
    fresh = not look and started - last_ok < OLD_SEC

    def point():
        control.beat("dm")
        if control.interrupted() or (yield_to_post and yield_to_post()):
            counts["yielded"] = True
            raise _Stop()
        if time.time() - started > RUN_MAX_SEC:
            counts["yielded"] = True
            raise _Stop()
    try:
        with DMPage() as b:
            state = b.open_inbox()
            if state == "pin":
                store.update_status(chat_unlocked=False)
                health.stop("dm", PIN_WHY)
                counts["pin"] = True
                return counts
            store.update_status(chat_unlocked=True, logged_in=True, login_checked=time.time())
            health.ok("x")
            mark = "#dry" if dry else ""      # 下書きのあいだに見た会話は、本番にしたらもう一度見る

            def same(r):
                return r["key"] not in left and _conv(r["key"]).get("sig") == r["sig"] + mark
            # しるしが前と同じ会話に着くまで読む。前の回に開き残しがあれば（dm_more）、上のほうが片づいていても、その下まで読む
            rows = b.rows(SCAN_MAX if st.get("dm_more") or left else int(s["dm_scan_limit"]), SCAN_MAX, same) if state == "ok" else []
            counts["chats"] = len(rows)
            if len(rows) >= SCAN_MAX and not same(rows[-1]) and started - float(st.get("dm_unseen_at") or 0) >= 86400:
                store.update_status(dm_unseen_at=started)
                store.log("warn", "handoff", f"見きれていない会話があります（新しい動きが {SCAN_MAX} 件より多く、その下は見ていません。X のアプリで確かめてください）")
            _chats(b, s, rs, rows, same, mark, st, counts, point, look=look, manual=manual, fresh_since=last_ok if fresh else None)
            if look:
                store.update_status(dm_look_done=True)
            if s.get("dm_accept_requests", True):
                point()
                state = b.open_inbox(requests=True)
                if state == "ok":
                    keys = b.request_keys()
                    counts["requests"] = len(keys)
                    seen = _first_seen(keys, started if fresh else 0)
                    for i, key in enumerate(keys[:0 if dry or look else REQUESTS_MAX]):
                        point()
                        if i:
                            b.open_inbox(requests=True)
                        th = b.accept(key)
                        counts["accepted"] += 1
                        at = seen[tag(key)]
                        _handle(b, s, rs, key, th, counts, look=False, manual=manual, fresh_since=at if time.time() - at < OLD_SEC else None)
                elif state == "empty":
                    _first_seen([], 0)
            elif st.get("dm_req_seen") is not None:
                store.update_status(dm_req_seen=None)      # 見ていない間に来た分は、いつのものか分からない
    except _Stop:
        pass
    except Canceled:      # 送る直前に、止められた・下書きにされた
        counts["yielded"] = True
    health.ok("dm")
    store.update_status(last_dm_check=time.time(), last_dm_secs=int(time.time() - started), dm_checked=counts["chats"], dm_replied=counts["replied"],
                        dm_requests=counts["requests"], dm_accepted=counts["accepted"], dm_handoff=counts["handoff"], dm_blocks=0, dm_fail_streak=0)
    if counts["items"]:
        store.log("warn", "handoff", f"未対応の DM が {counts['items']} 件増えました（自動では返していません。Discord の「🐦 X自動化」の要対応の一覧で見られます）")
    if counts["replied"] or counts["accepted"]:
        store.log("info", "dm", "DM を確認しました：" + summary(counts, dry))
    return counts


def summary(c, dry=False) -> str:
    out = f"会話 {c['chats']}件（新しい動き {c['opened']}件）・{'下書き' if dry else '返信'} {c['replied']}件・要対応 {c['handoff']}件・未対応 {c['items']}件"
    if c["requests"]:
        out += f"・リクエスト {c['requests']}件（許可 {c['accepted']}件）"
    if c["look"]:
        out += "。はじめ（久しぶり）の確認なので、見るだけにしました"
    return out + ("。途中で切り上げました（続きは次の回）" if c["yielded"] else "")


def _fail(e) -> str:
    """失敗を門に直す。戻り値はオーナーが読むわけ。"""
    why = str(e).splitlines()[0][:200] if str(e) else type(e).__name__
    if isinstance(e, NotLoggedIn) and not isinstance(e, LayoutChanged):
        store.update_status(logged_in=False, login_checked=time.time())
    if isinstance(e, Blocked):      # チャットだけが断られることがある。投稿は止めず、DM だけ長く休む
        n = int((store.get("status") or {}).get("dm_blocks") or 0) + 1
        store.update_status(dm_blocks=n)
        if n > len(BLOCK_REST):
            health.stop("dm", f"X にチャットの画面を {n} 回続けて断られました。「1 回だけ確かめる」を押すまで開きません")
        else:
            health.fail("dm", "X にチャットの画面を断られました", rest_sec=BLOCK_REST[n - 1])
    elif not health.close_for(e, "dm"):
        n = int((store.get("status") or {}).get("dm_fail_streak") or 0) + 1
        store.update_status(dm_fail_streak=n)
        if n >= 3:
            health.fail("dm", f"{n} 回続けて失敗しました：{why}", rest_sec=min(6 * 3600, 3600 * 2 ** (n - 3)))
        else:
            store.log("warn", "dm", f"DM の確認でつまずきました（{why}）。間をあけて、また確かめます")
    return why


def tick(s) -> None:
    """間隔が来ていたら、自動の確認を 1 回。"""
    if not s["dm_enabled"]:
        if health.get("dm")["state"] != "off":
            health.off("dm")
        return
    if time.time() < float((s.get("status") or {}).get("dm_next") or 0) or not health.allowed("dm"):
        return
    base = max(5, int(s["dm_interval_min"])) * 60
    store.update_status(dm_next=time.time() + base)      # 先に進める（途中で止まっても、すぐくり返さない）
    try:
        c = run(s, yield_to_post=posting.post_waiting)
        store.update_status(dm_next=time.time() + (120 if c["yielded"] else base + random.uniform(0, 120)))
    except Exception as e:  # noqa: BLE001
        _fail(e)


def command(s) -> tuple:
    """手動の確認（「今すぐ DM を確認」・「1 回だけ確かめる」）。門は、自動のときと同じものを通る。"""
    if not health.allowed("dm"):
        h = health.get("x") if health.get("x")["state"] in ("rest", "stopped") else health.get("dm")
        return "failed", 0, f"いまは休んでいます：{h['why']}" + (f"（{health.when(h['next_at'])}にまた確かめます）" if h["next_at"] else "")
    try:
        c = run(s, manual=True, yield_to_post=posting.post_waiting)
    except Exception as e:  # noqa: BLE001
        return "failed", 0, _fail(e)
    if c.get("pin"):
        return "failed", 0, PIN_WHY
    return ("ok" if c["opened"] or c["requests"] else "empty"), c["opened"], summary(c, bool(s["dry_run"]))
