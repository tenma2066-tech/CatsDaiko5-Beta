"""🎵 プロセカ（プロジェクトセカイ）代行エンジン（Discord 非依存）。

試作（~/workspace/proseka-bot の engine.py + master.py + mockdata.py）を1ファイルに移植したもの。
根拠は proseka-analysis/REPORT.md（フェーズ1静的解析）・REPORT2.md（フェーズ2実通信）。

守り（安全側に倒す設計）:
  - 実通信は環境変数 PROSEKA_LIVE=1 のときだけ。既定では必ずモック/ドライランで、
    実ゲームサーバーへは一切通信しない（注文フローはモックで最後まで回る）。
  - 引き継ぎ実行（POST inherit/user/{id}）は JWT 署名鍵が未確定のため未実装。
    LIVE で既存アカウントを処理しようとすると inherit_unconfirmed で安全に止まる。
  - スコア算出の根拠（係数）が未設定のままライブ結果を作ろうとすると
    ScoreBasisError で止まる（推測値では埋めない）。MusicMeta（music_metas.json）が
    ある譜面は sekai-calculator 式（公開コード由来）で base_score を使う。
  - 楽曲購入の music->shopItem 対応表はマスター（shops/shopItems/resourceBoxes）から
    一意に解決できた分だけ使う。解決できない曲（例: music 241）は対象外として数える。
  - CAPTCHA / AWS WAF で止まった場合は NeedHumanAction を上げ、呼び出し側
    （bot.py のジョブ管理）が「要人間対応」状態に遷移する。自動突破はしない。
  - マスターJSONはリポジトリに同梱しない（resourceBoxes.json 等が大きいため）。
    置き場所は default_master_dir() の探索順。無い環境では master_missing で止まる。
"""
from __future__ import annotations

import copy
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional


# ================================================================ マスター読み込み
# Suite 側の storyType と、このモジュールで使う種別の対応
STORY_UNIT = "unit_story"
STORY_EVENT = "event_story"
STORY_ARCHIVE = "archive_event_story"
STORY_SPECIAL = "special_story"
STORY_CARD = "card_story"  # Suite の userCards[].episodes 側 (storyType は card_episode 系の可能性もあり未確定)


def default_master_dir() -> Path:
    """マスターJSONの置き場所（リポジトリには同梱しない：resourceBoxes 等が大きいため）。

    探索順: 環境変数 PROSEKA_MASTER_DIR → discord_free/proseka_master →
    ~/catsdaiko-host/proseka-master（本番想定）→ 開発用の proseka-analysis。
    """
    env = os.environ.get("PROSEKA_MASTER_DIR")
    if env:
        return Path(env).expanduser()
    here = Path(__file__).resolve().parent / "proseka_master"
    if here.is_dir():
        return here
    host = Path.home() / "catsdaiko-host" / "proseka-master"
    if host.is_dir():
        return host
    return Path.home() / "workspace" / "proseka-analysis" / "master"


@dataclass(frozen=True)
class EpisodeRef:
    """ストーリー1話分のカタログ情報。"""

    story_type: str          # STORY_* のいずれか
    story_id: int            # API パスの {storyId} 候補 (下記注記)
    episode_id: int          # API パスの {episodeId} 候補
    episode_no: int
    title: str
    jewel: int               # episode_reward resourceBox から解決した jewel (0=報酬なし/不明含む)
    release_condition_type: str  # none / unit_story / event_point / ...
    release_condition_id: int
    order: int               # 全体での推奨実行順 (チェーン順)
    card_id: int | None = None   # カードエピソードのみ

    # 注記: API `user/{uid}/story/{storyId}/episode/{episodeId}` の storyId が
    # unit=章id / event=eventStoryId / special=specialStoryId であることは
    # 静的解析からの推定で、実通信では未確定 (DESIGN.md の未確定事項)。


@dataclass(frozen=True)
class MusicDifficultyRef:
    music_id: int
    title: str
    difficulty: str          # easy/normal/hard/expert/master/append
    difficulty_id: int       # musicDifficulties.id (API の musicDifficultyId 候補)
    play_level: int
    total_note_count: int


@dataclass(frozen=True)
class ShopItemRef:
    """楽曲ショップの購入対応 (music -> shopItem)。"""

    music_id: int
    shop_id: int                 # shops.shopType="music" の id (実測 2)
    shop_item_id: int            # shopItems.id (API の itemId 候補)
    costs: tuple[tuple[str, int, int], ...]  # (resourceType, resourceId, quantity)
    release_condition_id: int = 1

    @property
    def music_card_cost(self) -> int:
        """ミュージックカード (material 13) の消費数。"""
        return sum(q for t, rid, q in self.costs
                   if t == "material" and rid == MUSIC_CARD_MATERIAL_ID)


@dataclass(frozen=True)
class MusicMetaRef:
    """sekai-calculator 用 MusicMeta (music_metas.json の1譜面分)。"""

    music_id: int
    difficulty: str
    base_score: float
    base_score_auto: float
    skill_score_solo: tuple[float, ...]
    skill_score_auto: tuple[float, ...]
    skill_score_multi: tuple[float, ...]
    fever_score: float
    tap_count: int
    music_time: float = 0.0
    event_rate: int = 0


# ミュージックカードの material id (materials.json id=13 で実測)
MUSIC_CARD_MATERIAL_ID = 13
# 楽曲ショップの shopId 既定値 (shops.json shopType="music"。実測 2)
DEFAULT_MUSIC_SHOP_ID = 2


@dataclass
class MasterData:
    master_dir: Path
    episodes: list[EpisodeRef] = field(default_factory=list)          # 全ストーリー (order 順)
    card_episodes: list[EpisodeRef] = field(default_factory=list)
    musics: dict[int, dict] = field(default_factory=dict)             # musicId -> raw
    difficulties: dict[tuple[int, str], MusicDifficultyRef] = field(default_factory=dict)
    challenge_rewards: list[dict] = field(default_factory=list)       # {characterId, highScore, jewel}
    rank_rewards: list[dict] = field(default_factory=list)            # {playerRank, jewel}
    release_conditions: dict[int, dict] = field(default_factory=dict)
    # 楽曲購入対応表: musicId -> ShopItemRef (shopItems 未取得の環境では空)
    music_shop_items: dict[int, ShopItemRef] = field(default_factory=dict)
    music_shop_id: int = DEFAULT_MUSIC_SHOP_ID
    materials: dict[int, dict] = field(default_factory=dict)          # materialId -> raw (任意)
    music_metas: dict[tuple[int, str], MusicMetaRef] = field(default_factory=dict)  # 任意
    _boxes: dict[tuple[str, int], list[dict]] = field(default_factory=dict, repr=False)

    # ---------- shop ----------
    def shop_item_for_music(self, music_id: int) -> ShopItemRef | None:
        return self.music_shop_items.get(music_id)

    def shop_resolver(self):
        """engine.music_purchase 用の resolver: musicId -> (shopId, shopItemId)。"""
        def resolve(music_id: int):
            ref = self.music_shop_items.get(music_id)
            return (ref.shop_id, ref.shop_item_id) if ref else None
        return resolve

    # ---------- music meta ----------
    def music_meta(self, music_id: int, difficulty: str) -> MusicMetaRef | None:
        return self.music_metas.get((music_id, difficulty))

    # ---------- resourceBox ----------
    def box_details(self, purpose: str, box_id: int) -> list[dict]:
        return self._boxes.get((purpose, box_id), [])

    def box_jewel(self, purpose: str, box_id: int) -> int:
        return sum(
            d.get("resourceQuantity", 0)
            for d in self.box_details(purpose, box_id)
            if d.get("resourceType") == "jewel"
        )

    def episode_jewel(self, box_ids: list[int]) -> int:
        return sum(self.box_jewel("episode_reward", b) for b in box_ids)

    # ---------- episodes ----------
    def episodes_by_type(self, story_type: str) -> list[EpisodeRef]:
        src = self.card_episodes if story_type == STORY_CARD else self.episodes
        return [e for e in src if e.story_type == story_type]

    def story_jewel_total(self, story_type: str) -> int:
        return sum(e.jewel for e in self.episodes_by_type(story_type))

    # ---------- music ----------
    def difficulty(self, music_id: int, difficulty: str) -> MusicDifficultyRef:
        return self.difficulties[(music_id, difficulty)]

    def all_difficulties(self) -> list[MusicDifficultyRef]:
        return sorted(self.difficulties.values(), key=lambda d: (d.music_id, d.difficulty_id))

    # ---------- challenge / rank ----------
    def challenge_jewel_total(self) -> int:
        return sum(r["jewel"] for r in self.challenge_rewards)

    def challenge_jewel_above(self, achieved: dict[int, int]) -> int:
        """achieved: characterId -> 到達済みハイスコア。未達成分の jewel 合計。"""
        total = 0
        for r in self.challenge_rewards:
            if r["highScore"] > achieved.get(r["characterId"], 0):
                total += r["jewel"]
        return total

    def rank_jewel_above(self, current_rank: int) -> int:
        return sum(r["jewel"] for r in self.rank_rewards if r["playerRank"] > current_rank)


def _load(master_dir: Path, name: str):
    with open(master_dir / name, encoding="utf-8") as f:
        return json.load(f)


