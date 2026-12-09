"""👹 ボク殺3（君の目的は僕を殺すこと3）代行エンジン：セーブの復元・編集・再バックアップ。

- 解析・検証済みの試作ライブラリ（別リポジトリで作成・フェーズ4まで完了）を、このリポジトリ用に
  1ファイルへ移植したもの。根拠は試作側の REPORT2 / REPORT3 / REPORT4。
- ゲームのバックアップサーバーと実際に通信するのは、このファイルの BackupApiClient だけ。
  テストからは make_client / run_*_job の client 差し替えで偽物を使う（本物には接続しない）。
- 実行の安全策（jobops）：restore で取得した原本は、編集の前にジョブフォルダへ即保管する。
  再 backup の失敗時だけでなく、編集の失敗時も原本で復旧を試みる。再 backup 成功後にだけ、
  任意で update_to_used を呼ぶ（既定オフ）。
- マスター（下僕・アーティファクト・素材・スキル）は discord_free/boku_master/ に同梱し、
  環境変数 BOKU_MASTER_DIR があればそちらを優先する。
"""
from __future__ import annotations

import base64
import copy
import json
import os
import secrets
import struct
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import requests


# ================================================================ セーブのモデル（backup_data）
TYPE_BOOL = "bool"
TYPE_INT = "int"
TYPE_BIGINTEGER = "BigInteger"
TYPE_FLOAT = "float"
TYPE_STRING = "string"
TYPE_DATETIME = "DateTime"
TYPE_STRING_LIST = "List<string>"
TYPE_INT_LIST = "List<int>"
TYPE_BOOL_LIST = "List<bool>"


def entry(type_: str, value: Any) -> dict:
    return {"type": type_, "value": value}


def int_entry(value: int) -> dict:
    return entry(TYPE_INT, int(value))


def string_entry(value: str) -> dict:
    return entry(TYPE_STRING, str(value))


def bigint_entry(value: int) -> dict:
    # BigInteger は JSON 上は文字列として保持する (ゲーム側も文字列保存が基本設計)
    return entry(TYPE_BIGINTEGER, str(int(value)))


def encode_backup_data(save: dict) -> str:
    """辞書 -> backup_data 文字列 (Base64)。ゲーム側 EncodeJson と同一手順。"""
    text = json.dumps(save, ensure_ascii=False, separators=(",", ":"))
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def decode_backup_data(backup_data: str) -> dict:
    """backup_data 文字列 -> 辞書。ゲーム側 DecodeJson と同一手順。"""
    text = base64.b64decode(backup_data).decode("utf-8")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("backup_data is not a JSON object")
    return data


class SaveData:
    """バックアップ対象セーブ全体 (キー -> {type, value}) の編集用ラッパー。"""

    def __init__(self, data: dict | None = None):
        self.data: dict = copy.deepcopy(data) if data else {}

    # --- 基本操作 ---
    def has(self, key: str) -> bool:
        return key in self.data

    def get(self, key: str, default: Any = None) -> Any:
        e = self.data.get(key)
        return default if e is None else e.get("value", default)

    def get_entry(self, key: str) -> dict | None:
        return self.data.get(key)

    def set_entry(self, key: str, e: dict) -> None:
        self.data[key] = e

    def set_int(self, key: str, value: int) -> None:
        self.data[key] = int_entry(value)

    def set_string(self, key: str, value: str) -> None:
        self.data[key] = string_entry(value)

    def set_bigint(self, key: str, value: int) -> None:
        self.data[key] = bigint_entry(value)

    def set_bool(self, key: str, value: bool) -> None:
        self.data[key] = entry(TYPE_BOOL, bool(value))

    def set_datetime(self, key: str, value: str) -> None:
        """DateTime エントリ。value は .NET DateTime.TryParse で読める文字列にする。

        復元側 (EasySaveJsonConverter.FromJson) が DateTime.TryParse(文字列) で
        読むことはフェーズ4で確定。書き出し側の正確な書式 (ToString の文化依存
        形式) は未確認のため、TryParse 可能な ISO 8601 形式で書く (推測)。
        """
        self.data[key] = entry(TYPE_DATETIME, str(value))

    def delete(self, key: str) -> None:
        self.data.pop(key, None)

    def keys(self):
        return self.data.keys()

    # --- シリアライズ ---
    def to_backup_data(self) -> str:
        return encode_backup_data(self.data)

    @classmethod
    def from_backup_data(cls, backup_data: str) -> "SaveData":
        return cls(decode_backup_data(backup_data))

    def __repr__(self) -> str:
        return f"SaveData({len(self.data)} keys)"

# ================================================================ セーブキー定義
# --- 固定キー (確定) ---
USER_ID = "USER_ID_SAVE_KEY"                       # int: 9桁 user_id 本体
USER_ID_BACKUP_COPY = "CURRENT_PLAYER_STAGE_COUNT_SAVE_KEY"  # int: user_id + OFFSET (控え)
USER_ID_BACKUP_OFFSET = 113586794
BACKUP_KEY = "BACKUP_KEY"                          # string: backup_key (GUID)
GAME_MONEY = "GAME_MONEY_STRING_SAVE_KEY"          # GameMoney のキー接頭辞 (下記 game_money_key 参照)
CURRENT_STAGE = "CURRENT_STAGE_SAVE_KEY"           # int
MAX_STAGE = "MAX_STAGE_SAVE_KEY"                   # int
CURRENT_DUNGEON_ID = "CURRENT_DUNGEON_ID_SAVE_KEY"  # int: 現在のダンジョンID (既定はマスター is_default の 1)
AUTO_BACKUP_DATE = "AUTO_BACKUP_DATE"              # DateTime: 最終自動バックアップ日時
SKILL_SAVE_DATA_LIST = "SKILL_SAVE_DATA_LIST_SAVE_KEY"  # 接頭辞。実キーは末尾に dungeonId が付く

# --- GameMoney (フェーズ4で確定) ---
# GameMoney.GetSaveKey(type, dungeonId):
#   "GAME_MONEY_STRING_SAVE_KEY" + type名 + (MONEY/DUNGEON_PT のときだけ dungeonId の10進文字列)
# 値の保存は SaveWrapper.SetBigInteger = SetString(10進文字列)。
# よって backup_data 上は {"type": "string", "value": "<10進文字列>"} になる。
# リソース名対応 (StringMaster DEFINE_* / CommonRewardManager の付与分岐で確定):
#   ルビー = CRYSTAL リソース = GameMoney.TYPE.IAP_ITEM
#   時のかけら = RELIC / 神玉 = GOD_BALL / コイン = MONEY / イベントポイント = DUNGEON_PT
GAME_MONEY_TYPES = ("NONE", "MONEY", "IAP_ITEM", "RELIC", "GOD_JUICE", "DUNGEON_PT", "GOD_BALL", "VIP_PT")
_GAME_MONEY_DUNGEON_SUFFIX = ("MONEY", "DUNGEON_PT")
DEFAULT_DUNGEON_ID = 1  # DungeonMaster is_default=1 の dungeon_id (確定)

def game_money_key(money_type: str, dungeon_id: int = DEFAULT_DUNGEON_ID) -> str:
    if money_type not in GAME_MONEY_TYPES:
        raise ValueError(f"unknown GameMoney type: {money_type}")
    key = GAME_MONEY + money_type
    if money_type in _GAME_MONEY_DUNGEON_SUFFIX:
        key += str(int(dungeon_id))
    return key

# VIP: vip_pt は GameMoney.TYPE.VIP_PT として蓄積され、VipMaster の閾値でランクが決まる (確定)。
# ランク10 の閾値は VipMaster より 20000。
VIP_RANK_MAX = 10
VIP_PT_FOR_RANK = {0: 0, 1: 100, 2: 500, 3: 1000, 4: 2000, 5: 3000, 6: 5000, 7: 8000, 8: 10000, 9: 15000, 10: 20000}

