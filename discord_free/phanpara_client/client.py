"""Phanpara API client — request building + (flag-gated) sending.

Endpoint / DTO basis (dump.cs + REPORT4.md, v4.0.0):
- POST /user-data-transfers            UserDataTransferCreate
    req  { PlayerId, Password }
    resp { UserTransferProfile }
- POST /user-data-transfers/verify     UserDataTransferVerify
    req  { TransferId, Password }
    resp { UserTransferProfile }
- POST /user-data-transfers/execute    UserDataTransferExecute
    req  { TransferId, Password, PlatformType, DeviceId, SequenceId }
    resp { User }  — UserDto = { PlayerId, TutorialCompletedAt } ONLY.
    CONFIRMED (REPORT4 §2/§3): the request carries NO Integrity token,
    NO Sa/Sb/Ia-Id, NO AccessToken; the response carries NO tokens
    anywhere. Tokens are obtained from the follow-up Login call.
- POST /login                          Login
    req  { PlayerId, DeviceId, IntegrityToken, Sa, Sb, Ia, Ib, Ic, Id }
    iOS route (REPORT4 §5/§6): platform_type=1 clients use the
    CheatingDetectorEmpty stub — IntegrityToken="", Sa/Sb="", Ia-Id=0
    (no App Attest / DeviceCheck exists anywhere in the binary).
    Empty-value Login acceptance CONFIRMED live 2026-12-13 (REPORT6).
    resp { AccessToken, RefreshToken }  (same shape as refresh)
- POST /users                          CreateUser
    req  { PlatformType, DeviceId, PlayerName, SequenceId,
           IntegrityToken, Sa, Sb, Ia, Ib, Ic, Id } (empty anti-tamper
           values on the iOS route; acceptance CONFIRMED live
           2026-12-13, REPORT14)
    resp { AccessToken, RefreshToken } (PlayerId from the JWT claim)
- PUT /users/{playerId}/password       UserPasswordUpdate
    req  { Password, PlayerId }  resp { Success, TransferId }
    (return issuance: sets a new link password and issues the
    data-link ID the customer uses to take the account back;
    confirmed live 2026-12-13, REPORT13)
- PUT /users/{playerId}/access-token  AccessTokenRefresh
    req  { PlayerId, RefreshToken }
    resp { AccessToken, RefreshToken }  (RefreshToken ROTATES — see token_store)
- GET  /master-groups                  MasterGroup
    resp { MasterGroups[], CacheKey, EncryptionKey }

Session flow (REPORT4 §6): Verify -> Execute -> Login -> refresh...

Remaining open item: SequenceId format strictness (UUID assumed;
accepted live so far).
Resolved statically 2026-12-13 (REPORT6.md): CRYPT wire format (see
crypto_util), Authorization = "Bearer <token>", Master-Version initial
value "00000000000000" (14 zeros, updated from response headers),
Operation-Id = API name (e.g. "UserDataTransferVerify"), WAF token goes
in a `Cookie: aws-waf-token=...` header, master file URL =
{master_base}/{MasterGroupName}.gzip?versionId={VersionId}, master
CRYPT key = Base64Decode(EncryptionKey), plaintext = gzip(JSON).
- JSON key casing: PascalCase property names (Utf8Json formatters).
  --key-style camel switches to camelCase if ever needed. Parsing
  accepts both casings.
"""

from __future__ import annotations

import base64
import gzip
import json
from dataclasses import dataclass

from . import crypto_util
from .envdata import EnvironmentData
from .token_store import TokenStore
from .transport import DryRunTransport, Request, Response

PLATFORM_TYPES = {"appstore": 1, "googleplay": 2, "dmm": 3, "webshop": 4}


def _find(d: dict, *names: str):
    """Case-insensitive key lookup in a (possibly nested one level) dict."""
    if not isinstance(d, dict):
        return None
    lowered = {str(k).lower(): v for k, v in d.items()}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return None