def load_master(master_dir: str | Path | None = None) -> MasterData:
    d = Path(master_dir).expanduser() if master_dir else default_master_dir()
    md = MasterData(master_dir=d)

    for b in _load(d, "resourceBoxes.json"):
        md._boxes[(b["resourceBoxPurpose"], b["id"])] = b.get("details", [])
    md.release_conditions = {r["id"]: r for r in _load(d, "releaseConditions.json")}

    def rc_type(rc_id: int) -> str:
        return md.release_conditions.get(rc_id, {}).get("releaseConditionType", "unknown")

    order = 0
    # --- メインストーリー (unitStories: unit -> chapters -> episodes) ---
    for unit in sorted(_load(d, "unitStories.json"), key=lambda u: u.get("seq", 0)):
        for ch in sorted(unit.get("chapters", []), key=lambda c: c.get("chapterNo", 0)):
            for ep in sorted(ch.get("episodes", []), key=lambda e: e.get("episodeNo", 0)):
                order += 1
                md.episodes.append(EpisodeRef(
                    story_type=STORY_UNIT, story_id=ch["id"], episode_id=ep["id"],
                    episode_no=ep.get("episodeNo", 0), title=ep.get("title", ""),
                    jewel=md.episode_jewel(ep.get("rewardResourceBoxIds", [])),
                    release_condition_type=rc_type(ep.get("releaseConditionId", 1)),
                    release_condition_id=ep.get("releaseConditionId", 1), order=order))

    # --- イベントストーリー ---
    for story in sorted(_load(d, "eventStories.json"), key=lambda s: s["id"]):
        for ep in sorted(story.get("eventStoryEpisodes", []), key=lambda e: e.get("episodeNo", 0)):
            order += 1
            jewel = 0
            for r in ep.get("episodeRewards", []):
                jewel += md.box_jewel("episode_reward", r["resourceBoxId"])
            md.episodes.append(EpisodeRef(
                story_type=STORY_EVENT, story_id=story["id"], episode_id=ep["id"],
                episode_no=ep.get("episodeNo", 0), title=ep.get("title", ""),
                jewel=jewel,
                release_condition_type=rc_type(ep.get("releaseConditionId", 1)),
                release_condition_id=ep.get("releaseConditionId", 1), order=order))

    # --- スペシャルストーリー ---
    for story in sorted(_load(d, "specialStories.json"), key=lambda s: s.get("seq", 0)):
        for ep in sorted(story.get("episodes", []), key=lambda e: e.get("episodeNo", 0)):
            order += 1
            md.episodes.append(EpisodeRef(
                story_type=STORY_SPECIAL, story_id=story["id"], episode_id=ep["id"],
                episode_no=ep.get("episodeNo", 0), title=ep.get("title", ""),
                jewel=md.episode_jewel(ep.get("rewardResourceBoxIds", [])),
                release_condition_type=rc_type(ep.get("releaseConditionId", 1)),
                release_condition_id=ep.get("releaseConditionId", 1), order=order))

    # --- カードエピソード (所持カード前提なので別リスト) ---
    corder = 0
    for ep in sorted(_load(d, "cardEpisodes.json"), key=lambda e: (e["cardId"], e.get("seq", 0))):
        corder += 1
        md.card_episodes.append(EpisodeRef(
            story_type=STORY_CARD, story_id=ep["cardId"], episode_id=ep["id"],
            episode_no=ep.get("seq", 0), title=ep.get("title", ""),
            jewel=md.episode_jewel(ep.get("rewardResourceBoxIds", [])),
            release_condition_type=rc_type(ep.get("releaseConditionId", 1)),
            release_condition_id=ep.get("releaseConditionId", 1), order=corder,
            card_id=ep["cardId"]))

    # --- 楽曲 ---
    for m in _load(d, "musics.json"):
        md.musics[m["id"]] = m
    for diff in _load(d, "musicDifficulties.json"):
        ref = MusicDifficultyRef(
            music_id=diff["musicId"],
            title=md.musics.get(diff["musicId"], {}).get("title", ""),
            difficulty=diff["musicDifficulty"], difficulty_id=diff["id"],
            play_level=diff.get("playLevel", 0),
            total_note_count=diff["totalNoteCount"])
        md.difficulties[(diff["musicId"], diff["musicDifficulty"])] = ref

    # --- チャレンジ / ランク報酬 ---
    for r in _load(d, "challengeLiveHighScoreRewards.json"):
        md.challenge_rewards.append({
            "characterId": r["characterId"], "highScore": r["highScore"],
            "jewel": md.box_jewel("challenge_live_high_score", r["resourceBoxId"])})
    for r in _load(d, "playerRankRewards.json"):
        md.rank_rewards.append({
            "playerRank": r["playerRank"],
            "jewel": md.box_jewel("player_rank_reward", r["resourceBoxId"])})

    # --- 楽曲購入対応表 (任意ファイル: 無い環境では空のまま = 購入はゲートで止まる) ---
    if (d / "shops.json").exists() and (d / "shopItems.json").exists():
        music_shop_ids = {s["id"] for s in _load(d, "shops.json")
                          if s.get("shopType") == "music"}
        if music_shop_ids:
            md.music_shop_id = sorted(music_shop_ids)[0]
        for item in _load(d, "shopItems.json"):
            if item.get("shopId") not in music_shop_ids:
                continue
            musics_in_box = [x for x in md.box_details("shop_item", item["resourceBoxId"])
                             if x.get("resourceType") == "music"]
            if len(musics_in_box) != 1:
                continue  # 1対1で解決できない item は対応表に入れない (推測で埋めない)
            costs = tuple(
                (c["cost"].get("resourceType", ""), c["cost"].get("resourceId", 0),
                 c["cost"].get("quantity", 0))
                for c in item.get("costs", []))
            md.music_shop_items[musics_in_box[0]["resourceId"]] = ShopItemRef(
                music_id=musics_in_box[0]["resourceId"], shop_id=item["shopId"],
                shop_item_id=item["id"], costs=costs,
                release_condition_id=item.get("releaseConditionId", 1))

    # --- 素材名 (任意) ---
    if (d / "materials.json").exists():
        md.materials = {m["id"]: m for m in _load(d, "materials.json")}

    # --- スコア用 MusicMeta (任意) ---
    if (d / "music_metas.json").exists():
        for m in _load(d, "music_metas.json"):
            md.music_metas[(m["music_id"], m["difficulty"])] = MusicMetaRef(
                music_id=m["music_id"], difficulty=m["difficulty"],
                base_score=m["base_score"], base_score_auto=m.get("base_score_auto", 0.0),
                skill_score_solo=tuple(m.get("skill_score_solo", [])),
                skill_score_auto=tuple(m.get("skill_score_auto", [])),
                skill_score_multi=tuple(m.get("skill_score_multi", [])),
                fever_score=m.get("fever_score", 0.0),
                tap_count=m.get("tap_count", 0),
                music_time=m.get("music_time", 0.0),
                event_rate=m.get("event_rate", 0))

    return md


# ================================================================ モック Suite
MOCK_USER_ID = 100000001


def build_mock_suite(md: MasterData) -> dict:
    """決定的なモック Suite を作る。

    - メイン: 最初の章の先頭2話が既読、残りは released/can_not_read
    - スペシャル: 先頭1話が既読、残りは released
    - イベント: 最初の2作品分はアーカイブ側が released、それ以外は unreleased
    - カード: cardId 1,2 を所持し、その episode が載る
    - 楽曲: musicId 1 の easy がクリア済み
    - プレゼント: jewel 300 と素材が未受取
    - チャレンジ: characterId 1 が highScore 100,000 到達済み
    """
    suite: dict = {
        "userGamedata": {
            "userId": MOCK_USER_ID, "name": "モック太郎", "deck": 1,
            "rank": 10, "exp": 0, "totalExp": 0, "coin": 5000, "virtualCoin": 0,
        },
        # jewel 保有 (実 Suite での正確な置き場所は未確定。engine は複数形式対応)
        "userResources": [
            {"resourceType": "jewel", "resourceQuantity": 300},
            {"resourceType": "coin", "resourceQuantity": 5000},
        ],
        "userDecks": [{"userId": MOCK_USER_ID, "deckId": 1, "name": "Group 01",
                      "leader": 1, "subLeader": 2, "member1": 1, "member2": 2,
                      "member3": 3, "member4": 4, "member5": 5}],
        "userTutorial": {"tutorialStatus": "end"},
    }

    # --- unit stories ---
    unit_eps = md.episodes_by_type(STORY_UNIT)
    statuses = []
    for i, ep in enumerate(unit_eps):
        statuses.append({
            "storyType": STORY_UNIT, "episodeId": ep.episode_id,
            "status": "already_read" if i < 2 else ("released" if ep.release_condition_type == "none" else "can_not_read"),
            "isNotSkipped": False})
    suite["userUnitEpisodeStatuses"] = statuses

    # --- special stories ---
    sp_eps = md.episodes_by_type(STORY_SPECIAL)
    suite["userSpecialEpisodeStatuses"] = [{
        "storyType": STORY_SPECIAL, "episodeId": ep.episode_id,
        "status": "already_read" if i == 0 else "released", "isNotSkipped": False}
        for i, ep in enumerate(sp_eps)]

    # --- event / archive ---
    ev_eps = md.episodes_by_type(STORY_EVENT)
    first_stories = sorted({e.story_id for e in ev_eps})[:2]
    suite["userEventEpisodeStatuses"] = [{
        "storyType": STORY_EVENT, "episodeId": ep.episode_id,
        "status": "unreleased", "isNotSkipped": False} for ep in ev_eps]
    suite["userArchiveEventEpisodeStatuses"] = [{
        "storyType": "archive_event_story", "episodeId": ep.episode_id,
        "status": "released" if ep.story_id in first_stories else "unreleased",
        "isNotSkipped": False} for ep in ev_eps]
    suite["userEventArchiveCompleteReadRewards"] = [
        {"eventStoryId": sid, "isDisplayEventArchiveCompleteReadProgress": True}
        for sid in first_stories]

    # --- cards (cardId 1,2 所持) ---
    cards = []
    for card_id in (1, 2):
        eps = [e for e in md.card_episodes if e.card_id == card_id]
        cards.append({
            "userId": MOCK_USER_ID, "cardId": card_id, "level": 1, "exp": 0,
            "totalExp": 0, "skillLevel": 1, "skillExp": 0, "totalSkillExp": 0,
            "masterRank": 0, "specialTrainingStatus": "not_doing",
            "defaultImage": "original", "duplicateCount": 0,
            "episodes": [{
                "cardEpisodeId": e.episode_id,
                "scenarioStatus": "can_not_read" if j == 0 else "unreleased",
                "scenarioStatusReasons": [], "isNotSkipped": False}
                for j, e in enumerate(eps)]})
    suite["userCards"] = cards

    # --- musics ---
    suite["userMusics"] = []
    for music_id in (1, 2, 3):
        diffs = []
        for (mid, dname), ref in sorted(md.difficulties.items()):
            if mid != music_id:
                continue
            results = []
            if music_id == 1 and dname == "easy":
                results = [{"musicId": 1, "musicDifficulty": "easy",
                            "playType": "solo", "playResult": "clear",
                            "highScore": 500000, "fullComboFlg": False,
                            "fullPerfectFlg": False}]
            diffs.append({"musicId": music_id, "musicDifficulty": dname,
                          "musicDifficultyStatus": "available",
                          "userMusicResults": results})
        suite["userMusics"].append({"userId": MOCK_USER_ID, "musicId": music_id,
                                    "userMusicDifficultyStatuses": diffs})
    suite["userMusicResults"] = [
        {"musicId": 1, "musicDifficulty": "easy", "playType": "solo",
         "playResult": "clear", "highScore": 500000,
         "fullComboFlg": False, "fullPerfectFlg": False}]

    # --- presents / missions / challenge ---
    suite["userPresents"] = [
        {"presentId": "mock-present-jewel", "resourceType": "jewel",
         "resourceQuantity": 300, "reason": "モック: ログボ"},
        {"presentId": "mock-present-material", "resourceType": "material",
         "resourceId": 8, "resourceQuantity": 100, "reason": "モック: 素材"},
    ]
    suite["userMissionStatuses"] = [
        {"missionId": 900001, "missionStatus": "achieved"},
        {"missionId": 900002, "missionStatus": "in_progress"},
    ]
    suite["userChallengeLiveSoloHighScoreRewards"] = [
        {"characterId": 1, "highScore": 100000}]
    suite["userLoginBonuses"] = [{"loginBonusId": 1, "isReceived": False}]
    return suite