# --- パック購入回数 (フェーズ4で確定) ---
# IAPManager.GetPurchaseCountSaveKey(productId) = "purchaseCount_" + productId (int)
# ShopManager.IsPurchasedPackProduct はこの回数 (pack_purchasable_count 上限つき) で購入判定する。
def purchase_count_key(product_id: str) -> str:
    return f"purchaseCount_{product_id}"

# Android 側 product_id (IAPMaster product_id_an。count_sync_product_id があるものはそちらが実キー)
PRODUCT_VIDEO_BREAK = "com.fundoshiparade.bokukoro3jp.videobreakpack"    # 動画広告破壊
PRODUCT_INST_BREAK = "com.fundoshiparade.bokukoro3jp.instbreakpack"      # チラシ広告破壊
PRODUCT_BANNER_BREAK = "com.fundoshiparade.bokukoro3jp.bannerbreakpack"  # バナー広告破壊
PRODUCT_AUTO_LVUP = "com.fundoshiparade.bokukoro3jp.autolvup"            # レベルアップ自動
PRODUCT_DECK_PACK = "com.fundoshiparade.bokukoro3jp.deckpack"            # デッキ追加 (上限2回)
PRODUCT_MONTHLY = "com.fundoshiparade.bokukoro3jp.month"                 # 月額会員
PRODUCT_MONTHLY2 = "com.fundoshiparade.bokukoro3jp.month2"               # 超・月額会員

# レベルアップ自動パックの購入状態 (PlayerStatusManager、bool)
PLAYER_LV_UP_AUTO_PURCHASED_STATE = "PLAYER_LV_UP_AUTO_PURCHASED_STATE_SAVE_KEY"

# --- 月額会員 (ShopManager、フェーズ4で確定) ---
# 月額 (MONTHLY_BONUS 系): 状態 bool + 購入日 DateTime + 最終受取日 DateTime + 購入回数 int
MONTHLY_PURCHASED_STATE = "MONTHLY_BONUS_PURCHASED_STATE_SAVE_KEY"
MONTHLY_PURCHASED_DATE = "MONTHLY_BONUS_PURCHASED_DATE_SAVE_KEY"
MONTHLY_LAST_GET_DATE = "MONTHLY_BONUS_LAST_GET_DATE_SAVE_KEY"
MONTHLY_PURCHASE_COUNT = "MONTHLY_BONUS_PURCHASE_COUNT_SAVE_KEY"
# 超・月額 (MONTHLY_2 系)
MONTHLY2_PURCHASED_STATE = "MONTHLY_2_PURCHASED_STATE_SAVE_KEY"
MONTHLY2_PURCHASED_DATE = "MONTHLY_2_PURCHASED_DATE_SAVE_KEY"
MONTHLY2_LAST_GET_DATE = "MONTHLY_2_LAST_GET_DATE_SAVE_KEY"
MONTHLY2_PURCHASE_COUNT = "MONTHLY_2_PURCHASE_COUNT_SAVE_KEY"

# --- 動的キー (確定: 接頭辞 + IDの10進文字列を直接連結、区切りなし) ---
def servant_lv_key(servant_id: int) -> str:
    return f"SERVANT_LV_SAVE_KEY{servant_id}"

def servant_awake_lv_key(servant_id: int) -> str:
    return f"SERVANT_AWAKE_LV_SAVE_KEY{servant_id}"

def artifact_lv_key(artifact_id: int) -> str:
    return f"ARTIFACT_LV_SAVE_KEY{artifact_id}"

def material_num_key(material_id: int) -> str:
    return f"MATERIAL_NUM_SAVE_KEY{material_id}"

def player_lv_key(status_type: str, dungeon_id: int = DEFAULT_DUNGEON_ID) -> str:
    """【確定: フェーズ4】GetPlayerLvSaveKey = "PLAYER_LV_SAVE_KEY_" + type名 + "_" + dungeonId。

    status_type は PlayerStatusManager.PLAYER_STATUS_TYPE の列挙名 (attack / money / critical)。
    上限は PlayerStatusMaster より attack=579, money=99, critical=1。
    """
    return f"PLAYER_LV_SAVE_KEY_{status_type}_{int(dungeon_id)}"

PLAYER_LV_MAX = {"attack": 579, "money": 99, "critical": 1}

def skill_save_data_list_key(dungeon_id: int = DEFAULT_DUNGEON_ID) -> str:
    """【確定: フェーズ4】スキル保存キーは接頭辞 + dungeonId (区切りなし)。値は BinaryFormatter 文字列。"""
    return f"{SKILL_SAVE_DATA_LIST}{int(dungeon_id)}"

# PlayerPrefs 側 (端末ローカル、バックアップ対象外):
PLAYER_PREFS_USER_ID_KEY = "com.fundoshiparade.bokukoro3jp.user_id"  # "{userId}-{backupKey}"

# ================================================================ BinaryFormatter（NRBF・スキル専用）

# --- NRBF レコード種別 ---
REC_HEADER = 0x00
REC_CLASS_WITH_ID = 0x01
REC_CLASS_WITH_MEMBERS_AND_TYPES = 0x05
REC_BINARY_ARRAY = 0x07
REC_MEMBER_REFERENCE = 0x09
REC_OBJECT_NULL = 0x0A
REC_MESSAGE_END = 0x0B
REC_BINARY_LIBRARY = 0x0C
REC_OBJECT_NULL_MULTIPLE_256 = 0x0D
REC_OBJECT_NULL_MULTIPLE = 0x0E

# BinaryTypeEnum
BT_PRIMITIVE = 0
BT_STRING = 1
BT_OBJECT = 2
BT_OBJECT_ARRAY = 3
BT_CLASS = 6
BT_SYSTEM_CLASS = 7

# PrimitiveTypeEnum
PT_INT32 = 8

LIB_ASSEMBLY_CSHARP = "Assembly-CSharp"
LIB_MSCORLIB = "mscorlib"
ROOT_CLASS = "SkillSaveDataList"
ELEMENT_CLASS = "SkillSaveData"
LIST_TYPE_NAME = (
    "System.Collections.Generic.List`1[[SkillSaveData, Assembly-CSharp, "
    "Version=0.0.0.0, Culture=neutral, PublicKeyToken=null]]"
)
ELEMENT_FIELDS = ("skillFrameId", "skillNo", "skillId", "lv")


@dataclass
class SkillSaveData:
    skillFrameId: int
    skillNo: int
    skillId: int
    lv: int


@dataclass
class SkillSaveDataList:
    items: list = field(default_factory=list)
    capacity: int | None = None  # None なら書き出し時に自動決定


# ---------------------------------------------------------------- 書き出し
def _lp_string(s: str) -> bytes:
    raw = s.encode("utf-8")
    out = bytearray()
    n = len(raw)
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out) + raw


def _i32(v: int) -> bytes:
    return struct.pack("<i", v)