def extract_tokens(payload, headers: dict) -> dict:
    """Harvest tokens from a Login / Refresh response body (and headers).

    Returns dict with any of: player_id, access_token, refresh_token.
    Used for Login and Refresh responses only — the Execute response is
    CONFIRMED to carry no tokens (REPORT4 §2), so execute_transfer()
    does not call this. Candidates: JSON body top level, JSON body
    nested under 'User', and Authorization / X-Access-Token /
    X-Refresh-Token headers (fallback).
    """
    found: dict = {}
    candidates = []
    if isinstance(payload, dict):
        candidates.append(payload)
        user = _find(payload, "User")
        if isinstance(user, dict):
            candidates.append(user)
    for cand in candidates:
        pid = _find(cand, "PlayerId")
        if pid is not None:
            found.setdefault("player_id", str(pid))
        at = _find(cand, "AccessToken")
        if at is not None:
            found.setdefault("access_token", str(at))
        rt = _find(cand, "RefreshToken")
        if rt is not None:
            found.setdefault("refresh_token", str(rt))
    lowered_headers = {str(k).lower(): v for k, v in (headers or {}).items()}
    if "x-access-token" in lowered_headers:
        found.setdefault("access_token", lowered_headers["x-access-token"])
    if "x-refresh-token" in lowered_headers:
        found.setdefault("refresh_token", lowered_headers["x-refresh-token"])
    auth = lowered_headers.get("authorization")
    if auth and "access_token" not in found:
        # Only a guess: some stacks return the fresh JWT in Authorization.
        found.setdefault("access_token", auth.replace("Bearer ", "").strip())
    return found


def _player_id_from_jwt(access_token: str) -> str | None:
    """JWT の player_id クレームを取り出す（署名検証はしない。登録応答に
    PlayerId が直接入っていない場合の取得用。REPORT14）。"""
    try:
        segment = access_token.split(".")[1]
        segment += "=" * (-len(segment) % 4)
        claims = json.loads(base64.urlsafe_b64decode(segment))
    except Exception:  # noqa: BLE001  取れなければ None（呼び出し側で扱う）
        return None
    pid = claims.get("player_id") if isinstance(claims, dict) else None
    return str(pid) if pid is not None else None


@dataclass
class MasterGroup:
    name: str
    version_id: str
    hash: str
    master_type: object = None


@dataclass
class MasterGroupsResult:
    groups: list[MasterGroup]
    cache_key: str | None
    encryption_key: str | None  # secret: never print