# ================================================================ エンジン本体
LIVE_ENV = "PROSEKA_LIVE"

# ---------------------------------------------------------------- errors


class ProsekaError(Exception):
    """エンジン共通エラー。"""


class NeedHumanAction(ProsekaError):
    """CAPTCHA / AWS WAF 等、人間の対応が必要で自動処理を止めるべき状態。

    REPORT2.md: 新規登録 POST /api/user は AWS WAF Human Verification で
    止まることを実測済み。トークンは人間がブラウザで解いて渡す想定で、
    このコードは CAPTCHA を自動突破しない。
    """

    def __init__(self, message: str, *, step: str = "", status: int | None = None):
        super().__init__(message)
        self.step = step
        self.status = status


class ScoreBasisError(ProsekaError):
    """スコア算出の根拠 (係数) が設定されていない。"""


class UnconfirmedMappingError(ProsekaError):
    """マスター等から確定できない対応表が必要な処理 (楽曲購入など)。"""


class UnconfirmedFlowError(ProsekaError):
    """仕様未確定のため未実装のフロー (引き継ぎ実行など)。"""


# ---------------------------------------------------------------- config


@dataclass
class ScoreModel:
    """スコア算出モデル。

    公開根拠のある式 (最優先で使う):
      xfl03/sekai-calculator (公開コード) src/live-score/live-calculator.ts
      getLiveDetailByDeck の式:
          rate  = baseRate + Σ_i ( skillScoreUp[i] * skillRate[i] / 100 )
          score = floor( rate * deckPower * 4 ) + activeBonus (ソロは 0)
      baseRate は MusicMeta.base_score (ソロ/チャレンジ)、skillRate は
      MusicMeta.skill_score_solo の配列。これを base_rate / skill_rates /
      skill_score_ups で受ける。music_metas.json があれば live_clear が
      base_rate を自動で埋める (skill は未指定なら寄与 0 として計算する)。
      注意: この式は sekai-calculator が「全PERFECT前提の理論スコア」を
      出すためのもので、AP ではそのまま一致する想定だが、GREAT等を含む
      結果では判定比率 (3/2/1 の competitive 重み、pypjsekai 由来) で
      割り引く近似になる。サーバー側がこの値をどう突合するかは未検証。

    従来の仮定モデル (根拠が弱いためフォールバック扱い):
    - deck_power_factor: スコア上限 ≒ デッキ総力 × この係数、という仮定。
    - per_note_score: デッキ総力が取れない場合の 1ノーツあたりスコア換算。
    どれも無い状態でライブ結果を作ろうとすると ScoreBasisError になる。
    """

    deck_power_factor: Optional[float] = None
    per_note_score: Optional[float] = None
    # sekai-calculator 式のパラメータ
    base_rate: Optional[float] = None            # MusicMeta.base_score
    skill_rates: tuple[float, ...] = ()          # MusicMeta.skill_score_solo 等
    skill_score_ups: tuple[float, ...] = ()      # 各カード skill の scoreUp (%)


def compute_rate(base_rate: float, skill_score_ups=(), skill_rates=(),
                 *, sort_skills: bool = True) -> float:
    """sekai-calculator の rate を計算する。

    ソロの自動並び替え (getSortedSkillDetails / getSortedSkillRate) は
    skillScoreUp 昇順と skillRate 昇順を対応させるため、sort_skills=True
    (既定) では両者を昇順に揃えてから対応付ける。明示順序で計算したい
    場合は sort_skills=False で渡された順のまま対応付ける。
    skill が rates より多い場合は余りは寄与 0、逆も同様。
    """
    ups = list(skill_score_ups)
    rates = list(skill_rates)
    if sort_skills:
        ups.sort()
        rates.sort()
    return base_rate + sum(u * r / 100.0 for u, r in zip(ups, rates))


@dataclass
class LiveParams:
    """ライブ結果生成の調整パラメータ。

    判定配分の比率は「それらしく見える模擬配分」という試作用の既定値であり、
    サーバー側の実仕様ではない。運用前に実測で見直すこと。
    """

    clear_perfect_ratio: float = 0.70
    clear_great_ratio: float = 0.25
    clear_good_ratio: float = 0.03
    clear_bad_ratio: float = 0.01
    clear_miss_ratio: float = 0.01
    fc_perfect_ratio: float = 0.90
    life_clear: int = 800        # クリア時 life (初期1000/上限2000 は pypjsekai SoloLive 由来)
    life_fc: int = 1000
    tap_count_includes_bad: bool = True  # tapCount = 総ノーツ - miss (bad はタップ済み扱い) という仮定


@dataclass
class EngineConfig:
    live: bool = False
    request_interval_sec: float = 1.0   # 連続実行時の礼儀的間隔 (実測で制限が分かれば見直す)
    story_send_log: bool = False        # /log 送信が必須か未確定のため既定OFF (パラメータ)
    story_check_cost: bool = False      # /cost 確認を挟むか (未確定のため既定OFF)
    default_vocal_id: int = 1           # musicVocals のマスター未取得のため既定1は仮置き (パラメータ)
    default_deck_id: int = 1
    score_model: ScoreModel = field(default_factory=ScoreModel)
    live_params: LiveParams = field(default_factory=LiveParams)
    login_bonus_refresh_types: tuple[str, ...] = ("login_bonus",)  # home/refresh の値 (未確定)

    @classmethod
    def from_env(cls) -> "EngineConfig":
        cfg = cls(live=os.environ.get(LIVE_ENV) == "1")
        interval = os.environ.get("PROSEKA_REQUEST_INTERVAL_SEC")
        if interval:
            cfg.request_interval_sec = float(interval)
        factor = os.environ.get("PROSEKA_SCORE_DECK_FACTOR")
        if factor:
            cfg.score_model.deck_power_factor = float(factor)
        per_note = os.environ.get("PROSEKA_SCORE_PER_NOTE")
        if per_note:
            cfg.score_model.per_note_score = float(per_note)
        base_rate = os.environ.get("PROSEKA_SCORE_BASE_RATE")
        if base_rate:
            cfg.score_model.base_rate = float(base_rate)
        return cfg

    @property
    def dry_run(self) -> bool:
        return not self.live


# ---------------------------------------------------------------- clients
#
# クライアントは以下のメソッドを持つオブジェクト (duck typing):
#   register() / auth(user_id, credential) / fetch_suite(user_id)
#   story_read(user_id, story_type, story_id, episode_id, suffix="")
#   live_start(user_id, payload) / live_result(user_id, live_id, payload)
#   receive_presents(user_id, present_ids) / mission_receive(user_id, mission_id)
#   home_refresh(user_id, refreshable_types) / shop_buy(user_id, shop_id, item_id)
# 応答は dict (updatedResources を含みうる) を返す。