def serialize_skill_list(data: SkillSaveDataList) -> bytes:
    """SkillSaveDataList を NRBF バイト列にする。"""
    items = data.items
    size = len(items)
    if data.capacity is not None:
        capacity = data.capacity
    elif size == 0:
        capacity = 0
    else:
        capacity = max(4, 1 << (size - 1).bit_length())

    out = bytearray()
    # SerializationHeaderRecord: rootId=1, headerId=-1, version 1.0
    out.append(REC_HEADER)
    out += _i32(1) + _i32(-1) + _i32(1) + _i32(0)
    # BinaryLibrary: 2 = Assembly-CSharp, 3 = mscorlib
    out.append(REC_BINARY_LIBRARY)
    out += _i32(2) + _lp_string(LIB_ASSEMBLY_CSHARP)
    out.append(REC_BINARY_LIBRARY)
    out += _i32(3) + _lp_string(LIB_MSCORLIB)

    # ルートクラス SkillSaveDataList (objectId=1)
    out.append(REC_CLASS_WITH_MEMBERS_AND_TYPES)
    out += _i32(1)
    out += _lp_string(ROOT_CLASS)
    out += _i32(1)  # member count
    out += _lp_string("list")
    out.append(BT_CLASS)
    out += _lp_string(LIST_TYPE_NAME)
    out += _i32(3)  # list member の library
    out += _i32(2)  # このクラスの library
    # member "list" の値は続く List レコード (objectId=4) がインラインで担う

    # List<SkillSaveData> (objectId=4)
    out.append(REC_CLASS_WITH_MEMBERS_AND_TYPES)
    out += _i32(4)
    out += _lp_string(LIST_TYPE_NAME)
    out += _i32(3)  # member count
    out += _lp_string("_items") + _lp_string("_size") + _lp_string("_version")
    out.append(BT_OBJECT_ARRAY)
    out.append(BT_PRIMITIVE)
    out.append(BT_PRIMITIVE)
    out.append(PT_INT32)  # _size の追加情報
    out.append(PT_INT32)  # _version の追加情報
    out += _i32(3)  # このクラスの library
    # member 値は宣言順: _items (続く BinaryArray レコードがインラインで担う),
    # _size, _version (配列レコードの後ろに書く)

    # SkillSaveData[] (objectId=5)
    out.append(REC_BINARY_ARRAY)
    out += _i32(5)
    out.append(0)  # BinaryArrayTypeEnum.Single
    out += _i32(1)  # rank
    out += _i32(capacity)  # length
    out.append(BT_CLASS)
    out += _lp_string(ELEMENT_CLASS)
    out += _i32(2)  # 要素クラスの library
    next_id = 6
    for i, it in enumerate(items):
        if i == 0:
            out.append(REC_CLASS_WITH_MEMBERS_AND_TYPES)
            out += _i32(next_id)
            out += _lp_string(ELEMENT_CLASS)
            out += _i32(4)
            for name in ELEMENT_FIELDS:
                out += _lp_string(name)
            for _ in ELEMENT_FIELDS:
                out.append(BT_PRIMITIVE)
            for _ in ELEMENT_FIELDS:
                out.append(PT_INT32)
            out += _i32(2)
        else:
            out.append(REC_CLASS_WITH_ID)
            out += _i32(next_id)
            out += _i32(6)  # metadata id = 最初の要素の objectId
        out += _i32(it.skillFrameId) + _i32(it.skillNo) + _i32(it.skillId) + _i32(it.lv)
        next_id += 1
    # 残り容量分の null (配列レコードの一部)
    remaining = capacity - size
    if remaining == 1:
        out.append(REC_OBJECT_NULL)
    elif 2 <= remaining <= 255:
        out.append(REC_OBJECT_NULL_MULTIPLE_256)
        out.append(remaining)
    elif remaining > 255:
        out.append(REC_OBJECT_NULL_MULTIPLE)
        out += _i32(remaining)

    # 配列レコードが終わってから List の残りメンバを書く
    out += _i32(size)  # List._size
    out += _i32(size)  # List._version (便宜上 size と同値)

    out.append(REC_MESSAGE_END)
    return bytes(out)


def serialize_skill_list_b64(data: SkillSaveDataList) -> str:
    return base64.b64encode(serialize_skill_list(data)).decode("ascii")


# ---------------------------------------------------------------- 読み取り
class NrbfError(ValueError):
    pass


class _Reader:
    def __init__(self, buf: bytes):
        self.buf = buf
        self.pos = 0
        self.libraries: dict = {}
        self.objects: dict = {}
        self.class_infos: dict = {}  # metadataId -> class info

    def read_byte(self) -> int:
        if self.pos >= len(self.buf):
            raise NrbfError("unexpected EOF")
        b = self.buf[self.pos]
        self.pos += 1
        return b

    def read_i32(self) -> int:
        v = struct.unpack_from("<i", self.buf, self.pos)[0]
        self.pos += 4
        return v

    def read_lp_string(self) -> str:
        n = 0
        shift = 0
        while True:
            b = self.read_byte()
            n |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        raw = self.buf[self.pos:self.pos + n]
        self.pos += n
        return raw.decode("utf-8")

    def read_value(self, btype: int, extra):
        if btype == BT_PRIMITIVE:
            if extra != PT_INT32:
                raise NrbfError(f"unsupported primitive type {extra}")
            return self.read_i32()
        if btype in (BT_STRING, BT_OBJECT, BT_CLASS, BT_SYSTEM_CLASS, BT_OBJECT_ARRAY):
            return self.read_record()
        raise NrbfError(f"unsupported binary type {btype}")

    def read_class_body(self, info: dict, object_id: int):
        values = {}
        for name, btype, extra in info["members"]:
            values[name] = self.read_value(btype, extra)
        obj = {"__class__": info["name"], "__values__": values}
        self.objects[object_id] = obj
        return obj

    def read_record(self):
        rec = self.read_byte()
        if rec == REC_HEADER:
            self.read_i32()
            self.read_i32()
            self.read_i32()
            self.read_i32()
            return self.read_record()
        if rec == REC_BINARY_LIBRARY:
            lib_id = self.read_i32()
            self.libraries[lib_id] = self.read_lp_string()
            return self.read_record()
        if rec == REC_CLASS_WITH_MEMBERS_AND_TYPES:
            object_id = self.read_i32()
            name = self.read_lp_string()
            count = self.read_i32()
            names = [self.read_lp_string() for _ in range(count)]
            btypes = [self.read_byte() for _ in range(count)]
            extras = []
            for btype in btypes:
                if btype == BT_PRIMITIVE:
                    extras.append(self.read_byte())
                elif btype in (BT_CLASS, BT_SYSTEM_CLASS):
                    extras.append((self.read_lp_string(), self.read_i32()))
                else:
                    extras.append(None)
            library_id = self.read_i32()
            info = {
                "name": name,
                "members": list(zip(names, btypes, extras)),
                "library": self.libraries.get(library_id),
            }
            self.class_infos[object_id] = info
            return self.read_class_body(info, object_id)
        if rec == REC_CLASS_WITH_ID:
            object_id = self.read_i32()
            metadata_id = self.read_i32()
            info = self.class_infos.get(metadata_id)
            if info is None:
                raise NrbfError(f"unknown class metadata id {metadata_id}")
            return self.read_class_body(info, object_id)
        if rec == REC_BINARY_ARRAY:
            object_id = self.read_i32()
            array_type = self.read_byte()
            rank = self.read_i32()
            lengths = [self.read_i32() for _ in range(rank)]
            if array_type in (3, 4, 5):  # offset 系は lower bounds が続く
                for _ in range(rank):
                    self.read_i32()
            btype = self.read_byte()
            if btype in (BT_CLASS, BT_SYSTEM_CLASS):
                _ = (self.read_lp_string(), self.read_i32())
            elif btype == BT_PRIMITIVE:
                _ = self.read_byte()
            total = 1
            for ln in lengths:
                total *= ln
            elements = []
            nulls_left = 0
            while len(elements) < total:
                if nulls_left > 0:
                    elements.append(None)
                    nulls_left -= 1
                    continue
                peek = self.buf[self.pos] if self.pos < len(self.buf) else None
                if peek == REC_OBJECT_NULL:
                    self.pos += 1
                    elements.append(None)
                elif peek == REC_OBJECT_NULL_MULTIPLE_256:
                    self.pos += 1
                    nulls_left = self.read_byte()
                elif peek == REC_OBJECT_NULL_MULTIPLE:
                    self.pos += 1
                    nulls_left = self.read_i32()
                else:
                    elements.append(self.read_record())
            arr = {"__array__": elements, "__length__": lengths[0] if lengths else 0}
            self.objects[object_id] = arr
            return arr
        if rec == REC_MEMBER_REFERENCE:
            ref_id = self.read_i32()
            target = self.objects.get(ref_id)
            if target is None:
                raise NrbfError(f"dangling member reference {ref_id}")
            return target
        if rec == REC_OBJECT_NULL:
            return None
        raise NrbfError(f"unsupported record type 0x{rec:02x} at {self.pos - 1}")


