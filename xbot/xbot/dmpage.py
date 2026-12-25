"""チャット（/i/chat）の画面の操作。投稿と同じブラウザ・同じログインの上で動く（別のブラウザや別の端末は使わない）。

ここは読む・押すだけ。返すかどうかの決まりは dm.py にある。
「その他のリクエスト」は開かない（開いたブラウザが X のどのページからも断られるようになり、投稿まで止まるため。X のアプリで見る）。"""
import hashlib
import re
import time
from datetime import datetime, timedelta

from .browser import CHAT, ROOTS_JS, Browser, Canceled, LayoutChanged, Unsure, _swap, human_pause

ROW, REQ = "dm-conversation-item-", "dm-message-request-item-"
PIN = '[data-testid="pin-code-input-container"]'
COMPOSER = '[data-testid="dm-composer-textarea"]'
SEND = '[data-testid="dm-composer-send-button"]'
ACCEPT = '[data-testid="dm-message-request-accept-button"]'
LAST = 12            # 会話の終わりから、何通を見るか
OLDER = 3            # 前の文を読むために、何回まで上へ送るか
EMPTY_WORDS = re.compile(r"(メッセージ|チャット|会話|リクエスト)(は|が)?(まだ)?(ありません|ない)|まだ(メッセージ|チャット)|受信トレイは空|ようこそ|No messages|No requests|Welcome to your inbox|Nothing to see", re.I)
# 「3分」「昨日」「12:34」など、時間がたつだけで変わる表示。一覧が変わったかを見るときは除く
AGO = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?!\d)|(?<!\d)\d+\s*(?:秒|分|時間|日|週間?|か月|ヶ月|年|s|m|h|d|w|mo|y)(?:前)?(?![A-Za-z0-9])|(?:\d{4}年)?\d{1,2}月\d{1,2}日|\d{4}/\d{1,2}/\d{1,2}|昨日|今日|たった今|now|Yesterday|[月火水木金土日]曜日?", re.I)


class Changed(Exception):
    """送る直前に見直したら、会話が進んでいた（相手の新しい文か、人の返事）。送っていない。"""


class Thread(dict):
    """開いた会話：msgs＝古い順の [{key, kind(text/other), mine, text, at}]・who＝相手・start＝会話の最初から見えているか。"""


def chat_pin_visible(page) -> bool:
    try:
        el = page.query_selector(PIN)
        return bool(el and el.is_visible())
    except Exception:  # noqa: BLE001
        return False


def row_sig(text: str) -> str:
    """一覧の 1 行の「最後の文」のしるし。時間の表示だけが変わっても、同じになる。中身は残さない（ハッシュだけ）。"""
    t = " ".join(AGO.sub(" ", text or "").split())
    return hashlib.sha256(t.encode()).hexdigest()[:20]


def _flat(text: str) -> str:
    return re.sub(r"[\s\ufe0e\ufe0f]+", "", text or "")      # 空白と、絵文字の見た目の印は比べない


def _shown(sent: str, seen: str) -> bool:
    """送った文が、そのまま出ているか。リンクは短く書きかえて出る（https:// が消える・長い分は省かれる）ので、リンクの所は中身を比べない。"""
    parts = [re.escape(_flat(x)) for x in re.split(r"https?://[^\s]+", sent or "")]
    return re.fullmatch(r"\S{1,300}?".join(parts), _flat(seen)) is not None