class MockClient:
    """モック Suite に対して読み書きする疑似クライアント。実通信なし。"""

    def __init__(self, suite: dict, *, jewel_resolver: Callable[[str, int], int] | None = None,
                 simulate_waf_on_register: bool = False,
                 shop_music_by_item: dict[int, int] | None = None):
        self._suite = copy.deepcopy(suite)
        self.jewel_resolver = jewel_resolver or (lambda story_type, episode_id: 0)
        self.simulate_waf_on_register = simulate_waf_on_register
        # shopItemId -> musicId (購入モックで所持状態を反映するため)
        self.shop_music_by_item = shop_music_by_item or {}
        self.calls: list[tuple] = []   # テスト/デバッグ用の呼び出し記録

    # --- internal helpers ---
    def _status_lists(self):
        return (self._suite.get("userUnitEpisodeStatuses", []),
                self._suite.get("userSpecialEpisodeStatuses", []),
                self._suite.get("userEventEpisodeStatuses", []),
                self._suite.get("userArchiveEventEpisodeStatuses", []))

    def _mark_story_read(self, story_type: str, episode_id: int) -> None:
        for lst in self._status_lists():
            for st in lst:
                if st.get("episodeId") == episode_id and st.get("storyType") == story_type:
                    st["status"] = "already_read"
                    return
        for card in self._suite.get("userCards", []):
            for ep in card.get("episodes", []):
                if ep.get("cardEpisodeId") == episode_id:
                    ep["scenarioStatus"] = "already_read"
                    return

    def _add_jewel(self, amount: int) -> None:
        for r in self._suite.get("userResources", []):
            if r.get("resourceType") == "jewel":
                r["resourceQuantity"] = r.get("resourceQuantity", 0) + amount
                return

    # --- client protocol ---
    def register(self):
        self.calls.append(("register",))
        if self.simulate_waf_on_register:
            raise NeedHumanAction(
                "新規登録が AWS WAF CAPTCHA で止まりました (モック再現)",
                step="register", status=405)
        return {"userId": self._suite["userGamedata"]["userId"],
                "credential": "mock-credential"}

    def auth(self, user_id, credential):
        self.calls.append(("auth", user_id))
        if credential != "mock-credential":
            raise ProsekaError("mock: credential が一致しません")
        return {"sessionToken": "mock-session-token"}

    def fetch_suite(self, user_id):
        self.calls.append(("fetch_suite", user_id))
        return copy.deepcopy(self._suite)

    def story_read(self, user_id, story_type, story_id, episode_id, suffix=""):
        self.calls.append(("story_read", story_type, story_id, episode_id, suffix))
        if suffix:  # /log, /cost は状態を変えない
            return {}
        self._mark_story_read(story_type, episode_id)
        jewel = self.jewel_resolver(story_type, episode_id)
        self._add_jewel(jewel)
        return {"updatedResources": {"jewel": jewel}}

    def live_start(self, user_id, payload):
        self.calls.append(("live_start", payload.get("musicId")))
        return {"userLiveId": "mock-live-0001"}

    def live_result(self, user_id, live_id, payload):
        self.calls.append(("live_result", live_id))
        total = sum(payload[k] for k in
                    ("perfectCount", "greatCount", "goodCount", "badCount", "missCount"))
        mode_fc = payload["goodCount"] == 0 and payload["badCount"] == 0 and payload["missCount"] == 0
        mode_ap = mode_fc and payload["greatCount"] == 0
        self._suite.setdefault("userMusicResults", []).append({
            "musicId": None, "musicDifficulty": None, "playType": "solo",
            "playResult": "clear" if payload["life"] > 0 else "not_clear",
            "highScore": payload["score"], "fullComboFlg": mode_fc,
            "fullPerfectFlg": mode_ap, "_mockTotalNotes": total})
        return {"updatedResources": {}}

    def receive_presents(self, user_id, present_ids):
        self.calls.append(("receive_presents", tuple(present_ids)))
        jewel = 0
        keep = []
        for p in self._suite.get("userPresents", []):
            if p["presentId"] in present_ids:
                if p.get("resourceType") == "jewel":
                    jewel += p.get("resourceQuantity", 0)
            else:
                keep.append(p)
        self._suite["userPresents"] = keep
        self._add_jewel(jewel)
        return {"updatedResources": {"jewel": jewel}}

    def mission_receive(self, user_id, mission_id):
        self.calls.append(("mission_receive", mission_id))
        for m in self._suite.get("userMissionStatuses", []):
            if m.get("missionId") == mission_id:
                m["missionStatus"] = "received"
        return {"updatedResources": {}}

    def home_refresh(self, user_id, refreshable_types):
        self.calls.append(("home_refresh", tuple(refreshable_types)))
        return {"updatedResources": {}}

    def shop_buy(self, user_id, shop_id, item_id):
        self.calls.append(("shop_buy", shop_id, item_id))
        music_id = self.shop_music_by_item.get(item_id)
        if music_id is not None:
            owned = {m["musicId"] for m in self._suite.get("userMusics", [])}
            if music_id not in owned:
                self._suite.setdefault("userMusics", []).append(
                    {"userId": user_id, "musicId": music_id,
                     "userMusicDifficultyStatuses": []})
        return {"updatedResources": {}}


class SekaiLiveClient:
    """実通信アダプタ (PROSEKA_LIVE=1 のときだけ生成する)。

    フェーズ2の ~/workspace/proseka-analysis/client/sekai_client.py を
    遅延 import して包む。生成時点では通信しない。
    WAF/CAPTCHA らしい応答は NeedHumanAction に変換する。
    """

    def __init__(self, client_dir: str | Path | None = None):
        import sys
        env_dir = os.environ.get("PROSEKA_CLIENT_DIR")
        d = (Path(client_dir).expanduser() if client_dir else
             Path(env_dir).expanduser() if env_dir else
             Path.home() / "catsdaiko-host" / "proseka-client")
        if not d.is_dir():   # 開発用フォールバック
            d = Path.home() / "workspace" / "proseka-analysis" / "client"
        if str(d) not in sys.path:
            sys.path.insert(0, str(d))
        from sekai_client import SekaiClient  # noqa: E402  (遅延 import)
        self._c = SekaiClient()
        self._user_id = None

    # --- WAF 変換付き request ---
    def _call(self, step, fn, *args, **kwargs):
        from sekai_client import SekaiError
        try:
            return fn(*args, **kwargs)
        except SekaiError as e:
            body = str(e.body)
            if e.status == 405 or "Human Verification" in body or "awsWaf" in body:
                raise NeedHumanAction(
                    f"{step} が AWS WAF CAPTCHA で止まりました。人間がブラウザで解いた "
                    "aws-waf-token を提出してください (自動突破はしません)",
                    step=step, status=e.status) from e
            raise ProsekaError(f"{step}: HTTP {e.status}: {body[:200]}") from e

    def _raw(self, step, method, path, data=None, params=None):
        c = self._c
        return self._call(step, c.request, step, method,
                          "https://production-game-api.sekai.colorfulpalette.org/api/" + path,
                          data=data, params=params, waf=True)

    def register(self):
        c = self._c
        self._call("signature", c.get_signature_cookie)
        _, decoded, _ = self._call("register", c.register)
        return decoded

    def auth(self, user_id, credential):
        c = self._c
        self._user_id = user_id
        self._call("signature", c.get_signature_cookie)
        _, decoded, _ = self._call("auth", c.auth, user_id, credential)
        return decoded

    def fetch_suite(self, user_id):
        _, decoded, _ = self._call("suite", self._c.suite, user_id)
        return decoded

    def story_read(self, user_id, story_type, story_id, episode_id, suffix=""):
        _, decoded, _ = self._call(
            f"story{suffix or '_read'}", self._c.story_read,
            user_id, story_id, episode_id, suffix)
        return decoded

    def live_start(self, user_id, payload):
        _, decoded, _ = self._call(
            "live_start", self._c.live_start, user_id,
            payload["musicId"], payload["musicDifficultyId"],
            payload["musicVocalId"], payload["deckId"])
        return decoded

    def live_result(self, user_id, live_id, payload):
        _, decoded, _ = self._call("live_result", self._c.live_result,
                                   user_id, live_id, payload)
        return decoded

    def receive_presents(self, user_id, present_ids):
        _, decoded, _ = self._raw("present", "POST", f"user/{user_id}/present",
                                  data={"presentIds": list(present_ids)})
        return decoded

    def mission_receive(self, user_id, mission_id):
        # パスは APK literal 由来。メソッドは未確定のため PUT を仮置き (要実通信確認)
        _, decoded, _ = self._raw("mission", "PUT", f"user/{user_id}/mission/{mission_id}",
                                  data={})
        return decoded

    def home_refresh(self, user_id, refreshable_types):
        _, decoded, _ = self._raw("home_refresh", "PUT", f"user/{user_id}/home/refresh",
                                  data={"refreshableTypes": list(refreshable_types)})
        return decoded

    def shop_buy(self, user_id, shop_id, item_id):
        _, decoded, _ = self._raw("shop_buy", "PUT",
                                  f"user/{user_id}/shop/{shop_id}/item/{item_id}",
                                  data={})
        return decoded


def make_client(config: EngineConfig, *, mock_suite: dict | None = None,
                master: MasterData | None = None):
    """ゲートに従ってクライアントを作る。live でなければ必ず MockClient。"""
    if config.live:
        return SekaiLiveClient()
    if mock_suite is None:
        if master is None:
            master = load_master()
        mock_suite = build_mock_suite(master)
    resolver = None
    if master is not None:
        # episode_id は種別を跨いで重複する (カードとスペシャル等) ため複合キーにする
        jewel_by_episode = {(e.story_type, e.episode_id): e.jewel for e in master.episodes}
        jewel_by_episode.update(
            {(e.story_type, e.episode_id): e.jewel for e in master.card_episodes})
        def resolver(story_type, episode_id):
            key_type = (STORY_EVENT if story_type == STORY_ARCHIVE
                        else story_type)
            return jewel_by_episode.get((key_type, episode_id), 0)
    shop_music_by_item = {}
    if master is not None:
        shop_music_by_item = {ref.shop_item_id: music_id
                              for music_id, ref in master.music_shop_items.items()}
    return MockClient(mock_suite, jewel_resolver=resolver,
                      shop_music_by_item=shop_music_by_item)


# ---------------------------------------------------------------- helpers


def suite_jewel(suite: dict) -> int | None:
    """Suite から現在の jewel 保有を読む。置き場所が未確定なため複数形式を許容し、
    どれにも無ければ None (=不明) を返す。"""
    for r in suite.get("userResources", []) or []:
        if r.get("resourceType") == "jewel":
            return r.get("resourceQuantity", r.get("quantity"))
    gd = suite.get("userGamedata", {}) or {}
    for key in ("jewel", "crystals"):
        if key in gd:
            return gd[key]
    if "paidJewel" in gd or "freeJewel" in gd:
        return gd.get("paidJewel", 0) + gd.get("freeJewel", 0)
    return None


def _updated_jewel(resp) -> int:
    """API 応答の updatedResources から jewel 増分を取り出す (形式は複数許容)。"""
    if not isinstance(resp, dict):
        return 0
    ur = resp.get("updatedResources")
    if isinstance(ur, dict):
        if isinstance(ur.get("jewel"), (int, float)):
            return int(ur["jewel"])
        for r in ur.get("userResources", []) or []:
            if r.get("resourceType") == "jewel":
                return int(r.get("resourceQuantity", 0))
    return 0


# ---------------------------------------------------------------- story

READABLE_STATUSES = ("released", "can_not_read")


@dataclass
class StoryTask:
    story_type: str
    story_id: int
    episode_id: int
    title: str
    jewel: int
    via_archive: bool = False
    note: str = ""


@dataclass
class StoryPlan:
    tasks: list[StoryTask] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    expected_jewel: int = 0            # メイン+スペシャル+開催中イベント分
    expected_jewel_unconfirmed: int = 0  # アーカイブ分+カード分 (報酬額は要実通信確認)

    def _skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1


def _status_map(suite: dict, key: str) -> dict[int, str]:
    return {st["episodeId"]: st.get("status", "")
            for st in suite.get(key, []) or []}