def parse_skill_list(raw: bytes) -> SkillSaveDataList:
    """NRBF バイト列から SkillSaveDataList を復元する。"""
    r = _Reader(raw)
    root = r.read_record()
    if not isinstance(root, dict) or root.get("__class__") != ROOT_CLASS:
        raise NrbfError(f"root is not {ROOT_CLASS}: {root!r}")
    lst = root["__values__"].get("list")
    if not isinstance(lst, dict) or "__values__" not in lst:
        raise NrbfError("list member not found")
    vals = lst["__values__"]
    size = vals.get("_size")
    arr = vals.get("_items")
    if not isinstance(arr, dict) or "__array__" not in arr:
        raise NrbfError("_items array not found")
    elements = arr["__array__"]
    if isinstance(size, int):
        elements = elements[:size]
    items = []
    for el in elements:
        if el is None:
            continue
        if not isinstance(el, dict) or el.get("__class__") != ELEMENT_CLASS:
            raise NrbfError(f"unexpected element: {el!r}")
        v = el["__values__"]
        items.append(SkillSaveData(
            skillFrameId=int(v["skillFrameId"]),
            skillNo=int(v["skillNo"]),
            skillId=int(v["skillId"]),
            lv=int(v["lv"]),
        ))
    return SkillSaveDataList(items=items, capacity=arr["__length__"])


def parse_skill_list_b64(b64: str) -> SkillSaveDataList:
    try:
        raw = base64.b64decode(b64, validate=True)
    except Exception as e:
        raise NrbfError(f"not base64: {e}") from e
    return parse_skill_list(raw)

# ================================================================ 新規アカウント生成


BACKUP_VERSION = 1
PASSWORD_LENGTH = 8


@dataclass
class NewAccount:
    user_id: int
    backup_key: str

    @property
    def password(self) -> str:
        return self.backup_key[:PASSWORD_LENGTH]


def generate_user_id() -> int:
    """ゲーム本体は UnityEngine.Random。ここでは暗号論的乱数で等価な範囲を引く。"""
    return secrets.randbelow(900_000_000) + 100_000_000


def generate_account(user_id: int | None = None) -> NewAccount:
    return NewAccount(
        user_id=user_id if user_id is not None else generate_user_id(),
        backup_key=str(uuid.uuid4()),
    )


def password_from_backup_key(backup_key: str) -> str:
    if not backup_key:
        return ""
    return backup_key[:PASSWORD_LENGTH]


def build_initial_save(account: NewAccount) -> SaveData:
    """初回バックアップ時に実機が必ず用意する最小構成のセーブを組み立てる。

    根拠: GetUserId() が用意する2キー + GetOrCreateBackUpKey() が用意する BACKUP_KEY。
    本作の保存は遅延型 (各 Manager が必要時に既定値で読む) のため、不足キーは
    読み取り時に補われる設計。実機が初回セッションで書くキーの完全な一覧は未確認
    (REPORT2 §5.2)。ここでは確定している最小構成のみを置き、推測キーは入れない。
    """
    save = SaveData()
    save.set_int(USER_ID, account.user_id)
    save.set_int(USER_ID_BACKUP_COPY, account.user_id + USER_ID_BACKUP_OFFSET)
    save.set_string(BACKUP_KEY, account.backup_key)
    return save


def playerprefs_value(account: NewAccount) -> str:
    """端末ローカル PlayerPrefs に保存される結合文字列 "{userId}-{backupKey}" (参考用)。"""
    return f"{account.user_id}-{account.backup_key}"

# ================================================================ 代行メニューの編集処理


MASTER_DIR = os.environ.get(
    "BOKU_MASTER_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "boku_master"),
)


def _load_master_ids(filename: str) -> list[int]:
    path = os.path.join(MASTER_DIR, filename)
    with open(path, encoding="utf-8") as f:
        rows = json.load(f)
    ids = []
    for r in rows:
        for k in ("id", "servant_id", "artifact_id", "material_id", "skill_id", "master_id"):
            if k in r:
                ids.append(int(r[k]))
                break
    return ids


def servant_ids() -> list[int]:
    return _load_master_ids("servants.json")


def artifact_ids() -> list[int]:
    return _load_master_ids("artifacts.json")


def material_ids() -> list[int]:
    return _load_master_ids("materials.json")


def _current_dungeon_id(save: SaveData) -> int:
    """セーブ内の現在ダンジョンID。無ければ既定ダンジョン (is_default の 1)。"""
    v = save.get(CURRENT_DUNGEON_ID)
    return int(v) if v else DEFAULT_DUNGEON_ID


def _set_game_money(save: SaveData, money_type: str, amount: int, dungeon_id: int | None = None) -> str:
    did = _current_dungeon_id(save) if dungeon_id is None else int(dungeon_id)
    key = game_money_key(money_type, did)
    save.set_string(key, str(int(amount)))
    return key


# --- 確定メニュー (フェーズ2) ---
def apply_all_servants(save: SaveData, lv: int = 90, awake_lv: int = 10) -> int:
    """全下僕を Lv / 覚醒Lv にする。戻り値: 書き込んだ下僕数。

    注意: 「所持」判定が Lv キーの存在/値に依存することは構造からの推測
    (REPORT2 §5.3)。Lv>=1 で所持扱いになる前提。
    """
    ids = servant_ids()
    for sid in ids:
        save.set_int(servant_lv_key(sid), lv)
        save.set_int(servant_awake_lv_key(sid), awake_lv)
    return len(ids)


def apply_all_artifacts(save: SaveData, lv: int = 40) -> int:
    ids = artifact_ids()
    for aid in ids:
        save.set_int(artifact_lv_key(aid), lv)
    return len(ids)


def apply_all_materials(save: SaveData, num: int = 9999) -> int:
    ids = material_ids()
    for mid in ids:
        save.set_int(material_num_key(mid), num)
    return len(ids)


# --- GameMoney 系 (フェーズ4で確定) ---
def apply_coin(save: SaveData, amount: int, dungeon_id: int | None = None) -> str:
    """コイン (GameMoney MONEY)。キーは現在ダンジョンIDを含む。戻り値: 書いたキー。"""
    return _set_game_money(save, "MONEY", amount, dungeon_id)


def apply_ruby(save: SaveData, amount: int) -> str:
    """ルビー = CRYSTAL リソース = GameMoney IAP_ITEM (確定)。戻り値: 書いたキー。"""
    return _set_game_money(save, "IAP_ITEM", amount)


# リソース名 (ゲーム内表示) -> GameMoney TYPE
RESOURCE_TYPES = {
    "RELIC": "RELIC",          # 時のかけら
    "GOD_BALL": "GOD_BALL",    # 神玉
    "GOD_JUICE": "GOD_JUICE",  # ダンジョン系通貨 (表示名は未確定)
    "DUNGEON_PT": "DUNGEON_PT",  # イベントポイント (キーに dungeonId が付く)
    "CRYSTAL": "IAP_ITEM",     # ルビー
    "COIN": "MONEY",           # コイン
}


