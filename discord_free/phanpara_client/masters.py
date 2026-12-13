"""マスタデータのキャッシュ取得とテーブル索引。

マスタは認証後に /master-groups → 静的ファイル（CRYPT＋gzip）で取得する
（実証済み 2026-12-13）。取得済み JSON はリポジトリ外の作業フォルダ
（PHANPARA_HOME/masters/）に置き、テーブル名で引けるよう索引を作る。
ファイル名はグループ名でもハッシュ名でもよい（中身のキーで索引する）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

# ランナーが使うテーブル。これが揃っていればキャッシュ再取得はしない。
NEEDED_TABLES = (
    "MainQuestMasters", "MainQuestContentMasters",
    "MainQuestBattleContentMasters", "MainQuestLocationMasters",
    "MainQuestChapterMasters", "MainExtraQuestMasters",
    "TowerStageMasters", "TowerExtraStageMasters",
    "TowerSecretStageMasters", "AttributeBattleStageMasters",
    "SpecialQuestMasters", "MissionStepMasters",
    "EventMissionStepMasters", "PlayerLevelMasters",
    "ApRequiredCurrencyMasters", "CampaignMasters",
)


class MasterCache:
    def __init__(self, cache_dir: Path):
        self.dir = Path(cache_dir)
        self._index: dict[str, str] | None = None   # テーブル名 -> ファイル名
        self._tables: dict[str, list] = {}

    # -- 索引 -------------------------------------------------------------
    def _index_path(self) -> Path:
        return self.dir / "index.json"

    def _build_index(self) -> dict[str, str]:
        index: dict[str, str] = {}
        if self.dir.is_dir():
            for path in sorted(self.dir.glob("*.json")):
                if path.name == "index.json":
                    continue
                try:
                    data = json.loads(path.read_text())
                except Exception:  # noqa: BLE001  壊れたキャッシュは無視
                    continue
                if isinstance(data, dict):
                    for key, value in data.items():
                        if isinstance(value, list):
                            index.setdefault(key, path.name)
        return index

    def index(self) -> dict[str, str]:
        if self._index is None:
            saved = None
            try:
                saved = json.loads(self._index_path().read_text())
            except Exception:  # noqa: BLE001
                saved = None
            if isinstance(saved, dict) and all(
                    (self.dir / name).exists() for name in saved.values()):
                self._index = {str(k): str(v) for k, v in saved.items()}
            else:
                self._index = self._build_index()
                self._save_index()
        return self._index

    def _save_index(self) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._index_path().write_text(
                json.dumps(self._index or {}, ensure_ascii=False))
        except Exception:  # noqa: BLE001  索引は作り直せるので失敗してもよい
            pass

    def missing(self) -> list[str]:
        index = self.index()
        return [t for t in NEEDED_TABLES if t not in index]

    def table(self, name: str) -> list:
        if name not in self._tables:
            filename = self.index().get(name)
            if not filename:
                raise RuntimeError(f"マスタテーブル {name} がキャッシュにありません")
            data = json.loads((self.dir / filename).read_text())
            rows = data.get(name) if isinstance(data, dict) else None
            if not isinstance(rows, list):
                raise RuntimeError(f"マスタテーブル {name} の形が想定と違います")
            self._tables[name] = rows
        return self._tables[name]

    # -- 取得 -------------------------------------------------------------
    def ensure(self, client, log=lambda *a: None) -> None:
        """必要なテーブルが揃っていなければ全グループを取得して保存する。

        初回だけ重い（168グループ・約65MB）。2回目以降はキャッシュを使う。
        ゲーム更新でテーブルが増えた場合も不足分を検知して取り直す。"""
        if not self.missing():
            return
        log("masters fetch start (cache missing:", self.missing(), ")")
        result = client.master_groups()
        self.dir.mkdir(parents=True, exist_ok=True)
        for group in result.groups:
            plain = client.fetch_master_file(group, result.encryption_key)
            path = self.dir / f"{group.name}.json"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(plain)
        self._index = None
        self._tables = {}
        still = self.missing()
        if still:
            raise RuntimeError(f"マスタ取得後も不足しています: {still}")
        log("masters fetch done")
