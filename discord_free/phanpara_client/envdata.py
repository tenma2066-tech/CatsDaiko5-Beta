"""EnvironmentData（復号済み env-version JSON）の読み込み。

置き場所はリポジトリ外（既定 ~/catsdaiko-host/phanpara/environment_data.json、
権限600。PHANPARA_HOME / PHANPARA_ENV_FILE で変更可）。中身には秘密の鍵素材
（asset_aes_key / asset_client_secret_key）が含まれるため、このローダーは
API クライアントに必要な非秘密のルーティング情報だけを公開し、秘密の値は
表示・記録しない。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from pathlib import Path


def phanpara_home() -> Path:
    """ファンパレエンジンの作業フォルダ（リポジトリ外・Mac 本番側）。

    api_key.bin / environment_data.json / masters キャッシュ / 注文ごとの
    トークンストアを置く。PHANPARA_HOME で変更できる（テスト用）。"""
    return Path(os.environ.get(
        "PHANPARA_HOME", Path.home() / "catsdaiko-host" / "phanpara"))


def default_env_file() -> Path:
    return Path(os.environ.get(
        "PHANPARA_ENV_FILE", phanpara_home() / "environment_data.json"))

# Keys that must never be copied into logs / reports / other files.
SECRET_KEYS = ("asset_aes_key", "asset_client_secret_key")


@dataclass(frozen=True)
class EnvironmentData:
    app_version: str
    platform_type: int
    api_base_url: str
    master_base_url: str
    asset_url: str
    asset_version: str
    raw: dict  # full dict kept in-memory only; do not serialise wholesale

    @classmethod
    def load(cls, path: Path | str | None = None) -> "EnvironmentData":
        p = Path(path) if path else default_env_file()
        with open(p, encoding="utf-8") as fh:
            data = json.load(fh)
        return cls(
            app_version=str(data["app_version"]),
            platform_type=int(data["platform_type"]),
            api_base_url=str(data["api_base_url"]).rstrip("/"),
            master_base_url=str(data["master_base_url"]).rstrip("/"),
            asset_url=str(data.get("asset_url", "")).rstrip("/"),
            asset_version=str(data.get("asset_version", "")),
            raw=data,
        )

    def with_platform(
        self, platform_type: int, asset_version: str | None = None
    ) -> "EnvironmentData":
        """Copy viewed as a different platform (e.g. 1 = AppStore).

        REPORT4 §5.1: the platform_type=1 (iOS) env file decrypts to the
        SAME api_base_url / master_base_url / asset_url as Android; only
        platform_type and asset_version differ (iOS asset_version 1105
        vs Android 1205 at v4.0.0). So when no separate iOS env file is
        at hand, deriving one from the Android env is exact for routing.
        Pass the decrypted iOS env file to load() instead whenever it is
        available.
        """
        return replace(
            self,
            platform_type=int(platform_type),
            asset_version=(
                asset_version if asset_version is not None else self.asset_version
            ),
        )

    def public_summary(self) -> dict:
        """Non-secret fields only — safe to print."""
        return {
            "app_version": self.app_version,
            "platform_type": self.platform_type,
            "api_base_url": self.api_base_url,
            "master_base_url": self.master_base_url,
            "asset_url": self.asset_url,
            "asset_version": self.asset_version,
        }