def apply_resource(save: SaveData, resource: str, amount: int, dungeon_id: int | None = None) -> str:
    """リソース系 (時のかけら/神玉 等) を GameMoney として書く。戻り値: 書いたキー。"""
    money_type = RESOURCE_TYPES.get(resource.upper())
    if money_type is None:
        raise ValueError(f"unknown resource: {resource}")
    return _set_game_money(save, money_type, amount, dungeon_id)


def apply_vip(save: SaveData, rank: int = 10) -> str:
    """VIPランクを指定する。vip_pt (GameMoney VIP_PT) を VipMaster の閾値に合わせる。

    既存の vip_pt が目標ランクの閾値より大きい場合は下げない (ランクが下がる編集を避ける)。
    戻り値: 書いたキー。
    """
    if rank not in VIP_PT_FOR_RANK:
        raise ValueError(f"VIP rank must be 0..{VIP_RANK_MAX}: {rank}")
    key = game_money_key("VIP_PT")
    current = save.get(key)
    target = VIP_PT_FOR_RANK[rank]
    if current is None or int(current) < target:
        save.set_string(key, str(target))
    return key


def apply_player_lv(save: SaveData, status_type: str = "attack", lv: int | None = None,
                    dungeon_id: int | None = None) -> str:
    """プレイヤーLv (基本攻撃力など)。キー形式は確定 (REPORT4 §1)。

    lv 未指定なら PlayerStatusMaster の上限 (attack=579, money=99, critical=1)。
    戻り値: 書いたキー。
    """
    if status_type not in PLAYER_LV_MAX:
        raise ValueError(f"unknown status type: {status_type}")
    if lv is None:
        lv = PLAYER_LV_MAX[status_type]
    did = _current_dungeon_id(save) if dungeon_id is None else int(dungeon_id)
    key = player_lv_key(status_type, did)
    save.set_int(key, int(lv))
    return key


# --- 月額 / パック (フェーズ4で確定したキーで実装。効果の最終確認は実機未検証) ---
def _now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def apply_monthly(save: SaveData, which: str = "both") -> list[str]:
    """月額会員 (month) / 超・月額会員 (month2) を購入状態にする。

    ShopManager の判定は 購入状態 bool + 購入日 DateTime (残り期間計算) が中核。
    購入日は現在時刻を書く (DateTime 書式は TryParse 可能な ISO 形式。書き出し側の
    正確な書式は未確認 = 推測)。戻り値: 書いたキーの一覧。
    """
    written = []
    targets = []
    if which in ("both", "month"):
        targets.append((MONTHLY_PURCHASED_STATE, MONTHLY_PURCHASED_DATE,
                        MONTHLY_LAST_GET_DATE, MONTHLY_PURCHASE_COUNT))
    if which in ("both", "month2"):
        targets.append((MONTHLY2_PURCHASED_STATE, MONTHLY2_PURCHASED_DATE,
                        MONTHLY2_LAST_GET_DATE, MONTHLY2_PURCHASE_COUNT))
    if not targets:
        raise ValueError(f"which must be both/month/month2: {which}")
    now = _now_iso()
    for state_key, date_key, last_get_key, count_key in targets:
        save.set_bool(state_key, True)
        save.set_datetime(date_key, now)
        save.set_datetime(last_get_key, now)
        current = save.get(count_key)
        save.set_int(count_key, max(int(current) if current is not None else 0, 1))
        written += [state_key, date_key, last_get_key, count_key]
    return written


def apply_ad_packs(save: SaveData, include_deck: bool = False) -> list[str]:
    """広告破壊パック (動画/チラシ/バナー) と レベルアップ自動 を購入済みにする。

    購入判定は IAPManager の purchaseCount_{productId} (int) が中核 (確定)。
    レベルアップ自動は加えて PlayerStatusManager の購入状態 bool も立てる。
    デッキ追加パックは購入回数だけでは副作用 (デッキ枠数の加算キー) が別にある
    可能性が残るため、既定では含めず include_deck=True のときだけ回数を書く。
    戻り値: 書いたキーの一覧。
    """
    written = []
    for product in (PRODUCT_VIDEO_BREAK, PRODUCT_INST_BREAK, PRODUCT_BANNER_BREAK):
        k = purchase_count_key(product)
        save.set_int(k, 1)
        written.append(k)
    k = purchase_count_key(PRODUCT_AUTO_LVUP)
    save.set_int(k, 1)
    written.append(k)
    save.set_bool(PLAYER_LV_UP_AUTO_PURCHASED_STATE, True)
    written.append(PLAYER_LV_UP_AUTO_PURCHASED_STATE)
    if include_deck:
        k = purchase_count_key(PRODUCT_DECK_PACK)
        save.set_int(k, 2)
        written.append(k)
    return written


# --- スキル (NRBF 試作) ---
class SkillEditError(RuntimeError):
    """スキル編集が成立しない場合の明示的エラー (推測で書かないための番人)。"""


def _skill_max_lv() -> dict[int, int]:
    """skill_id -> 最大Lv (SkillMaster)。同IDに複数行ある場合は大きい方を採る (要検証)。"""
    out: dict[int, int] = {}
    path = os.path.join(MASTER_DIR, "skills.json")
    with open(path, encoding="utf-8") as f:
        rows = json.load(f)
    for r in rows:
        sid = int(r["skill_id"])
        out[sid] = max(out.get(sid, 0), int(r["max_lv"]))
    return out


def apply_skills_max(save: SaveData, dungeon_id: int | None = None) -> int:
    """既存のスキル保存データを読み、各スキルの Lv をマスター上限にする。戻り値: 件数。

    前提: セーブ内に SKILL_SAVE_DATA_LIST_SAVE_KEY{dungeonId} の既存エントリがあること。
    無い場合 (スキル未所持のアカウント等) は、フレーム構成 (skillFrameId/skillNo の
    割り当て) を知る術が無いため SkillEditError を送出する。
    NRBF の慣例値 (ライブラリ名等) は実物照合ができていない (py 冒頭参照)。
    """
    did = _current_dungeon_id(save) if dungeon_id is None else int(dungeon_id)
    key = skill_save_data_list_key(did)
    raw = save.get(key)
    if raw is None:
        raise SkillEditError(
            f"{key} がセーブに無いため、スキル構成を新規作成できません"
            " (フレーム割り当ての実物サンプルが必要)"
        )
    try:
        data = parse_skill_list_b64(raw)
    except NrbfError as e:
        raise SkillEditError(f"スキル保存データの解析に失敗しました: {e}") from e
    max_lv = _skill_max_lv()
    for item in data.items:
        if item.skillId in max_lv:
            item.lv = max_lv[item.skillId]
    save.set_string(key, serialize_skill_list_b64(data))
    return len(data.items)


# Bot のメニュー選択肢と処理の対応表
MENU = {
    "all_servants": ("全下僕 Lv90・覚醒10", apply_all_servants),
    "all_artifacts": ("全アーティファクト Lv40", apply_all_artifacts),
    "all_materials": ("全素材 9999", apply_all_materials),
    "coin": ("コイン指定量", None),        # 引数 amount が要るため Bot 側で apply_coin を呼ぶ
    "ruby": ("ルビー指定量", None),        # 同上 apply_ruby
    "relic": ("時のかけら指定量", None),   # 同上 apply_resource(RELIC)
    "god_ball": ("神玉指定量", None),      # 同上 apply_resource(GOD_BALL)
    "skills": ("全スキルMAX (試作)", apply_skills_max),
    "vip": ("VIP10", apply_vip),
    "player_lv": ("基本攻撃力 Lv579", apply_player_lv),
    "monthly": ("月額+超月額 (30日)", apply_monthly),
    "ad_packs": ("広告破壊・Lv自動パック", apply_ad_packs),
}