def enumerate_unread_stories(suite: dict, md: MasterData, *,
                             include_card: bool = True) -> StoryPlan:
    """Suite の既読状態とマスターを突き合わせ、未読分の実行計画を作る (純関数)。

    順序はマスターの order (=メインは章/話順) の通りで、前話チェーン
    (releaseConditionType=unit_story の20話) は先行話を先に実行することで満たす。
    イベントはアーカイブ側 (userArchiveEventEpisodeStatuses) を優先し、
    アーカイブ報酬が本編と同額かは未確定なので jewel を別枠で数える。
    """
    plan = StoryPlan()
    unit_status = _status_map(suite, "userUnitEpisodeStatuses")
    special_status = _status_map(suite, "userSpecialEpisodeStatuses")
    event_status = _status_map(suite, "userEventEpisodeStatuses")
    archive_status = _status_map(suite, "userArchiveEventEpisodeStatuses")

    for ep in md.episodes:
        if ep.story_type == STORY_UNIT:
            st = unit_status.get(ep.episode_id)
            if st == "already_read":
                plan._skip("already_read")
            elif st in READABLE_STATUSES:
                note = "前話チェーン対象: 順次実行で解放見込み" if ep.release_condition_type == "unit_story" else ""
                plan.tasks.append(StoryTask(ep.story_type, ep.story_id, ep.episode_id,
                                            ep.title, ep.jewel, note=note))
                plan.expected_jewel += ep.jewel
            else:
                plan._skip("unit_unreleased_or_unknown")
        elif ep.story_type == STORY_SPECIAL:
            st = special_status.get(ep.episode_id)
            if st == "already_read":
                plan._skip("already_read")
            elif st in READABLE_STATUSES:
                plan.tasks.append(StoryTask(ep.story_type, ep.story_id, ep.episode_id,
                                            ep.title, ep.jewel))
                plan.expected_jewel += ep.jewel
            else:
                plan._skip("special_unreleased_or_unknown")
        elif ep.story_type == STORY_EVENT:
            ast = archive_status.get(ep.episode_id)
            est = event_status.get(ep.episode_id)
            if ast == "already_read" or est == "already_read":
                plan._skip("already_read")
            elif ast in READABLE_STATUSES:
                plan.tasks.append(StoryTask(
                    STORY_ARCHIVE, ep.story_id, ep.episode_id, ep.title,
                    ep.jewel, via_archive=True,
                    note="アーカイブ経由: 報酬額が本編と同額かは要実通信確認"))
                plan.expected_jewel_unconfirmed += ep.jewel
            elif est in READABLE_STATUSES:
                plan.tasks.append(StoryTask(ep.story_type, ep.story_id, ep.episode_id,
                                            ep.title, ep.jewel))
                plan.expected_jewel += ep.jewel
            else:
                plan._skip("event_unreleased")

    if include_card:
        owned = {}
        for card in suite.get("userCards", []) or []:
            for e in card.get("episodes", []) or []:
                owned[e["cardEpisodeId"]] = e.get("scenarioStatus", "")
        for ep in md.card_episodes:
            st = owned.get(ep.episode_id)
            if st is None:
                continue  # 未所持カードは対象外 (スキップにも数えない)
            if st == "already_read":
                plan._skip("already_read")
            elif st in READABLE_STATUSES:
                plan.tasks.append(StoryTask(
                    ep.story_type, ep.story_id, ep.episode_id, ep.title, ep.jewel,
                    note="カードエピソード: 解放素材コストの消費仕様は未確定"))
                plan.expected_jewel_unconfirmed += ep.jewel
            else:
                plan._skip("card_unreleased")
    return plan


@dataclass
class StoryRunResult:
    plan: StoryPlan
    dry_run: bool
    executed: int = 0
    jewel_gained: int = 0          # 応答 updatedResources から読めた増分 (モックでは期待値と一致)
    jewel_expected_executed: int = 0
    status: str = "planned"        # planned / done / needs_human / failed
    stopped_reason: str = ""
    remaining: int = 0


def story_read_all(client, user_id: int, suite: dict, md: MasterData,
                   config: EngineConfig, *, dry_run: bool | None = None,
                   limit: int | None = None,
                   progress_cb: Callable[[int, int, StoryTask], None] | None = None,
                   sleep_fn: Callable[[float], None] = time.sleep) -> StoryRunResult:
    """ストーリー完読の実行 (ドライランでは計画だけ返す)。

    既読化の呼び出し順: (任意 /cost 確認) -> 本体 -> (任意 /log)。
    /log 必須かどうかは未確定のため config.story_send_log で切り替える。
    """
    if dry_run is None:
        dry_run = config.dry_run
    plan = enumerate_unread_stories(suite, md)
    result = StoryRunResult(plan=plan, dry_run=dry_run, remaining=len(plan.tasks))
    if dry_run:
        return result
    tasks = plan.tasks[:limit] if limit else plan.tasks
    for i, task in enumerate(tasks):
        try:
            if config.story_check_cost:
                client.story_read(user_id, task.story_type, task.story_id,
                                  task.episode_id, suffix="/cost")
            resp = client.story_read(user_id, task.story_type, task.story_id,
                                     task.episode_id)
            if config.story_send_log:
                client.story_read(user_id, task.story_type, task.story_id,
                                  task.episode_id, suffix="/log")
        except NeedHumanAction as e:
            result.status = "needs_human"
            result.stopped_reason = str(e)
            result.remaining = len(tasks) - i
            return result
        except ProsekaError as e:
            result.status = "failed"
            result.stopped_reason = str(e)
            result.remaining = len(tasks) - i
            return result
        result.executed += 1
        result.jewel_expected_executed += task.jewel
        result.jewel_gained += _updated_jewel(resp)
        result.remaining = len(tasks) - result.executed
        if progress_cb:
            progress_cb(result.executed, len(tasks), task)
        if config.request_interval_sec > 0 and i < len(tasks) - 1:
            sleep_fn(config.request_interval_sec)
    result.status = "done"
    return result


# ---------------------------------------------------------------- live result

MODE_CLEAR = "clear"
MODE_FC = "full_combo"
MODE_AP = "all_perfect"


def _distribute(total: int, ratios: list[float]) -> list[int]:
    """比率に従い合計がちょうど total になる整数配分 (最大剰余法)。"""
    raw = [total * r for r in ratios]
    counts = [int(x) for x in raw]
    rest = total - sum(counts)
    order = sorted(range(len(ratios)), key=lambda i: raw[i] - counts[i], reverse=True)
    for i in order[:rest]:
        counts[i] += 1
    return counts


def _max_combo_from_counts(perfect: int, great: int, good: int, bad: int, miss: int) -> int:
    """判定内訳から決定的な並びを作り maxCombo を計算する。

    コンボが続くのは PERFECT/GREAT のみ (pypjsekai Judgement.will_combo)。
    コンボを切る判定 (good/bad/miss) を等間隔に置いた並びを仮定し、その並びでの
    最大連続コンボを返す。実際のタップ順序ではないため、これは
    「内訳と矛盾しない maxCombo の一例」であり、サーバーが受理する保証はない。
    """
    breakers = good + bad + miss
    combo_notes = perfect + great
    if breakers == 0:
        return combo_notes
    # breakers を等間隔に置く: 各区間のコンボ数をなるべく均等にする
    segments = breakers + 1
    base, extra = divmod(combo_notes, segments)
    return base + (1 if extra else 0)


def estimate_score(judgement_ratio: float, total_notes: int,
                   deck_power: int | None, model: ScoreModel) -> tuple[int, str]:
    """スコア推定。根拠 (係数) が無ければ ScoreBasisError。

    judgement_ratio = (3*perfect + 2*great + 1*good) / (3*total_notes)
    (pypjsekai Judgement.competitive_score の重み)

    優先順位:
      1. sekai-calculator 式 (base_rate + deck_power がある場合):
         floor(rate * deckPower * 4 * judgement_ratio)。
         judgement_ratio=1 (AP) では公開式そのもの。それ以外は近似。
      2. deck_power_factor (従来の仮定モデル)
      3. per_note_score (従来の仮定モデル)
    """
    if deck_power is not None and model.base_rate is not None:
        rate = compute_rate(model.base_rate, model.skill_score_ups,
                            model.skill_rates)
        return int(rate * deck_power * 4 * judgement_ratio), (
            f"sekai-calculator式: rate({rate:.6f}) x deck_power({deck_power}) x 4"
            f" x judgement_ratio({judgement_ratio:.4f})"
            " ※式は公開根拠あり・サーバー突合は未検証")
    if deck_power is not None and model.deck_power_factor is not None:
        base = deck_power * model.deck_power_factor
        return int(base * judgement_ratio), f"deck_power({deck_power}) x factor({model.deck_power_factor}) x ratio"
    if model.per_note_score is not None:
        base = model.per_note_score * total_notes
        return int(base * judgement_ratio), f"per_note_score({model.per_note_score}) x notes({total_notes}) x ratio"
    raise ScoreBasisError(
        "スコア算出の根拠が未設定です。deck_power + base_rate (music_metas の "
        "base_score。live_clear 経由なら自動取得)、deck_power_factor、"
        "per_note_score のいずれかを設定してください (推測値では埋めません)")


def build_live_result(total_notes: int, mode: str = MODE_CLEAR, *,
                      deck_power: int | None = None,
                      score_model: ScoreModel | None = None,
                      params: LiveParams | None = None) -> dict:
    """譜面総ノーツ数と整合するライブ結果ペイロードを生成する。

    返す dict のキーは pypjsekai end_solo_live で確定済みの10項目。
    併せて生成根拠 (_meta) を付けたラッパではなく、ペイロードそのものを返し、
    根拠は validate/estimate 側で扱う。スコア根拠が未設定なら ScoreBasisError。
    """
    if total_notes <= 0:
        raise ProsekaError("total_notes は正の数が必要です")
    score_model = score_model or ScoreModel()
    params = params or LiveParams()
    if mode == MODE_AP:
        perfect, great, good, bad, miss = total_notes, 0, 0, 0, 0
        life = params.life_fc
    elif mode == MODE_FC:
        perfect, great = _distribute(total_notes,
                                     [params.fc_perfect_ratio, 1 - params.fc_perfect_ratio])
        good = bad = miss = 0
        life = params.life_fc
    elif mode == MODE_CLEAR:
        perfect, great, good, bad, miss = _distribute(total_notes, [
            params.clear_perfect_ratio, params.clear_great_ratio,
            params.clear_good_ratio, params.clear_bad_ratio, params.clear_miss_ratio])
        if good + bad + miss == 0:  # クリア指定なのにFC形になるのを避ける
            perfect -= 1
            miss += 1
        life = params.life_clear
    else:
        raise ProsekaError(f"未知のモードです: {mode}")
    ratio = (3 * perfect + 2 * great + good) / (3 * total_notes)
    score, _basis = estimate_score(ratio, total_notes, deck_power, score_model)
    # tapCount の定義は未確定。既定は「miss 以外はタップした」という仮定
    tap_count = (total_notes - miss if params.tap_count_includes_bad
                 else perfect + great + good)
    return {
        "score": score,
        "perfectCount": perfect, "greatCount": great, "goodCount": good,
        "badCount": bad, "missCount": miss,
        "maxCombo": _max_combo_from_counts(perfect, great, good, bad, miss),
        "life": life, "tapCount": tap_count, "continueCount": 0,
    }