class PhanparaClient:
    def __init__(
        self,
        env: EnvironmentData,
        token_store: TokenStore,
        transport=None,
        key_style: str = "pascal",
        master_version: str | None = None,
        waf_token: str | None = None,
        api_key: bytes | None = None,
        custom_agent: str = "iOS/iPhone",
    ) -> None:
        self.env = env
        self.store = token_store
        self.transport = transport if transport is not None else DryRunTransport()
        self.key_style = key_style
        # ApiSettings.get_MasterVersion: long 0 formatted "{0:D14}".
        # Updated from the Master-Version response header after each call.
        self.master_version = (
            master_version
            or token_store.load().master_version
            or "00000000000000"
        )
        # WAF token (REPORT4 §4.2): NOT attached pre-emptively. The real
        # client only reacts when the server returns NeedReCaptcha, then
        # sends `Cookie: aws-waf-token=<token>` (header name is literally
        # "Cookie" — confirmed 2026-12-13). Inject via PHANPARA_WAF_TOKEN
        # only in that situation, from the Mac home line (IP-bound).
        self.waf_token = waf_token
        # ApiKey embedded constant, 32 bytes (REPORT6). Loaded from a
        # 0600 file by the CLI; never hard-coded. Without it, requests
        # are built plaintext (unit tests / shape checks only) — a live
        # send without the key would just reproduce the REPORT5 500.
        self.api_key = api_key
        # Custom-Agent = SystemInfo.operatingSystem + "/" + deviceModel
        # in the real client (e.g. "iOS 18.0/iPhone16,1"). Exact value is
        # device-dependent; a plausible iOS value is used.
        self.custom_agent = custom_agent
        # Decoded payload of the most recent response (for CLI display
        # of ApiErrorDto Code/Message etc.). Never contains tokens we
        # print — callers must pick fields carefully.
        self.last_payload = None

    # -- key naming ------------------------------------------------------
    def _k(self, pascal: str) -> str:
        if self.key_style == "camel":
            return pascal[0].lower() + pascal[1:]
        return pascal

    def _body(self, **fields) -> dict:
        return {self._k(k): v for k, v in fields.items() if v is not None}

    # -- headers (ApiSettings.GetRequestHeader, confirmed REPORT6) -------
    def _headers(self, operation_id: str) -> dict:
        state = self.store.load()
        headers = {
            # ContentType.CRYPT -> application/octet-stream
            "Content-Type": "application/octet-stream",
            "Master-Version": self.master_version,
            "App-Version": self.env.app_version,
            "Platform-Type": str(self.env.platform_type),
            "Custom-Agent": self.custom_agent,
            # Operation-Id is the API name, not a UUID.
            "Operation-Id": operation_id,
            "Retry-Count": "0",
        }
        if state.player_id:
            headers["Player-Id"] = state.player_id
        if state.access_token:
            headers["Authorization"] = f"Bearer {state.access_token}"
        if self.waf_token:
            headers["Cookie"] = f"aws-waf-token={self.waf_token}"
        return headers

    # -- CRYPT request/response plumbing ----------------------------------
    def _request(self, method: str, url: str, operation_id: str,
                 body: dict | None) -> Request:
        wire = None
        if body is not None and self.api_key is not None:
            plain = json.dumps(
                body, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
            wire = crypto_util.crypt_encrypt_body(plain, self.api_key)
        return Request(
            method=method, url=url,
            headers=self._headers(operation_id), body=body, wire_body=wire,
        )

    def decode_response(self, response: Response):
        """Decode a CRYPT (or plaintext-JSON) response body to a payload.

        Normal, error (ApiErrorDto), warning (205) and maintenance (503)
        bodies all use the same envelope. Returns the parsed JSON value,
        or None when the body is empty / not decodable (e.g. an HTML
        500 page — the REPORT5 failure shape). Also refreshes
        self.master_version from the response header, like the client.
        """
        mv = response.header("Master-Version")
        if mv and mv != self.master_version:
            self.master_version = mv
            state = self.store.load()
            state.master_version = mv
            self.store.save(state)
        raw = response.body_bytes or b""
        if not raw.strip():
            self.last_payload = None
            return None
        payload = None
        if self.api_key is not None:
            try:
                plain = crypto_util.crypt_decrypt_body(raw, self.api_key)
                payload = json.loads(plain.decode("utf-8"))
            except Exception:
                payload = None
        if payload is None:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                payload = None
        self.last_payload = payload
        return payload

    def _send(self, request: Request) -> Response:
        response = self.transport.send(request)
        self.decode_response(response)
        return response

    @property
    def player_id(self) -> str | None:
        return self.store.load().player_id

    def call_json(self, method: str, path: str, operation_id: str,
                  body: dict | None = None) -> tuple[Response, object]:
        """Generic authenticated game-API call (CRYPT envelope both ways).

        `path` is appended to api_base_url. Returns (response, decoded
        payload). Used by game_api.py for the collect runners; the
        transfer/login/refresh flows keep their dedicated methods above.
        Operation-Id is the API method name (REPORT6 §1.4 pattern).
        """
        request = self._request(
            method, f"{self.env.api_base_url}{path}", operation_id, body)
        response = self._send(request)
        return response, self.last_payload

    # -- DataTransfer -----------------------------------------------------
    def build_transfer_create(self, player_id: str, password: str) -> Request:
        return self._request(
            "POST", f"{self.env.api_base_url}/user-data-transfers",
            "UserDataTransferCreate",
            self._body(PlayerId=player_id, Password=password),
        )

    def build_transfer_verify(self, transfer_id: str, password: str) -> Request:
        return self._request(
            "POST", f"{self.env.api_base_url}/user-data-transfers/verify",
            "UserDataTransferVerify",
            self._body(TransferId=transfer_id, Password=password),
        )

    def verify_transfer(self, transfer_id: str, password: str) -> Response:
        """Send Verify once; profile lands in self.last_payload."""
        return self._send(self.build_transfer_verify(transfer_id, password))

    @staticmethod
    def profile_from_payload(payload) -> dict | None:
        """UserTransferProfileDto fields safe to display (no IDs)."""
        if not isinstance(payload, dict):
            return None
        profile = _find(payload, "UserTransferProfile")
        if not isinstance(profile, dict):
            return None
        return {
            "player_name": _find(profile, "PlayerName"),
            "level": _find(profile, "Level"),
            "free_currency": _find(profile, "FreeCurrencyAmount"),
            "paid_currency": _find(profile, "PaidCurrencyAmount"),
        }

    def build_transfer_execute(
        self,
        transfer_id: str,
        password: str,
        platform_type: int | None = None,
    ) -> Request:
        state = self.store.load()
        return self._request(
            "POST", f"{self.env.api_base_url}/user-data-transfers/execute",
            "UserDataTransferExecute",
            self._body(
                TransferId=transfer_id,
                Password=password,
                # PlatformType = the DESTINATION platform (REPORT4 §2/§3,
                # confirmed). For iPhone-issued accounts pass 1 (AppStore)
                # via --platform appstore so the account stays on the iOS
                # platform (paid-廻珠 platform rules, REPORT4 §5.3).
                PlatformType=(
                    platform_type if platform_type is not None
                    else self.env.platform_type
                ),
                DeviceId=state.device_id,
                SequenceId=state.sequence_id,
            ),
        )

    def execute_transfer(
        self, transfer_id: str, password: str, platform_type: int | None = None
    ) -> Response:
        request = self.build_transfer_execute(transfer_id, password, platform_type)
        response = self._send(request)
        if response.status == 200:
            payload = self.last_payload
            # CONFIRMED (REPORT4 §2): the Execute response is
            # { User: { PlayerId, TutorialCompletedAt } } — it carries NO
            # tokens in body or headers. Only PlayerId is harvested here;
            # tokens come from the follow-up Login (see login()).
            pid = None
            if isinstance(payload, dict):
                user = _find(payload, "User")
                if isinstance(user, dict):
                    pid = _find(user, "PlayerId")
                if pid is None:
                    pid = _find(payload, "PlayerId")
            if pid is not None:
                self.store.update_tokens(player_id=str(pid))
        return response

    # -- Login --------------------------------------------------------------
    def build_login(self, player_id: str | None = None) -> Request:
        state = self.store.load()
        pid = player_id or state.player_id
        if not pid:
            raise RuntimeError(
                "no player_id known — run transfer-execute first "
                "(its response carries PlayerId)"
            )
        return self._request(
            "POST", f"{self.env.api_base_url}/login", "Login",
            self._body(
                PlayerId=pid,
                DeviceId=state.device_id,
                # iOS route (REPORT4 §5.2/§6): the iOS build uses the
                # CheatingDetectorEmpty stub, so the anti-tamper fields
                # go out EMPTY — IntegrityToken="", Sa/Sb="", Ia-Id=0.
                # No Play Integrity, no App Attest / DeviceCheck.
                IntegrityToken="",
                Sa="",
                Sb="",
                Ia=0,
                Ib=0,
                Ic=0,
                Id=0,
            ),
        )

    def login(self, player_id: str | None = None) -> Response:
        response = self._send(self.build_login(player_id))
        if response.status == 200:
            payload = self.last_payload
            tokens = extract_tokens(payload, response.headers)
            access = tokens.get("access_token")
            new_rt = tokens.get("refresh_token")
            if access and new_rt:
                # Same discipline as refresh: persist the pair at once.
                self.store.update_tokens(
                    player_id=tokens.get("player_id"),
                    access_token=access,
                    refresh_token=new_rt,
                )
            elif access or new_rt:
                raise RuntimeError(
                    "login response carried only one of AccessToken/"
                    "RefreshToken — NOT saved. Inspect the raw response "
                    "shape and update extract_tokens."
                )
            else:
                raise RuntimeError(
                    "login response carried no tokens — response shape "
                    "differs from the refresh shape; inspect before retrying"
                )
        return response

    # -- Register (initial account) ---------------------------------------
    def build_create_user(self, player_name: str) -> Request:
        state = self.store.load()
        return self._request(
            "POST", f"{self.env.api_base_url}/users", "CreateUser",
            self._body(
                PlatformType=self.env.platform_type,
                DeviceId=state.device_id,
                PlayerName=player_name,
                SequenceId=state.sequence_id,
                # iOS route empty anti-tamper values (same as Login;
                # acceptance confirmed live 2026-12-13, REPORT14).
                IntegrityToken="",
                Sa="",
                Sb="",
                Ia=0,
                Ib=0,
                Ic=0,
                Id=0,
            ),
        )

    def create_user(self, player_name: str) -> Response:
        """新規登録。応答トークンペアを保存し、PlayerId は JWT から取る。"""
        response = self._send(self.build_create_user(player_name))
        if response.status == 200:
            tokens = extract_tokens(self.last_payload, response.headers)
            access = tokens.get("access_token")
            new_rt = tokens.get("refresh_token")
            if not (access and new_rt):
                raise RuntimeError(
                    "create-user response carried no token pair — NOT saved")
            pid = tokens.get("player_id") or _player_id_from_jwt(access)
            self.store.update_tokens(
                player_id=pid, access_token=access, refresh_token=new_rt)
        return response

    # -- Return issuance ----------------------------------------------------
    def update_password(self, password: str) -> tuple[Response, str | None]:
        """返却用の連携ID発行（PUT /users/{playerId}/password）。

        新しい連携パスワードを設定し、応答の TransferId を返す。
        お客さんはタイトル画面のデータ連携でこの2点を使って取り戻す。"""
        state = self.store.load()
        if not state.player_id:
            raise RuntimeError("no player_id known — cannot issue return ID")
        request = self._request(
            "PUT",
            f"{self.env.api_base_url}/users/{state.player_id}/password",
            "UserPasswordUpdate",
            self._body(Password=password, PlayerId=state.player_id),
        )
        response = self._send(request)
        transfer_id = None
        if response.status == 200 and isinstance(self.last_payload, dict):
            tid = _find(self.last_payload, "TransferId")
            transfer_id = str(tid) if tid else None
        return response, transfer_id

    # -- Refresh ----------------------------------------------------------
    def build_refresh(self) -> Request:
        state = self.store.load()
        if not state.player_id or not state.refresh_token:
            raise RuntimeError(
                "token store has no player_id/refresh_token yet — "
                "run transfer-execute, then login, first"
            )
        # Method is PUT (w2=2 in AccessTokenRefresh MoveNext; POST
        # returns an empty HTML 404 — confirmed live 2026-12-13).
        return self._request(
            "PUT",
            f"{self.env.api_base_url}/users/{state.player_id}/access-token",
            "AccessTokenRefresh",
            self._body(
                PlayerId=state.player_id, RefreshToken=state.refresh_token
            ),
        )

    def refresh(self) -> Response:
        response = self._send(self.build_refresh())
        if response.status == 200:
            payload = self.last_payload
            tokens = extract_tokens(payload, response.headers)
            access = tokens.get("access_token")
            new_rt = tokens.get("refresh_token")
            if access and new_rt:
                # Rotation: persist the new pair immediately, single writer.
                self.store.update_tokens(
                    access_token=access, refresh_token=new_rt
                )
            elif access or new_rt:
                raise RuntimeError(
                    "refresh response carried only one of AccessToken/"
                    "RefreshToken — NOT saved (rotation safety). "
                    "Inspect the raw response shape and update extract_tokens."
                )
            else:
                raise RuntimeError(
                    "refresh response carried no tokens — shape unconfirmed, "
                    "see TODO in extract_tokens"
                )
        return response

    # -- Masters ----------------------------------------------------------
    def build_master_groups(self) -> Request:
        return self._request(
            "GET", f"{self.env.api_base_url}/master-groups",
            "MasterGroup", None,
        )

    def master_groups(self) -> MasterGroupsResult:
        response = self._send(self.build_master_groups())
        if response.status != 200:
            raise RuntimeError(f"/master-groups returned HTTP {response.status}")
        payload = self.last_payload
        groups_raw = _find(payload, "MasterGroups") or []
        groups = [
            MasterGroup(
                name=str(_find(g, "MasterGroupName")),
                version_id=str(_find(g, "VersionId")),
                hash=str(_find(g, "Hash")),
                master_type=_find(g, "MasterType"),
            )
            for g in groups_raw
        ]
        return MasterGroupsResult(
            groups=groups,
            cache_key=_find(payload, "CacheKey"),
            encryption_key=_find(payload, "EncryptionKey"),
        )

    def master_file_url(self, group: MasterGroup) -> str:
        """MasterDataService.GetUrl + GeneralApi.GetMaster (REPORT6):
        {master_base}/{MasterGroupName}.gzip?versionId={VersionId}"""
        return (f"{self.env.master_base_url}/{group.name}.gzip"
                f"?versionId={group.version_id}")

    def master_url_candidates(self, group: MasterGroup) -> list[str]:
        return [self.master_file_url(group)]

    def build_master_file(self, group: MasterGroup) -> Request:
        # GetMaster: CRYPT content type, GET, no body, same header set.
        # Operation-Id is null in the real client for this call.
        req = self._request("GET", self.master_file_url(group), "", None)
        del req.headers["Operation-Id"]
        return req

    def fetch_master_file(self, group: MasterGroup,
                          encryption_key: str | None) -> bytes:
        response = self.transport.send(self.build_master_file(group))
        if response.status != 200:
            raise RuntimeError(
                f"master file {group.name} returned HTTP {response.status}")
        return self.decode_master_payload(
            response.body_bytes, encryption_key,
            content_type=response.header("Content-Type") or "",
            api_key=self.api_key,
        )

    @staticmethod
    def decode_master_payload(data: bytes, encryption_key: str | None,
                              content_type: str = "",
                              api_key: bytes | None = None) -> bytes:
        """Decode one master file body (DecodeGzipResponseData, REPORT6).

        - Content-Type gzip: body is raw gzip(JSON).
        - Otherwise: body is the CRYPT envelope; key =
          Base64Decode(EncryptionKey) (or the ApiKey when no
          EncryptionKey), plaintext = gzip(JSON).
        Returns the JSON bytes.
        """
        if "gzip" in content_type or data[:2] == b"\x1f\x8b":
            return gzip.decompress(data)
        keys: list[bytes] = []
        if encryption_key:
            keys.extend(crypto_util.derive_key_candidates(encryption_key))
        if api_key is not None:
            keys.append(api_key)
        last_error: Exception | None = None
        for key in keys:
            try:
                plain = crypto_util.crypt_decrypt_body(data, key)
            except Exception as exc:  # wrong key candidate / mac
                last_error = exc
                continue
            if plain[:2] == b"\x1f\x8b":
                return gzip.decompress(plain)
            return plain
        raise RuntimeError(
            f"could not decode master payload ({last_error})")