# ================================================================ バックアップAPIクライアント


BASE_URL = "https://bokukoro3-backup.fundoshiapps.com/api/v1/"


@dataclass
class ApiResult:
    ok: bool
    status: int
    body_text: str
    body_json: dict | None

    def __repr__(self) -> str:
        return f"ApiResult(ok={self.ok}, status={self.status}, body={self.body_text[:200]!r})"


class BackupApiClient:
    def __init__(self, base_url: str = BASE_URL, timeout: float = 30.0, session: requests.Session | None = None):
        self.base_url = base_url.rstrip("/") + "/"
        self.timeout = timeout
        self.session = session or requests.Session()

    def _post(self, endpoint: str, payload: dict) -> ApiResult:
        url = self.base_url + endpoint
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        resp = self.session.post(
            url,
            data=raw,
            headers={"Content-Type": "application/json"},
            timeout=self.timeout,
        )
        try:
            body_json = resp.json()
        except ValueError:
            body_json = None
        return ApiResult(
            ok=200 <= resp.status_code < 300,
            status=resp.status_code,
            body_text=resp.text,
            body_json=body_json if isinstance(body_json, dict) else None,
        )

    # --- API ---
    def backup(self, user_id: int, backup_key: str, save: SaveData) -> ApiResult:
        return self._post("backup", {
            "user_id": int(user_id),
            "backup_key": backup_key,
            "backup_version": BACKUP_VERSION,
            "backup_data": save.to_backup_data(),
        })

    def restore_auto(self, user_id: int, backup_key: str) -> ApiResult:
        return self._post("restore", {"user_id": int(user_id), "backup_key": backup_key})

    def restore_manual(self, user_id: int, password: str) -> ApiResult:
        return self._post("restore", {"user_id": int(user_id), "password": password})

    def delete(self, user_id: int, backup_key: str) -> ApiResult:
        return self._post("delete", {"user_id": int(user_id), "backup_key": backup_key})

    def update_to_used(self, user_id: int, password: str) -> ApiResult:
        return self._post("update_to_used", {"user_id": int(user_id), "password": password})


def extract_save(result: ApiResult) -> SaveData:
    """restore レスポンスから SaveData を取り出す。

    レスポンスキー名は未確定のため、想定される配置を幅広く探す:
    トップレベルの backup_data / ネストした dict 内 / Base64 文字列そのもの等。
    見つからなければ ValueError (実レスポンスを見て要調整)。
    """
    candidates: list = []
    if result.body_json:
        candidates.append(result.body_json)
        for v in result.body_json.values():
            if isinstance(v, dict):
                candidates.append(v)
    for c in candidates:
        if isinstance(c, dict):
            # 実測で確定したレスポンス形式: {"data": <Base64>, "version": 1, "user_id": int, "time": int}
            if isinstance(c.get("data"), str):
                return SaveData.from_backup_data(c["data"])
            if isinstance(c.get("backup_data"), str):
                return SaveData.from_backup_data(c["backup_data"])
    # レスポンス全体が Base64 文字列だった場合
    text = result.body_text.strip().strip('"')
    try:
        return SaveData(decode_backup_data(text))
    except Exception as e:
        raise ValueError("restore response did not contain backup_data/data") from e


class BackupApiDryRun:
    """ドライラン用インメモリ実装 (実APIには一切触らない)。

    本物のクライアントと同じメソッド持ち、restore レスポンスも実測形式
    ({"data": <Base64>, ...}) で返す。プロセス内でのみ状態を保持する。
    """

    def __init__(self):
        self._store: dict[int, tuple[str, SaveData]] = {}  # user_id -> (backup_key, save)

    @staticmethod
    def _ok(body: dict | None = None) -> ApiResult:
        return ApiResult(ok=True, status=200, body_text="{}", body_json=body or {"result": "ok"})

    def backup(self, user_id: int, backup_key: str, save: SaveData) -> ApiResult:
        self._store[int(user_id)] = (backup_key, SaveData(save.data))
        return self._ok()

    def restore_manual(self, user_id: int, password: str) -> ApiResult:
        entry = self._store.get(int(user_id))
        if entry is None or entry[0][:8] != password:
            return ApiResult(ok=False, status=404, body_text="not found", body_json=None)
        save = entry[1]
        return self._ok({"data": save.to_backup_data(), "version": 1,
                         "user_id": int(user_id), "time": 0})

    def restore_auto(self, user_id: int, backup_key: str) -> ApiResult:
        entry = self._store.get(int(user_id))
        if entry is None or entry[0] != backup_key:
            return ApiResult(ok=False, status=404, body_text="not found", body_json=None)
        return self._ok({"data": entry[1].to_backup_data(), "version": 1,
                         "user_id": int(user_id), "time": 0})

    def update_to_used(self, user_id: int, password: str) -> ApiResult:
        return self._ok()

    def delete(self, user_id: int, backup_key: str) -> ApiResult:
        self._store.pop(int(user_id), None)
        return self._ok()

# ================================================================ 代行ジョブの実行手順（安全策つき）


STATUS_RESTORED = "restored"
STATUS_EDITED = "edited"
STATUS_DONE = "done"
STATUS_RESTORE_FAILED = "restore_failed"
STATUS_NO_BACKUP_KEY = "no_backup_key"
STATUS_EDIT_FAILED = "edit_failed"
STATUS_BACKUP_FAILED_RECOVERED = "backup_failed_recovered"
STATUS_BACKUP_FAILED_UNRECOVERED = "backup_failed_unrecovered"


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


@dataclass
class JobResult:
    status: str
    job_dir: str
    detail: str = ""
    history: list = field(default_factory=list)