def validate_live_result(payload: dict, total_notes: int,
                         mode: str | None = None) -> list[str]:
    """ペイロードの自己整合チェック。違反があれば文字列のリストで返す。"""
    problems = []
    total = sum(payload.get(k, -1) for k in
                ("perfectCount", "greatCount", "goodCount", "badCount", "missCount"))
    if total != total_notes:
        problems.append(f"判定合計 {total} != 総ノーツ {total_notes}")
    if not (0 <= payload.get("maxCombo", -1) <= total_notes):
        problems.append("maxCombo が範囲外")
    if mode == MODE_FC or mode == MODE_AP:
        if payload.get("goodCount") or payload.get("badCount") or payload.get("missCount"):
            problems.append("FC/AP なのに good/bad/miss がある")
        if payload.get("maxCombo") != total_notes:
            problems.append("FC/AP なのに maxCombo != 総ノーツ")
    if mode == MODE_AP and payload.get("greatCount"):
        problems.append("AP なのに great がある")
    if mode == MODE_CLEAR and payload.get("life", 0) <= 0:
        problems.append("クリアなのに life <= 0")
    if not (0 <= payload.get("life", -1) <= 2000):
        problems.append("life が 0..2000 の範囲外")
    if not (0 <= payload.get("tapCount", -1) <= total_notes):
        problems.append("tapCount が範囲外")
    if payload.get("score", -1) < 0:
        problems.append("score が負")
    return problems


@dataclass
class LiveOutcome:
    music_id: int
    difficulty: str
    mode: str
    payload: dict | None
    dry_run: bool
    live_id: str | None = None
    problems: list[str] = field(default_factory=list)
    note: str = ""


def live_clear(client, user_id: int, md: MasterData, config: EngineConfig, *,
               music_id: int, difficulty: str, mode: str = MODE_CLEAR,
               deck_power: int | None = None, deck_id: int | None = None,
               vocal_id: int | None = None, dry_run: bool | None = None,
               skill_score_ups: tuple[float, ...] | None = None) -> LiveOutcome:
    """1曲分のライブ開始->結果送信 (ドライランではペイロード生成まで)。

    スコアモデルに base_rate が無く music_metas.json があれば、その譜面の
    base_score / skill_score_solo を自動で使う (sekai-calculator 式)。
    skill_score_ups が渡されれば skill 寄与も加える。
    """
    if dry_run is None:
        dry_run = config.dry_run
    ref = md.difficulty(music_id, difficulty)
    score_model = config.score_model
    if score_model.base_rate is None and deck_power is not None:
        meta = md.music_meta(music_id, difficulty)
        if meta is not None:
            import dataclasses
            score_model = dataclasses.replace(
                score_model, base_rate=meta.base_score,
                skill_rates=meta.skill_score_solo,
                skill_score_ups=tuple(skill_score_ups or ()))
    payload = build_live_result(ref.total_note_count, mode, deck_power=deck_power,
                                score_model=score_model,
                                params=config.live_params)
    problems = validate_live_result(payload, ref.total_note_count, mode)
    outcome = LiveOutcome(music_id=music_id, difficulty=difficulty, mode=mode,
                          payload=payload, dry_run=dry_run, problems=problems)
    if problems:
        outcome.note = "自己整合チェックで問題があるため送信しません"
        return outcome
    if dry_run:
        outcome.note = "ドライラン: 開始/結果送信は行っていません"
        return outcome
    start = client.live_start(user_id, {
        "musicId": music_id, "musicDifficultyId": ref.difficulty_id,
        "musicVocalId": vocal_id if vocal_id is not None else config.default_vocal_id,
        "deckId": deck_id if deck_id is not None else config.default_deck_id,
        "boostCount": 0, "isAuto": False})
    live_id = start.get("userLiveId") if isinstance(start, dict) else None
    if not live_id:
        raise ProsekaError("live_start 応答に userLiveId がありません")
    outcome.live_id = str(live_id)
    client.live_result(user_id, outcome.live_id, payload)
    return outcome


def plan_live_clear_all(suite: dict, md: MasterData, *, mode: str = MODE_CLEAR) -> list[dict]:
    """未クリア (FCモードでは未FC) の全譜面を列挙する (純関数)。

    MASTER は EXPERT クリア等での解放が前提のため requires_unlock を付け、
    APPEND も同様に注記する。実際の解放条件の判定は Suite の
    userMusicDifficultyStatuses.musicDifficultyStatus を併用する。
    """
    cleared: dict[tuple[int, str], dict] = {}
    for r in suite.get("userMusicResults", []) or []:
        if r.get("musicId") is not None and r.get("musicDifficulty"):
            cleared[(r["musicId"], r["musicDifficulty"])] = r
    status_available: dict[tuple[int, str], str] = {}
    for m in suite.get("userMusics", []) or []:
        for ds in m.get("userMusicDifficultyStatuses", []) or []:
            status_available[(m["musicId"], ds["musicDifficulty"])] = ds.get(
                "musicDifficultyStatus", "")
    plan = []
    for ref in md.all_difficulties():
        r = cleared.get((ref.music_id, ref.difficulty))
        if mode == MODE_CLEAR and r and r.get("playResult") == "clear":
            continue
        if mode == MODE_FC and r and r.get("fullComboFlg"):
            continue
        if mode == MODE_AP and r and r.get("fullPerfectFlg"):
            continue
        plan.append({
            "music_id": ref.music_id, "title": ref.title,
            "difficulty": ref.difficulty, "difficulty_id": ref.difficulty_id,
            "play_level": ref.play_level, "total_note_count": ref.total_note_count,
            "requires_unlock": ref.difficulty in ("master", "append"),
            "suite_status": status_available.get((ref.music_id, ref.difficulty), ""),
        })
    return plan


# ---------------------------------------------------------------- rewards / purchase / pool


@dataclass
class RewardPlan:
    present_ids: list[str] = field(default_factory=list)
    present_jewel: int = 0
    mission_ids: list[int] = field(default_factory=list)
    refresh_types: tuple[str, ...] = ()
    notes: list[str] = field(default_factory=list)


def plan_reward_collect(suite: dict, config: EngineConfig) -> RewardPlan:
    plan = RewardPlan(refresh_types=config.login_bonus_refresh_types)
    for p in suite.get("userPresents", []) or []:
        plan.present_ids.append(p["presentId"])
        if p.get("resourceType") == "jewel":
            plan.present_jewel += p.get("resourceQuantity", 0)
    for m in suite.get("userMissionStatuses", []) or []:
        if m.get("missionStatus") == "achieved":
            plan.mission_ids.append(m["missionId"])
    plan.notes.append("ミッション受取 API のメソッド/形式は未確定 (パスは APK literal 由来)")
    plan.notes.append("home/refresh の refreshableTypes の正確な値は未確定 (パラメータ化済み)")
    return plan


def reward_collect(client, user_id: int, suite: dict, config: EngineConfig, *,
                   dry_run: bool | None = None) -> dict:
    if dry_run is None:
        dry_run = config.dry_run
    plan = plan_reward_collect(suite, config)
    result = {"plan": plan, "dry_run": dry_run, "executed": []}
    if dry_run:
        return result
    if plan.present_ids:
        resp = client.receive_presents(user_id, plan.present_ids)
        result["executed"].append(("present", len(plan.present_ids), _updated_jewel(resp)))
    for mid in plan.mission_ids:
        client.mission_receive(user_id, mid)
        result["executed"].append(("mission", mid, 0))
    if plan.refresh_types:
        client.home_refresh(user_id, plan.refresh_types)
        result["executed"].append(("home_refresh", plan.refresh_types, 0))
    return result


@dataclass
class MusicPurchasePlan:
    candidate_music_ids: list[int] = field(default_factory=list)
    owned_music_ids: list[int] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)   # 解決できた分の詳細
    unresolved_music_ids: list[int] = field(default_factory=list)
    total_music_cards: int = 0                        # 候補全体のミュージックカード消費
    notes: list[str] = field(default_factory=list)


def plan_music_purchase(suite: dict, md: MasterData) -> MusicPurchasePlan:
    """未所持かつ music_shop 解放条件の楽曲を列挙する (純関数)。

    対応表は shopItems.json + resourceBoxes(purpose="shop_item") で確定済み
    (master.py 参照)。対応表が無いマスター環境では items が空になり、
    実行は従来通りゲートで止まる。
    """
    owned = {m["musicId"] for m in suite.get("userMusics", []) or []}
    candidates = []
    for music_id, m in sorted(md.musics.items()):
        rc = md.release_conditions.get(m.get("releaseConditionId", 1), {})
        if rc.get("releaseConditionType") == "music_shop" and music_id not in owned:
            candidates.append(music_id)
    items, unresolved, total_cards = [], [], 0
    for music_id in candidates:
        ref = md.shop_item_for_music(music_id)
        if ref is None:
            unresolved.append(music_id)
            continue
        items.append({"music_id": music_id, "shop_id": ref.shop_id,
                      "shop_item_id": ref.shop_item_id,
                      "costs": list(ref.costs),
                      "music_cards": ref.music_card_cost})
        total_cards += ref.music_card_cost
    notes = []
    if md.music_shop_items:
        notes.append(
            "music -> shopItemId 対応表は確定済み (shopItems + resourceBoxes の "
            "shop_item から解決。出典は master/SOURCES.md)")
        notes.append(
            f"コストは全曲共通でミュージックカード (material "
            f"{MUSIC_CARD_MATERIAL_ID}) x10/曲")
    else:
        notes.append("music -> shopItemId の対応表が無いマスター環境です"
                     " (shopItems 未取得)。実行には resolver の注入が必要")
    if unresolved:
        notes.append(f"対応 item が存在しない楽曲: {unresolved} "
                     "(music_shop 解放条件だが shopItem が無い。購入対象から除外)")
    notes.append("購入 API パス・メソッドの実通信確認は未実施 (Mac 実測待ち)")
    return MusicPurchasePlan(
        candidate_music_ids=candidates, owned_music_ids=sorted(owned),
        items=items, unresolved_music_ids=unresolved,
        total_music_cards=total_cards, notes=notes)