# 会話の中身を上から順に読む。文字のメッセージと、文字でない物（画像・動画・音声・スタンプ・投稿の共有など）を、同じ並びにそろえる
READ_JS = "() => {" + ROOTS_JS + """
  const rs = roots(), pick = s => { for (const r of rs) for (const e of r.querySelectorAll(s)) if (e.getBoundingClientRect().width > 0) return e; return null; };
  // いまの作り（12/25 に確かめた形）：1 行ずつに番号・送信か受信か・時刻があり、間に日付の行が入る。画面の外の行は消える
  const walk = e => [...e.childNodes].map(c => c.nodeType === 3 ? c.data : c.tagName === 'BR' ? '\\n' : c.tagName === 'IMG' ? c.alt || '' : c.nodeType === 1 ? (getComputedStyle(c).display === 'block' ? '\\n' : '') + walk(c) : '').join('');
  const plain = e => (e.querySelector('img[alt]') ? walk(e) : e.innerText || '').trim();      // 絵文字は画像で出る（innerText には入らない）
  const line = pick('[data-dm-message-row]');
  if (line) {
    const area = line.closest('[data-testid=dm-message-list]') || line.getRootNode(), y = e => e.getBoundingClientRect().top;
    const emo = /^(?=.*\\p{Extended_Pictographic})[\\p{Extended_Pictographic}\\p{Emoji_Modifier}\\p{Regional_Indicator}\\u200d\\ufe0f\\s]+$/u;      // 絵文字だけの文は、番号の無い文字で入ることもある
    const items = [...area.querySelectorAll('[data-dm-item-key]')].filter(e => e.getBoundingClientRect().height > 0).sort((a, b) => y(a) - y(b)), out = [];
    let day = '', start = false;
    for (const it of items) {
      const k = it.getAttribute('data-dm-item-key') || '', row = it.querySelector('[data-dm-message-row]');
      if (!row) { if (k.startsWith('dateBoundary')) day = (it.innerText || '').trim(); else if (k === 'ConversationHeader') start = true; continue; }
      const id = row.getAttribute('data-dm-message-row'), all = [...row.querySelectorAll('[data-testid^="message-text-"]')];
      const own = all.find(e => e.getAttribute('data-testid') === 'message-text-' + id) || all[all.length - 1];      // 引用された前の文ではなく、この行の文
      const text = own ? plain(own) : '', col = (row.querySelector('[data-message-content-column]') || row).getAttribute('data-message-content-column');
      const r = ((own || row.querySelector('[data-message-content]') || row)).getBoundingClientRect(), a = area.getBoundingClientRect ? area.getBoundingClientRect() : document.body.getBoundingClientRect();
      const clock = row.querySelector('[id$="-time"]');
      const m = {mine: col ? col === 'sent' : (r.left - a.left) > (a.right - r.right), at: null, day, clock: clock ? (clock.textContent || '').trim() : '', sent: row.getAttribute('data-send-status')};
      const media = [...row.querySelectorAll('img, video, audio, [data-testid*="attachment"], [data-testid*="media"], [data-testid*="voice"], [data-testid*="sticker"], [data-testid*="card"]')]
        .some(e => { const b = e.getBoundingClientRect(); return b.width >= 60 && b.height >= 28 && !all.some(t => t.contains(e) || e.contains(t)) && !e.closest('[data-testid*="vatar"]'); });
      if (media || !text) out.push({...m, key: 'o:' + id, kind: 'other', text: '', media, emoji: !media && (!!row.querySelector('[data-message-content] img') || emo.test((row.querySelector('[data-message-content] [id$="-content"]') || {}).textContent || ''))});      // 画像・スタンプ・絵文字だけの文・消された文
      if (text) out.push({...m, key: id, kind: 'text', text});
    }
    return {found: true, rows: true, top: start, msgs: out};
  }
  const list = pick('[data-testid=dm-message-list]'), first = pick('[data-testid^="message-text-"]');
  if (!list && !first) return {found: false, msgs: [], top: true};
  const home = first && first.getRootNode(), root = list || (home === document ? document.body : home), lr = (list || document.body).getBoundingClientRect();
  const box = e => e.getBoundingClientRect(), mine = r => (r.left - lr.left) > (lr.right - r.right);
  const texts = [...root.querySelectorAll('[data-testid^="message-text-"]')];
  const inText = e => texts.some(t => t.contains(e) || e.contains(t));
  const out = texts.map(e => ({key: e.getAttribute('data-testid').slice(13), kind: 'text', text: (e.innerText || '').trim(), r: box(e), e}));
  const other = [...root.querySelectorAll('img, video, audio, [data-testid*="attachment"], [data-testid*="media"], [data-testid*="voice"], [data-testid*="sticker"], [data-testid*="card"]')]
    .filter(e => { const r = box(e); return r.width >= 60 && r.height >= 28 && !inText(e) && !e.closest('[data-testid*="vatar"]') && !e.closest('[data-testid*="composer"]'); });
  for (const e of other) if (!other.some(o => o !== e && o.contains(e)))
    out.push({key: 'o:' + (e.getAttribute('data-testid') || e.getAttribute('src') || e.tagName).slice(-60), kind: 'other', text: '', r: box(e), e});
  const when = e => { for (let p = e, i = 0; p && i < 6 && p !== root; p = p.parentElement, i++) { const t = p.querySelector('time[datetime]'); if (t && p.querySelectorAll('[data-testid^="message-text-"]').length <= 1) return t.getAttribute('datetime'); } return null; };
  out.sort((a, b) => a.r.top - b.r.top);
  // 文字でない物の番号：前の文字メッセージの番号と、そこから何番目か（無ければ次の文字メッセージから逆に。どちらも無ければ上から何番目か）
  const text = out.map(m => m.kind === 'text');
  out.forEach((m, i) => { if (text[i]) return; const a = text.lastIndexOf(true, i), z = text.indexOf(true, i);
    m.key = a >= 0 ? 'o:' + out[a].key + ':' + (i - a) : z >= 0 ? 'o:' + out[z].key + ':-' + (z - i) : m.key + ':' + (i + 1); });
  return {found: true, top: !list || list.scrollTop <= 2 || list.scrollHeight <= list.clientHeight + 4,
          msgs: out.map(m => ({key: m.key, kind: m.kind, text: m.text, mine: mine(m.r), at: when(m.e)}))};
}"""