class JobStore:
    """ジョブフォルダの作成と記録。base_dir 配下に job_<日時>_<user_id> を作る。"""

    def __init__(self, base_dir: str):
        self.base_dir = base_dir

    KEEP_DAYS = 30   # 元のセーブの控えを残す日数（2026-12-08。たまる一方にならないように）

    def prune(self, now: float | None = None) -> int:
        """KEEP_DAYS より古いジョブフォルダ（job_…）を消す。消した数を返す。失敗しても注文は止めない。"""
        import shutil
        import time as _t
        limit = (now or _t.time()) - self.KEEP_DAYS * 86400
        n = 0
        try:
            names = os.listdir(self.base_dir)
        except OSError:
            return 0
        for name in names:
            path = os.path.join(self.base_dir, name)
            try:
                if name.startswith("job_") and os.path.isdir(path) and os.path.getmtime(path) < limit:
                    shutil.rmtree(path)
                    n += 1
            except OSError:
                continue
        return n

    def create(self, kind: str, user_id: int, menu: str = "") -> str:
        self.prune()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = os.path.join(self.base_dir, f"job_{stamp}_{user_id}")
        n = 2
        while os.path.exists(path):   # 同じ秒に同じ人のジョブ → 別のフォルダに（前のジョブの原本を上書きしない）
            path = os.path.join(self.base_dir, f"job_{stamp}_{user_id}-{n}")
            n += 1
        os.makedirs(path)
        self.write_meta(path, {
            "kind": kind,
            "user_id": int(user_id),
            "menu": menu,
            "created_at": _now(),
            "history": [{"at": _now(), "event": "created"}],
        })
        return path

    def write_meta(self, job_dir: str, meta: dict) -> None:
        with open(os.path.join(job_dir, "job.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)

    def read_meta(self, job_dir: str) -> dict:
        with open(os.path.join(job_dir, "job.json"), encoding="utf-8") as f:
            return json.load(f)

    def log(self, job_dir: str, event: str, **fields) -> None:
        meta = self.read_meta(job_dir)
        entry = {"at": _now(), "event": event}
        entry.update(fields)
        meta.setdefault("history", []).append(entry)
        meta["updated_at"] = _now()
        self.write_meta(job_dir, meta)

    def save_original(self, job_dir: str, save: SaveData) -> str:
        path = os.path.join(job_dir, "original_backup_data.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(save.to_backup_data())
        return path

    def unfinished_original(self, user_id: int, exclude: str = "") -> "tuple[str, SaveData] | None":
        """同じユーザーの、原本を保管したまま終わっていない（finished が無い）一番新しいジョブの（フォルダ, 原本）。無ければ None。"""
        try:
            uid = f"_{int(user_id)}"
            names = sorted((n for n in os.listdir(self.base_dir)
                            if n.startswith("job_") and (n.endswith(uid) or uid + "-" in n)), reverse=True)
        except OSError:
            return None
        for name in names:
            d = os.path.join(self.base_dir, name)
            if d == exclude or not os.path.exists(os.path.join(d, "original_backup_data.txt")):
                continue
            try:
                meta = self.read_meta(d)
                if any(h.get("event") == "finished" for h in meta.get("history", [])):
                    continue
                return d, self.load_original(d)
            except (OSError, ValueError):
                continue
        return None

    def load_original(self, job_dir: str) -> SaveData:
        with open(os.path.join(job_dir, "original_backup_data.txt"), encoding="utf-8") as f:
            return SaveData.from_backup_data(f.read().strip())


def run_daiko_job(api: BackupApiClient, store: JobStore, user_id: int, password: str,
                  menu_label: str, apply_menu, *, call_update_to_used: bool = False) -> JobResult:
    """代行ジョブを実行する。apply_menu は SaveData を受け取る編集関数。"""
    job_dir = store.create("daiko", user_id, menu_label)
    result = JobResult(status="", job_dir=job_dir)

    def finish(status: str, detail: str = "") -> JobResult:
        result.status = status
        result.detail = detail
        result.history = store.read_meta(job_dir).get("history", [])
        store.log(job_dir, "finished", status=status)
        return result

    # 1) restore
    r = api.restore_manual(user_id, password)
    if not r.ok:
        # 2026-12-09（Claude のレビュー）：前のジョブが restore のあと・再 backup の前に止まっていた（再起動など）と、
        # サーバー側のコピーは消費済みで restore が 404 になる。その時に保管した原本があれば、それを使ってやり直す。
        prev = store.unfinished_original(user_id, exclude=job_dir)
        if prev is None:
            store.log(job_dir, "restore_failed", http_status=r.status)
            return finish(STATUS_RESTORE_FAILED, f"restore HTTP {r.status}")
        prev_dir, original = prev
        store.log(prev_dir, "finished", status="taken_over", by=os.path.basename(job_dir))   # 二度と使わない（古いデータで上書きしない）
        store.log(job_dir, "reused_original_from_unfinished_job", http_status=r.status, src=os.path.basename(prev_dir))
    else:
        try:
            original = extract_save(r)
        except ValueError:
            store.log(job_dir, "restore_bad_format")
            return finish(STATUS_RESTORE_FAILED, "restore response format mismatch")
        store.log(job_dir, "restore_ok", keys=len(list(original.keys())))

    # 2) 原本保管 (最優先: 以後の失敗は全てこの原本で復旧する)
    store.save_original(job_dir, original)
    store.log(job_dir, "original_saved")

    # 3) full backup_key 回収
    full_key = original.get(BACKUP_KEY)
    if not full_key:
        store.log(job_dir, "no_backup_key")
        return finish(STATUS_NO_BACKUP_KEY, "BACKUP_KEY entry not found in restored save")

    # 4) 編集 (原本とは別のオブジェクトで)
    edited = SaveData(original.data)
    try:
        apply_menu(edited)
    except Exception as e:  # noqa: BLE001
        store.log(job_dir, "edit_failed", error=type(e).__name__)
        # restore でサーバー側のコピーは消費されているため、原本をそのまま再 backup して復旧を試みる
        r0 = api.backup(user_id, full_key, original)
        store.log(job_dir, "recovered_with_original" if r0.ok else "recovery_failed",
                  http_status=r0.status, after="edit_failed")
        note = "original restored" if r0.ok else f"recovery HTTP {r0.status}; original is kept in the job folder"
        return finish(STATUS_EDIT_FAILED, f"{type(e).__name__}: {e}; {note}")
    store.log(job_dir, "edited")
    result.status = STATUS_EDITED

    # 5) 再 backup
    r2 = api.backup(user_id, full_key, edited)
    if not r2.ok:
        store.log(job_dir, "backup_failed", http_status=r2.status)
        # 6) 原本で復旧を試みる
        r3 = api.backup(user_id, full_key, original)
        if r3.ok:
            store.log(job_dir, "recovered_with_original")
            return finish(STATUS_BACKUP_FAILED_RECOVERED,
                          f"re-backup HTTP {r2.status}; original restored")
        store.log(job_dir, "recovery_failed", http_status=r3.status)
        return finish(STATUS_BACKUP_FAILED_UNRECOVERED,
                      f"re-backup HTTP {r2.status}; recovery HTTP {r3.status}; "
                      "original is kept in the job folder")

    store.log(job_dir, "backup_ok")

    # 7) update_to_used (任意・既定OFF。再 backup 成功後にだけ呼ぶ)
    if call_update_to_used:
        ru = api.update_to_used(user_id, password)
        store.log(job_dir, "update_to_used", http_status=ru.status, ok=ru.ok)

    return finish(STATUS_DONE, "ok")


# ================================================================ お店ボットからの橋渡し
# メニューのうち数量を持つものの既定量（競合の代表メニュー相当。変えるときはここだけ）。
MENU_AMOUNTS = {"coin": 999_999_999_999_999_999_999_999_999_999,   # コイン（30桁）
                "ruby": 1_000_000_000,                            # ルビー 10億
                "relic": 10_000_000_000_000,                      # 時のかけら 10兆
                "god_ball": 999_999_999}                          # 神玉


def apply_menus(save: SaveData, menus) -> list:
    """選ばれたメニューを全部、セーブへ適用する。知らないメニューは ValueError。"""
    done = []
    for m in menus or []:
        if m == "coin":
            apply_coin(save, MENU_AMOUNTS["coin"])
        elif m == "ruby":
            apply_ruby(save, MENU_AMOUNTS["ruby"])
        elif m == "relic":
            apply_resource(save, "RELIC", MENU_AMOUNTS["relic"])
        elif m == "god_ball":
            apply_resource(save, "GOD_BALL", MENU_AMOUNTS["god_ball"])
        else:
            fn = MENU.get(m, (None, None))[1]
            if fn is None:
                raise ValueError(f"unknown menu: {m}")
            fn(save)
        done.append(m)
    return done


# ================================================================ 適用結果の照合（新規作成の verify 用）
# backup→restore で戻ってきたセーブに、選んだメニューの代表値が残っているかを確かめる。
# user_id だけの照合では「値は欠けたまま ok」になり、初期状態の垢を渡してしまうため、
# メニューごとに実際に書いたはずの値そのものを照合する（2026-12-09 の不具合対策）。

def _money_is(save: SaveData, key: str, amount: int) -> bool:
    """GameMoney（10進文字列）の照合。"""
    v = save.get(key)
    if v is None:
        return False
    try:
        return int(str(v)) == int(amount)
    except (TypeError, ValueError):
        return False


def _money_at_least(save: SaveData, key: str, amount: int) -> bool:
    v = save.get(key)
    if v is None:
        return False
    try:
        return int(str(v)) >= int(amount)
    except (TypeError, ValueError):
        return False


def _all_ints_are(save: SaveData, key_fn, ids, expected: int) -> bool:
    return bool(ids) and all(save.get(key_fn(i)) == expected for i in ids)


def _skills_are_max(save: SaveData) -> bool:
    """スキル：保存リストが残っていて、解析できて、全スキルがマスター上限Lvになっているか。"""
    raw = save.get(skill_save_data_list_key(_current_dungeon_id(save)))
    if raw is None:
        return False
    try:
        data = parse_skill_list_b64(raw)
    except Exception:  # noqa: BLE001  解析できない＝適用できていないものとして扱う
        return False
    max_lv = _skill_max_lv()
    return all(item.lv == max_lv[item.skillId] for item in data.items if item.skillId in max_lv)


def _ad_packs_are_on(save: SaveData) -> bool:
    for product in (PRODUCT_VIDEO_BREAK, PRODUCT_INST_BREAK, PRODUCT_BANNER_BREAK, PRODUCT_AUTO_LVUP):
        v = save.get(purchase_count_key(product))
        if not isinstance(v, int) or v < 1:
            return False
    return save.get(PLAYER_LV_UP_AUTO_PURCHASED_STATE) is True


def _monthly_is_on(save: SaveData) -> bool:
    return (save.get(MONTHLY_PURCHASED_STATE) is True
            and save.get(MONTHLY2_PURCHASED_STATE) is True)


# メニュー → 照合関数（明示対応表。ここに無いメニューは照合できない＝安全側に倒して欠け扱い）
MENU_VERIFY = {
    "coin": lambda s: _money_is(s, game_money_key("MONEY", _current_dungeon_id(s)), MENU_AMOUNTS["coin"]),
    "ruby": lambda s: _money_is(s, game_money_key("IAP_ITEM"), MENU_AMOUNTS["ruby"]),
    "relic": lambda s: _money_is(s, game_money_key("RELIC"), MENU_AMOUNTS["relic"]),
    "god_ball": lambda s: _money_is(s, game_money_key("GOD_BALL"), MENU_AMOUNTS["god_ball"]),
    "all_servants": lambda s: (_all_ints_are(s, servant_lv_key, servant_ids(), 90)
                               and _all_ints_are(s, servant_awake_lv_key, servant_ids(), 10)),
    "all_artifacts": lambda s: _all_ints_are(s, artifact_lv_key, artifact_ids(), 40),
    "all_materials": lambda s: _all_ints_are(s, material_num_key, material_ids(), 9999),
    "skills": _skills_are_max,
    "vip": lambda s: _money_at_least(s, game_money_key("VIP_PT"), VIP_PT_FOR_RANK[VIP_RANK_MAX]),
    "player_lv": lambda s: s.get(player_lv_key("attack", _current_dungeon_id(s))) == PLAYER_LV_MAX["attack"],
    "ad_packs": _ad_packs_are_on,
    "monthly": _monthly_is_on,
}


def verify_applied_menus(save: SaveData, menus) -> list:
    """復元データに、選んだメニューの代表値が残っているかを照合する。
    戻り値: 値が欠けていた（照合できなかった）メニュー名の一覧。空なら全部残っている。"""
    missing = []
    for m in menus or []:
        fn = MENU_VERIFY.get(m)
        if fn is None:
            missing.append(m)   # 照合の無いメニューは安全側に倒す
            continue
        try:
            ok = bool(fn(save))
        except Exception:  # noqa: BLE001  照合中の例外も「欠け」として扱い、渡さない
            ok = False
        if not ok:
            missing.append(m)
    return missing


def default_jobs_dir() -> str:
    """ジョブフォルダ（原本の保管先）の既定。お店のデータ用フォルダがあればその配下。"""
    base = os.environ.get("PAYPAY_DATA_DIR")
    if base:
        return os.path.join(base, "boku_jobs")
    import tempfile
    return os.path.join(tempfile.gettempdir(), "boku_jobs")


def make_client() -> BackupApiClient:
    """本物のバックアップAPIクライアント（テストでは差し替える）。"""
    return BackupApiClient()


def run_existing_job(user_id: int, password: str, menus, jobs_dir: str | None = None, *,
                     call_update_to_used: bool = False, client=None) -> dict:
    """既存アカウントの代行（restore→原本保管→編集→再backup→失敗時は原本で復旧）。"""
    menus = list(menus or [])
    if not menus:   # メニュー無しでは何もしない（垢に触らない）
        return {"status": STATUS_EDIT_FAILED, "detail": "no menus selected", "job_dir": ""}
    api = client or make_client()
    store = JobStore(jobs_dir or default_jobs_dir())
    r = run_daiko_job(api, store, int(user_id), str(password), ",".join(menus),
                      lambda s: apply_menus(s, menus),
                      call_update_to_used=call_update_to_used)
    return {"status": r.status, "detail": r.detail, "job_dir": r.job_dir}


def run_new_job(menus, jobs_dir: str | None = None, *, client=None) -> dict:
    """新規アカウント：生成→メニュー適用→backup 登録→restore 照合（消費されるので再 backup）。"""
    menus = list(menus or [])
    if not menus:   # メニュー無しでは何もしない（素の初期垢を作らない・配らない）
        return {"ok": False, "status": STATUS_EDIT_FAILED, "detail": "no menus selected", "job_dir": ""}
    api = client or make_client()
    store = JobStore(jobs_dir or default_jobs_dir())
    acc = generate_account()
    job_dir = store.create("new_account", acc.user_id, ",".join(menus))
    save = build_initial_save(acc)
    try:
        apply_menus(save, menus)
    except Exception as e:  # noqa: BLE001  登録前なので、失敗してもサーバー側に何も残らない
        store.log(job_dir, "edit_failed", error=type(e).__name__)
        return {"ok": False, "status": STATUS_EDIT_FAILED, "detail": f"{type(e).__name__}: {e}", "job_dir": job_dir}
    r = api.backup(acc.user_id, acc.backup_key, save)
    store.log(job_dir, "backup", http_status=r.status, ok=r.ok)
    if not r.ok:
        return {"ok": False, "status": "backup_failed", "detail": f"backup HTTP {r.status}", "job_dir": job_dir}
    r2 = api.restore_manual(acc.user_id, acc.password)
    if not r2.ok:
        store.log(job_dir, "verify_restore_failed", http_status=r2.status)
        return {"ok": False, "status": "verify_failed", "detail": f"restore HTTP {r2.status}", "job_dir": job_dir}
    try:
        got = extract_save(r2)
    except ValueError:
        store.log(job_dir, "verify_bad_format")
        return {"ok": False, "status": "verify_failed", "detail": "restore response format mismatch", "job_dir": job_dir}
    if got.get(USER_ID) != acc.user_id:
        store.log(job_dir, "verify_mismatch")
        return {"ok": False, "status": "verify_failed", "detail": "user_id mismatch", "job_dir": job_dir}
    missing = verify_applied_menus(got, menus)
    if missing:   # 適用したはずの値が復元データに無い → 初期状態の可能性があるので絶対に渡さない
        store.log(job_dir, "verify_value_missing", menus=",".join(missing))
        return {"ok": False, "status": "verify_failed",
                "detail": f"applied values missing after restore: {','.join(missing)}", "job_dir": job_dir}
    r3 = api.backup(acc.user_id, acc.backup_key, got)   # restore で消費された分を戻す
    store.log(job_dir, "verify_rebackup", http_status=r3.status, ok=r3.ok)
    if not r3.ok:
        return {"ok": False, "status": "verify_failed", "detail": f"re-backup HTTP {r3.status}", "job_dir": job_dir}
    return {"ok": True, "status": STATUS_DONE, "user_id": acc.user_id, "password": acc.password, "job_dir": job_dir}