def music_purchase(client, user_id: int, suite: dict, md: MasterData, *,
                   dry_run: bool = True,
                   shop_item_resolver: Callable[[int], tuple[int, int] | None] | None = None,
                   limit: int | None = None) -> dict:
    plan = plan_music_purchase(suite, md)
    result = {"plan": plan, "dry_run": dry_run, "executed": [],
              "total_music_cards": plan.total_music_cards}
    if dry_run:
        return result
    if shop_item_resolver is None:
        if not md.music_shop_items:
            raise UnconfirmedMappingError(
                "楽曲購入の music->shopItem 対応表が無いマスター環境のため"
                "実行できません。shopItems を含むマスターを使うか、"
                "resolver を注入してください")
        shop_item_resolver = md.shop_resolver()
    targets = plan.candidate_music_ids[:limit] if limit else plan.candidate_music_ids
    for music_id in targets:
        resolved = shop_item_resolver(music_id)
        if resolved is None:
            result["executed"].append(("unresolved", music_id, 0))
            continue
        shop_id, item_id = resolved
        client.shop_buy(user_id, shop_id, item_id)
        result["executed"].append(("shop_buy", music_id, item_id))
    return result


@dataclass
class CrystalPoolReport:
    current_jewel: int | None
    story_unit_special: int
    story_event_live: int
    story_archive_unconfirmed: int
    card_episodes_unconfirmed: int
    challenge_remaining: int
    rank_remaining: int
    presents_unreceived_jewel: int
    missions_achieved_unreceived: int
    notes: list[str] = field(default_factory=list)

    @property
    def total_confirmed(self) -> int:
        return (self.story_unit_special + self.story_event_live
                + self.challenge_remaining + self.rank_remaining
                + self.presents_unreceived_jewel)

    @property
    def total_with_unconfirmed(self) -> int:
        return (self.total_confirmed + self.story_archive_unconfirmed
                + self.card_episodes_unconfirmed)


def crystal_pool(suite: dict, md: MasterData) -> CrystalPoolReport:
    """残り報酬プールを Suite 実データから計算する (純関数)。

    土台の総量は REPORT.md §8 の実測値 (ストーリー 103,770 / カード 106,575 /
    チャレンジ 119,600) と一致することを tests で検証する。
    """
    plan = enumerate_unread_stories(suite, md)
    unit_special = sum(t.jewel for t in plan.tasks
                       if t.story_type in (STORY_UNIT, STORY_SPECIAL))
    event_live = sum(t.jewel for t in plan.tasks
                     if t.story_type == STORY_EVENT)
    archive = sum(t.jewel for t in plan.tasks if t.via_archive)
    card = sum(t.jewel for t in plan.tasks if t.story_type == STORY_CARD)

    achieved: dict[int, int] = {}
    for r in suite.get("userChallengeLiveSoloHighScoreRewards", []) or []:
        cid = r.get("characterId")
        if cid is not None:
            achieved[cid] = max(achieved.get(cid, 0), r.get("highScore", 0))
    challenge = md.challenge_jewel_above(achieved)

    rank = (suite.get("userGamedata", {}) or {}).get("rank", 0)
    rank_remaining = md.rank_jewel_above(rank)

    presents = sum(p.get("resourceQuantity", 0)
                   for p in suite.get("userPresents", []) or []
                   if p.get("resourceType") == "jewel")
    missions = sum(1 for m in suite.get("userMissionStatuses", []) or []
                   if m.get("missionStatus") == "achieved")

    notes = [
        "イベントアーカイブ読破で jewel が同額付くかは要実通信確認 (REPORT.md §7-b)",
        "カードエピソードは所持カード分のみ計上。解放素材コストは未確定",
        "チャレンジ報酬はハイスコア到達が前提 (デッキ育成なしでは届かない分を含む)",
        "エリア会話の報酬 (10個/件説) はマスターに無いため本計算に含めていない",
        "ライブミッション等の期間制・繰り返し報酬は一回性プールではないため含めていない",
    ]
    if not achieved:
        notes.append("Suite にチャレンジ実績が無いため、チャレンジ分は全量を残量として計上")
    return CrystalPoolReport(
        current_jewel=suite_jewel(suite),
        story_unit_special=unit_special, story_event_live=event_live,
        story_archive_unconfirmed=archive, card_episodes_unconfirmed=card,
        challenge_remaining=challenge, rank_remaining=rank_remaining,
        presents_unreceived_jewel=presents,
        missions_achieved_unreceived=missions, notes=notes)


# ---------------------------------------------------------------- engine facade


class Engine:
    """Bot から使う窓口。config.live でなければクライアントはモックになる。"""

    def __init__(self, config: EngineConfig | None = None,
                 master: MasterData | None = None, client=None):
        self.config = config or EngineConfig.from_env()
        self.master = master or load_master()
        self.client = client or make_client(self.config, master=self.master)
        self.user_id: int | None = None
        if isinstance(self.client, MockClient):
            # ドライラン/モック時はモック垢の userId を既定にする
            try:
                self.user_id = self.client._suite["userGamedata"]["userId"]
            except Exception:
                pass

    # --- account ---
    def register_account(self) -> dict:
        """新規登録。WAF で止まれば NeedHumanAction がそのまま上がる。"""
        resp = self.client.register()
        if isinstance(resp, dict) and resp.get("userId"):
            self.user_id = resp["userId"]
        return resp

    def authenticate(self, user_id: int, credential: str) -> dict:
        self.client.auth(user_id, credential)
        self.user_id = user_id
        return self.fetch_suite()

    def inherit_login(self, inherit_id: str, password: str) -> dict:
        raise UnconfirmedFlowError(
            "引き継ぎ実行 (POST inherit/user/{id}) は JWT 検証トークンの署名鍵が "
            "未確定のため未実装です (REPORT.md §4.1)。確定後に実装します")

    def fetch_suite(self, user_id: int | None = None) -> dict:
        uid = user_id if user_id is not None else self.user_id
        if uid is None:
            raise ProsekaError("user_id が未設定です (先に register/authenticate が必要)")
        return self.client.fetch_suite(uid)

    # --- menus ---
    def story_read_all(self, suite: dict | None = None, **kwargs) -> StoryRunResult:
        suite = suite if suite is not None else self.fetch_suite()
        return story_read_all(self.client, self.user_id, suite, self.master,
                              self.config, **kwargs)

    def live_clear(self, **kwargs) -> LiveOutcome:
        return live_clear(self.client, self.user_id, self.master, self.config, **kwargs)

    def live_clear_all_plan(self, suite: dict | None = None, *, mode: str = MODE_CLEAR):
        suite = suite if suite is not None else self.fetch_suite()
        return plan_live_clear_all(suite, self.master, mode=mode)

    def reward_collect(self, suite: dict | None = None, **kwargs) -> dict:
        suite = suite if suite is not None else self.fetch_suite()
        return reward_collect(self.client, self.user_id, suite, self.config, **kwargs)

    def music_purchase(self, suite: dict | None = None, **kwargs) -> dict:
        suite = suite if suite is not None else self.fetch_suite()
        kwargs.setdefault("dry_run", self.config.dry_run)
        return music_purchase(self.client, self.user_id, suite, self.master, **kwargs)

    def crystal_pool(self, suite: dict | None = None) -> CrystalPoolReport:
        suite = suite if suite is not None else self.fetch_suite()
        return crystal_pool(suite, self.master)


# ================================================================ お店ボット向けの実行窓口
# bot.py からは run_existing_job / run_new_job だけを呼ぶ（ボク殺 boku_engine と同じ形）。
# 戻り値は {"ok": bool, "status": str, "dry_run": bool, "menus": {menu: {...}}, "detail": str}。
# LIVE でない間はモックで実行して結果を返す（dry_run=True を必ず付ける＝本物と誤認させない）。

STATUS_DONE = "done"
STATUS_NEEDS_HUMAN = "needs_human"            # CAPTCHA / AWS WAF（人間が解いたトークンが要る）
STATUS_INHERIT_UNCONFIRMED = "inherit_unconfirmed"   # 引き継ぎ実行が未確定（JWT 署名鍵）
STATUS_SCORE_BASIS_UNSET = "score_basis_unset"       # スコア根拠が未設定
STATUS_FC_DISABLED = "fc_disabled"                   # 全曲FCの受付OFF（PROSEKA_FC_ON 未設定）
STATUS_MASTER_MISSING = "master_missing"             # マスターJSONが置かれていない
STATUS_FAILED = "failed"

# お店のメニューID（discord_free/proseka.py の MENUS と一致させる）
MENU = ("story_all", "crystal_collect", "live_clear_all", "live_fc_all",
        "music_purchase_all", "reward_collect", "pool_check", "new_account")


def live_on() -> bool:
    """実通信ゲート（既定OFF）。ON のときだけ実ゲームサーバーと通信する。"""
    return os.environ.get(LIVE_ENV, "") == "1"


def auto_run() -> bool:
    """お店ボットが入金後に自動でジョブを回すか（既定OFF＝オーナー手作業待ち）。

    自動で回しても、PROSEKA_LIVE が OFF の間はモック実行（ドライラン）になり、
    結果には必ず dry_run=True が付く。
    """
    return os.environ.get("PROSEKA_ENGINE_ON", "") == "1"


def fc_enabled() -> bool:
    """全曲FCの受付スイッチ（既定OFF）。サーバー側スコア突合の小規模検証が
    済むまで ON にしない（DESIGN.md §6 の検証ゲート）。"""
    return os.environ.get("PROSEKA_FC_ON", "") == "1"