# 会話の中を動かす：up＝一番上へ（前の文が読みこまれる）・down＝一番下へ
THREAD_JS = "where => {" + ROOTS_JS + """
  for (const r of roots()) for (const e of r.querySelectorAll('[data-testid=dm-message-scroller]')) if (e.getBoundingClientRect().width > 0) e.scrollTop = where === 'up' ? 0 : e.scrollHeight; }"""

MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
WEEK = {**{d: i for i, d in enumerate("mon tue wed thu fri sat sun".split())}, **{d: i for i, d in enumerate("月火水木金土日")}}
CLOCK = re.compile(r"(午前|午後)?\s*(\d{1,2}):(\d{2})\s*([ap]\.?m)?", re.I)


def _clock(text):
    m = CLOCK.search(text or "")
    if not m:
        return None
    h, half = int(m[2]), (m[1] or m[4] or "").lower().replace(".", "")
    if half:
        h = h % 12 + (12 if half in ("午後", "pm") else 0)
    return (h, int(m[3])) if h < 24 and int(m[3]) < 60 else None


def _day(text, now: datetime):
    """日付の行（"Yesterday 10:43"・"Sunday 12:27"・"Sun, Nov 22 at 15:08"・「11月22日(日) 15:08」・時刻だけ＝今日）を日にちに。読めなければ None。"""
    t = CLOCK.sub(" ", text or "").strip().lower()
    today = now.date()
    if not text or not _clock(text):
        return None
    if not t or re.fullmatch(r"(today|今日)( at)?", t):
        return today
    if re.match(r"yesterday|昨日", t):
        return today - timedelta(days=1)
    try:
        year = re.search(r"\b(20\d{2})\b|(20\d{2})年", t)
        m = re.search(r"\b(" + "|".join(MONTHS) + r")[a-z]*\.?\s+(\d{1,2})\b", t)
        md = (MONTHS[m[1]], int(m[2])) if m else None
        if not md and (m := re.search(r"(\d{1,2})月(\d{1,2})日", t) or re.search(r"(?<!\d)(?:20\d{2}/)?(\d{1,2})/(\d{1,2})(?!\d)", t)):
            md = (int(m[1]), int(m[2]))
        if md:
            y = int(next(filter(None, year.groups()))) if year else today.year
            day = today.replace(year=y, month=1, day=1).replace(month=md[0], day=md[1])
            return day if year or day <= today else day.replace(year=y - 1)
    except ValueError:
        return None
    m = re.match(r"(mon|tue|wed|thu|fri|sat|sun)[a-z]*( at)?$|([月火水木金土日])曜日?$", t)
    if m:
        return today - timedelta(days=(today.weekday() - WEEK[m[1] or m[3]]) % 7 or 7)
    return None


def stamp(msgs, now=None) -> list:
    """それぞれの文に、来た時刻 at（ISO）を付ける。画面には分までしか出ないので、その分の終わり（:59）とみる＝見落とすより、新しいとみる。
    日付の行（day）が上に見えていない文は、分からないまま（None）。"""
    now = now or datetime.fromtimestamp(time.time())
    head, day, last = "", None, None
    for m in msgs:
        if "clock" not in m:      # 時刻がそのまま入っている作り
            continue
        if (m["day"] or head) != head:
            head = m["day"]
            day, last = _day(head, now), _clock(head)
        m["day"], m["at"], hm = head, None, _clock(m["clock"])
        if not day or not hm:
            continue
        if last and hm < last:      # 日付の行のあとで、日をまたいだ
            day += timedelta(days=1)
        last = hm
        at = datetime(day.year, day.month, day.day, *hm, 59)
        if at <= now + timedelta(minutes=2):
            m["at"] = at.astimezone().isoformat()
    return msgs


# 会話の一覧を動かす：top＝一番上へ・next＝見えている最後の会話を上端へ（画面の外を消す一覧でも、間が抜けない）
SCROLL_JS = """(els, where) => { const y = e => e.getBoundingClientRect().top, s = [...els].sort((a, b) => y(a) - y(b));
  if (where === 'next') { if (s.length) s[s.length - 1].scrollIntoView({block: 'start', behavior: 'instant'}); }
  else for (let p = s[0]; p; p = p.parentElement || p.getRootNode().host) p.scrollTop = 0; }"""
# 画面に見えている文（影の部品の中も）
TEXT_JS = "() => {" + ROOTS_JS + """
  return roots().flatMap(r => r === document ? [document.body] : [...r.children]).filter(e => e && !['STYLE', 'SCRIPT'].includes(e.tagName)).map(e => e.innerText || '').join('\\n'); }"""