def waf_token_path() -> Path:
    """人間が解いた aws-waf-token の受け渡しファイル（ジョブ記録には保存しない）。"""
    env = os.environ.get("PROSEKA_WAF_TOKEN_FILE")
    if env:
        return Path(env).expanduser()
    return Path.home() / "catsdaiko-host" / "data" / "proseka_waf_token.txt"


def save_waf_token(token: str, path: Path | None = None) -> Path:
    p = path or waf_token_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(str(token or "").strip(), encoding="utf-8")
    p.chmod(0o600)
    return p


def load_waf_token(path: Path | None = None) -> str | None:
    p = path or waf_token_path()
    if p.exists():
        t = p.read_text(encoding="utf-8").strip()
        return t or None
    return None


def _result(status: str, *, dry_run: bool, menus: dict | None = None, detail: str = "",
            **extra) -> dict:
    r = {"ok": status == STATUS_DONE, "status": status, "dry_run": dry_run,
         "menus": menus or {}, "detail": detail}
    r.update(extra)
    return r


def _check_menus(menus, kind: str) -> str:
    """メニュー検証。問題があれば status 文字列、なければ ""。"""
    picked = [m for m in MENU if m in (menus or [])]
    if not picked:
        return STATUS_FAILED
    if "live_fc_all" in picked and not fc_enabled():
        return STATUS_FC_DISABLED
    if kind == "existing" and "new_account" in picked:
        return STATUS_FAILED
    if kind == "new" and "new_account" not in picked:
        return STATUS_FAILED
    return ""


def _apply_menus(engine: "Engine", menus, suite: dict) -> tuple[dict, str]:
    """メニューを順に適用する（モック/LIVE 共通）。戻り値は (内訳, 全体の status)。

    1つでも安全停止（スコア根拠なし等）になったら、そこで止めて status を返す。
    """
    out: dict = {}
    cfg = engine.config
    is_mock = isinstance(engine.client, MockClient)
    run = not cfg.dry_run or is_mock   # モック相手なら最後まで実行する（結果は dry_run 扱い）
    for menu in [m for m in MENU if m in menus]:
        try:
            if menu == "new_account":
                out[menu] = {"note": "アカウント作成は呼び出し側で実施"}
            elif menu == "story_all":
                res = engine.story_read_all(suite, dry_run=not run)
                out[menu] = {"executed": res.executed, "planned": len(res.plan.tasks),
                             "jewel_expected": res.plan.expected_jewel,
                             "jewel_expected_unconfirmed": res.plan.expected_jewel_unconfirmed,
                             "jewel_gained": res.jewel_gained, "status": res.status}
                if res.status == "needs_human":
                    return out, STATUS_NEEDS_HUMAN
                if res.status not in ("done", "planned"):
                    return out, STATUS_FAILED
            elif menu == "crystal_collect":
                pool = engine.crystal_pool(suite)
                story = engine.story_read_all(suite, dry_run=not run)
                suite = engine.fetch_suite()
                rewards = engine.reward_collect(suite, dry_run=not run)
                out[menu] = {"pool_confirmed": pool.total_confirmed,
                             "pool_with_unconfirmed": pool.total_with_unconfirmed,
                             "story_executed": story.executed,
                             "rewards_executed": len(rewards.get("executed") or [])}
                if story.status == "needs_human":
                    return out, STATUS_NEEDS_HUMAN
            elif menu == "reward_collect":
                res = engine.reward_collect(suite, dry_run=not run)
                plan = res["plan"]
                out[menu] = {"presents": len(plan.present_ids), "present_jewel": plan.present_jewel,
                             "missions": len(plan.mission_ids),
                             "executed": len(res.get("executed") or [])}
            elif menu == "music_purchase_all":
                resolver = engine.master.shop_resolver() if engine.master.music_shop_items else None
                res = engine.music_purchase(suite, dry_run=not run,
                                            shop_item_resolver=resolver)
                plan = res["plan"]
                bought = [e for e in res.get("executed") or [] if e[0] == "shop_buy"]
                unresolved = [e for e in res.get("executed") or [] if e[0] == "unresolved"]
                out[menu] = {"candidates": len(plan.candidate_music_ids),
                             "bought": len(bought), "unresolved": len(unresolved),
                             "mapping_ready": resolver is not None}
            elif menu in ("live_clear_all", "live_fc_all"):
                mode = MODE_FC if menu == "live_fc_all" else MODE_CLEAR
                plan = engine.live_clear_all_plan(suite, mode=mode)
                done = 0
                for item in plan:
                    engine.live_clear(music_id=item["music_id"], difficulty=item["difficulty"],
                                      mode=mode, dry_run=not run)
                    done += 1
                out[menu] = {"planned": len(plan), "done": done, "mode": mode}
            elif menu == "pool_check":
                pool = engine.crystal_pool(suite)
                out[menu] = {"current_jewel": pool.current_jewel,
                             "pool_confirmed": pool.total_confirmed,
                             "pool_with_unconfirmed": pool.total_with_unconfirmed}
            suite = engine.fetch_suite()
        except NeedHumanAction as e:
            out[menu] = {"error": str(e)}
            return out, STATUS_NEEDS_HUMAN
        except ScoreBasisError as e:
            out[menu] = {"error": str(e)}
            return out, STATUS_SCORE_BASIS_UNSET
        except UnconfirmedMappingError as e:
            out[menu] = {"error": str(e)}
            return out, STATUS_FAILED
    return out, STATUS_DONE


def _make_engine(config: EngineConfig | None = None) -> "Engine":
    cfg = config or EngineConfig.from_env()
    if not cfg.live:
        # モック実行では実サーバーへの礼儀間隔は不要（入れると数千件で何時間もかかる）。
        # LIVE のときだけ config の間隔（既定1秒）を守る。
        import dataclasses as _dc
        cfg = _dc.replace(cfg, request_interval_sec=0.0)
    try:
        md = load_master()
    except (OSError, ValueError, KeyError) as e:
        raise ProsekaError(f"master_missing: {e}") from e
    return Engine(config=cfg, master=md)


def run_existing_job(inherit_id: str, password: str, menus, *,
                     config: EngineConfig | None = None) -> dict:
    """既存アカウントの代行（ボット側から呼ぶ窓口）。

    LIVE の間は引き継ぎ実行が未確定（JWT 署名鍵）のため inherit_unconfirmed で
    安全に止まる。LIVE でない間はモックで最後まで回し、dry_run=True で返す。
    引き継ぎ情報（inherit_id/password）は結果に含めない。
    """
    cfg = config or EngineConfig.from_env()
    bad = _check_menus(menus, "existing")
    if bad:
        return _result(bad, dry_run=cfg.dry_run,
                       detail="全曲FCは検証中のため受付を停止しています" if bad == STATUS_FC_DISABLED else "メニューの組み合わせが正しくありません")
    if cfg.live:
        try:
            engine = _make_engine(cfg)
            engine.inherit_login(str(inherit_id), str(password))
        except UnconfirmedFlowError as e:
            return _result(STATUS_INHERIT_UNCONFIRMED, dry_run=False, detail=str(e))
        except NeedHumanAction as e:
            return _result(STATUS_NEEDS_HUMAN, dry_run=False, detail=str(e))
        except ProsekaError as e:
            return _result(STATUS_MASTER_MISSING if str(e).startswith("master_missing") else STATUS_FAILED,
                           dry_run=False, detail=str(e))
        except Exception as e:  # noqa: BLE001  実クライアントの読み込み失敗なども安全に止める
            return _result(STATUS_FAILED, dry_run=False, detail=f"{type(e).__name__}: {e}")
    else:
        try:
            engine = _make_engine(cfg)
        except ProsekaError as e:
            return _result(STATUS_MASTER_MISSING, dry_run=True, detail=str(e))
        engine.authenticate(engine.user_id, "mock-credential")
    suite = engine.fetch_suite()
    out, status = _apply_menus(engine, [m for m in menus if m != "new_account"], suite)
    return _result(status, dry_run=cfg.dry_run, menus=out,
                   detail="" if status == STATUS_DONE else f"status={status}")


def run_new_job(menus, *, config: EngineConfig | None = None) -> dict:
    """新規アカウント作成＋メニュー適用（ボット側から呼ぶ窓口）。

    LIVE では登録が AWS WAF CAPTCHA で止まることが実測済み（REPORT2.md）。
    その場合は needs_human を返し、人間が解いたトークンの提出を待つ。
    作成できても引き継ぎパスワードの設定（inherit 設定API）は未確定のため、
    結果には inherit_setup_pending=True を付け、お渡しはオーナー確認に回す。
    """
    cfg = config or EngineConfig.from_env()
    bad = _check_menus(menus, "new")
    if bad:
        return _result(bad, dry_run=cfg.dry_run,
                       detail="全曲FCは検証中のため受付を停止しています" if bad == STATUS_FC_DISABLED else "メニューの組み合わせが正しくありません")
    try:
        engine = _make_engine(cfg)
    except ProsekaError as e:
        return _result(STATUS_MASTER_MISSING, dry_run=cfg.dry_run, detail=str(e))
    except Exception as e:  # noqa: BLE001
        return _result(STATUS_FAILED, dry_run=cfg.dry_run, detail=f"{type(e).__name__}: {e}")
    if not cfg.live and os.environ.get("PROSEKA_SIMULATE_WAF") == "1" and isinstance(engine.client, MockClient):
        engine.client.simulate_waf_on_register = True   # テスト/訓練用: WAF 停止を再現する
    try:
        resp = engine.register_account()
    except NeedHumanAction as e:
        return _result(STATUS_NEEDS_HUMAN, dry_run=cfg.dry_run, detail=str(e))
    except ProsekaError as e:
        return _result(STATUS_FAILED, dry_run=cfg.dry_run, detail=str(e))
    user_id = resp.get("userId") if isinstance(resp, dict) else None
    suite = engine.fetch_suite()
    rest = [m for m in menus if m != "new_account"]
    out, status = _apply_menus(engine, rest, suite) if rest else ({}, STATUS_DONE)
    out = {"new_account": {"user_id": user_id}, **out}
    return _result(status, dry_run=cfg.dry_run, menus=out,
                   detail="" if status == STATUS_DONE else f"status={status}",
                   user_id=user_id, password="", inherit_setup_pending=True)