class DMPage(Browser):
    # ---------------------------------------------------------------- 一覧
    def open_inbox(self, requests=False, wait=25) -> str:
        """会話の一覧（requests=True ならリクエスト）を開く。"ok"（ある）・"empty"（無い）・"pin"（暗証番号が要る）。
        どれとも言えないときは例外（読めていないのに「0 件」と言わない）。"""
        self.goto(CHAT + ("/requests" if requests else ""))
        self.check()
        sel = f'[data-testid^="{REQ if requests else ROW}"]'
        for i in range(wait):
            if chat_pin_visible(self.page):
                return "pin"
            if self.page.locator(sel).count():
                time.sleep(1.5)
                return "ok"
            if i >= 5 and EMPTY_WORDS.search(self.page.evaluate(TEXT_JS)):
                return "empty"
            time.sleep(1)
        self.check()
        self.shot("dm-layout")
        raise LayoutChanged("チャットの一覧を読めませんでした（X が画面の作りを変えたようです）。ボットの直しが要ります")

    def rows(self, limit, most=0, until=None) -> list:
        """一覧の会話：[{key, sig, unread}]（上＝新しい順）。見えている分しか作られないので、足りなければ下へ送って読む。
        limit 件読んだあとは、一番下の行が until(行) に当てはまるか、most 件か、終わりに着くまで続ける。"""
        loc, out, idle = self.page.locator(f'[data-testid^="{ROW}"]'), {}, 0
        most = max(limit, most if until else 0)
        for _ in range(60):
            got = loc.evaluate_all("""els => els.map(e => ({id: e.getAttribute('data-testid'), text: e.innerText || '', y: e.getBoundingClientRect().top,
                unread: !!e.querySelector('[data-testid*="unread"]') || /未読|unread/i.test((e.getAttribute('aria-label') || '') + (e.getAttribute('aria-description') || ''))}))""")
            before = len(out)
            for r in sorted(got, key=lambda r: r["y"]):
                k = r["id"][len(ROW):]
                out.setdefault(k, {"key": k, "sig": row_sig(r["text"]), "unread": bool(r["unread"])})
            idle = idle + 1 if len(out) == before else 0      # 続きの読みこみが遅いことがあるので、1 回は待ち直す
            if len(out) >= most or idle == 2 or (len(out) >= limit and until and until(list(out.values())[-1])):
                break
            loc.evaluate_all(SCROLL_JS, "next")
            time.sleep(1.5)
        loc.evaluate_all(SCROLL_JS, "top")
        time.sleep(1)
        return list(out.values())[:most]

    def request_keys(self) -> list:
        return [t[len(REQ):] for t in self.page.locator(f'[data-testid^="{REQ}"]').evaluate_all("els => els.map(e => e.getAttribute('data-testid'))")]

    # ---------------------------------------------------------------- 会話
    def open_chat(self, key) -> Thread:
        """会話を開いて読む。一覧を開いてから呼ぶ。"""
        item, rows = self.page.locator(f'[data-testid="{ROW}{key}"]'), self.page.locator(f'[data-testid^="{ROW}"]')
        for i in range(15):
            if item.count():
                break
            rows.evaluate_all(SCROLL_JS, "next" if i else "top")      # いちど一番上に戻してから、下に送りながら探す
            time.sleep(1.5)
        if not item.count():
            raise RuntimeError("会話が一覧に見つかりませんでした")
        item.first.click()
        self.page.wait_for_selector(COMPOSER, timeout=20000)
        human_pause(1, 2)
        return self.read_thread()

    def read_thread(self, wait=15, more=True) -> Thread:
        """開いている会話を読む（more＝足りなければ、上へ送って前の文も）。1 通も読めなければ LayoutChanged（「何も来ていない」とは言わない）。"""
        for _ in range(wait):
            got = self._read()
            if got["msgs"]:
                break
            time.sleep(1)
        if not got["msgs"]:
            self.shot("dm-layout")
            raise LayoutChanged("会話の中身を読めませんでした（X が画面の作りを変えたようです）")
        msgs, start = got["msgs"], bool(got["top"])
        if got.get("rows") and more:
            msgs, start = self._older(msgs, start)
        return Thread(msgs=msgs[-LAST:], who=self.peer(), start=start and (bool(got.get("rows")) or len(msgs) < 25), first_mine=bool(msgs[0]["mine"]))

    def _read(self) -> dict:
        got = self.page.evaluate(READ_JS)
        got["msgs"] = stamp(got["msgs"])
        return got

    def _older(self, msgs, start) -> tuple:
        """画面の外の文は消えている。相手の文だけが並んでいるか、最後の文の日付が見えないときは、上へ送って前の文も読む。"""
        moved = False
        for _ in range(OLDER):
            if start or len(msgs) >= LAST or any(m["mine"] for m in msgs) and msgs[-1]["at"]:
                break
            self.page.evaluate(THREAD_JS, "up")
            moved = True
            time.sleep(1.5)
            up = self._read()
            known, seen = {m["key"] for m in msgs}, {m["key"] for m in up["msgs"]}
            if not known & seen:      # 間が抜けた：つながらない分は使わない
                break
            start = bool(up["top"])
            msgs = stamp([*up["msgs"], *(m for m in msgs if m["key"] not in seen)])
            if not seen - known:
                break
        if moved:
            self.page.evaluate(THREAD_JS, "down")
            time.sleep(1)
        return msgs, start

    def open_request(self, key) -> None:
        item = self.page.locator(f'[data-testid="{REQ}{key}"]').first
        item.wait_for(state="visible", timeout=15000)
        item.click(timeout=15000)
        self.page.wait_for_selector(ACCEPT, timeout=20000)

    def accept(self, key) -> Thread:
        """リクエストを許可して、その会話を読む。"""
        self.open_request(key)
        self.page.locator(ACCEPT).first.click()
        self.page.wait_for_selector(COMPOSER, timeout=20000)
        human_pause(1, 2)
        return self.read_thread()

    def peer(self) -> str:
        """開いている会話の相手：「名前（@ユーザー名）」。読み取れなければ空。"""
        p = self.page
        try:
            handle = name = ""
            for sel in ('[data-testid="dm-message-request-profile-link"]', '[data-testid="dm-conversation-header"] a[href]', '[data-testid="dm-conversation-header-item"] a[href]'):
                el = p.locator(sel).first
                if el.count():
                    seg = re.sub(r"^https://(?:www\.)?(?:x|twitter)\.com/", "/", el.get_attribute("href") or "").strip("/").split("/")[0]
                    if re.fullmatch(r"[A-Za-z0-9_]{1,15}", seg) and seg not in ("i", "home", "messages", "explore", "notifications", "compose", "settings"):
                        handle = "@" + seg
                        break
            el = p.locator('[data-testid="dm-conversation-username"]').first
            if el.count():
                lines = [x.strip() for x in (el.inner_text() or "").splitlines() if x.strip()]
                name = lines[0][:40] if lines else ""
            return f"{name}（{handle}）" if handle and name and handle[1:].lower() not in name.lower() else handle or name
        except Exception:  # noqa: BLE001
            return ""

    # ---------------------------------------------------------------- 送る
    def _composer_text(self, box) -> str:
        return (box.evaluate("e => e.value !== undefined && e.tagName !== 'DIV' ? e.value : e.innerText") or "").strip()

    def _clear(self, box) -> None:
        for combo in ("Meta+A", "Control+A"):
            if not self._composer_text(box):
                return
            box.click()
            self.page.keyboard.press(combo)
            self.page.keyboard.press("Delete")

    def send(self, text, last_key, dry=False, before_send=None):
        """開いている会話に返事を送り、出たことを確かめて、自分のメッセージの番号を返す（下書きなら None）。
        ・送る直前に会話を読み直し、last_key のあとに何か来ていたら Changed（送らない）
        ・before_send() が False なら Canceled（送らない）。そのあとで何が起きても Unsure（もう一度は送らない）"""
        text = _swap(text)
        p = self.page
        box = p.locator(COMPOSER).first
        self._clear(box)
        if self._composer_text(box):
            raise RuntimeError("入力欄に前の文が残っていて、消せませんでした")
        box.click()
        human_pause()
        lines = text.split("\n")
        for i, line in enumerate(lines):
            if line:
                p.keyboard.insert_text(line)
            if i < len(lines) - 1:
                p.keyboard.press("Shift+Enter")   # 改行（Enter だけだと送信される）
        human_pause()
        if _flat(self._composer_text(box)) != _flat(text):
            self._clear(box)
            raise RuntimeError("返事の文を、入力欄に正しく入れられませんでした")
        if dry:
            self.shot("dm-dry")
            self._clear(box)
            return None
        now = self.read_thread(wait=3, more=False)["msgs"]
        if now[-1]["key"] != last_key:
            self._clear(box)
            raise Changed()
        if before_send is not None and not before_send():
            self._clear(box)
            raise Canceled("送る直前に止められました")
        try:
            btn = p.locator(SEND).first
            if btn.count() and btn.is_visible():
                btn.click(timeout=10000)
            else:
                p.keyboard.press("Enter")
            for _ in range(15):
                time.sleep(1)
                last = self._read()["msgs"][-1:]
                if last and last[0]["mine"] and last[0].get("sent") in (None, "sent") and last[0]["key"] != last_key and _shown(text, last[0]["text"]) and not self._composer_text(box):
                    return last[0]["key"]
            self.shot("dm-unsure")
            raise RuntimeError("送った文が会話に出ませんでした")
        except Exception as e:
            raise Unsure("返事を送りましたが、出たか確かめられませんでした") from e
