#!/usr/bin/env python3
"""Unofficial CLI client for Yokai Watch Puni Puni (.nhn API).

Credentials are read from a JSON file. Keep that file outside the repository.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import gzip
import hashlib
import html
import json
import math
import os
import re
import secrets
import tempfile
import time
import urllib.parse
import uuid
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import requests
from Crypto.Cipher import AES

API_BASE = "https://gameserver.yw-p.com/"
NHN_KEY = bytes.fromhex("a865d7e5e2458f8ce1b5ecd087e54594")
DIGEST_SALT = b"0bk2kvtFE2"
DEFAULT_APP_VER = "4.179.0"
DEFAULT_OS_TYPE = 1
DEFAULT_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Accept-Encoding": "gzip, deflate, br",
    "Accept-Language": "ja",
    "User-Agent": "YWP/4.179.0.0 CFNetwork/1404.0.5 Darwin/22.3.0",
}
DEFAULT_DEVICE_NAME = "iPhone14,5"
DEFAULT_MODEL_NAME = "iPhone"
DEFAULT_OS_VERSION = "16.3"
DEFAULT_BATTERY_INFO = {
    "level": 56,
    "state": 2,
    "technology": "",
    "temperature": 0,
    "voltage": 0,
}
LEVEL5_HEADERS = {
    "Content-Type": "Text/Plain",
    "Accept": "*/*",
    "Accept-Encoding": "gzip, deflate, br",
    "Accept-Language": "ja",
    "User-Agent": "YWP/4.179.0.0 CFNetwork/1404.0.5 Darwin/22.3.0",
}
IPHONE_WEB_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
    "Accept-Language": "ja",
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_3 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.3 Mobile/15E148 Safari/604.1",
}
STARTUP_MASTER_TABLES = "ywp_mst_big_boss|ywp_mst_big_boss_effect|ywp_mst_daily_card|ywp_mst_event|ywp_mst_event_group_assist_disp|ywp_mst_event_ranking_reward|ywp_mst_game_shoot|ywp_mst_game_shoot_gimmick_size|ywp_mst_key_value|ywp_mst_purchase_item_cell_resource|ywp_mst_raid_boss|ywp_mst_score_attack|ywp_mst_score_attack_breed|ywp_mst_score_attack_item|ywp_mst_score_attack_league|ywp_mst_score_attack_point_trade|ywp_mst_score_attack_reward|ywp_mst_score_attack_youkai_assist|ywp_mst_stage_training_clear_condition|ywp_mst_steal_double_up|ywp_mst_summary|ywp_mst_tournament_boss|ywp_mst_tournament_boss_block|ywp_mst_tournament_boss_gimmick|ywp_mst_trial_mission|ywp_mst_watch_vertical_frame|ywp_mst_youkai_collect|ywp_mst_youkai_collect_effect|ywp_mst_youkai_collect_reward|ywp_mst_youkai_intro"
DEFAULT_AUTH_PATH = Path.home() / ".config" / "punipuni" / "auth.json"
DEFAULT_SESSION_PATH = Path.home() / ".config" / "punipuni" / "session.json"
SESSION_EXPIRED_RESULT_CODES = {32, 200}
TRANSIENT_BATTLE_RESULT_CODES = {3}
BATTLE_STATE_TABLES = ["last_enemy", "ywp_user_requestid", "ywp_user_stage"]
DEFAULT_CLEAR_TIME_SEC = 8
TUTORIAL_OPENING_TYPE = 1
TUTORIAL_OPENING_ID = 1000
TUTORIAL_STAGE_TARGETS = {
    1001001: 3,
    1001002: 4,
    1001003: 5,
    1001004: 6,
    1001005: 8,
}


def _pkcs7_pad(data: bytes, block_size: int = 16) -> bytes:
    size = block_size - (len(data) % block_size)
    return data + bytes([size]) * size


def _pkcs7_unpad(data: bytes) -> bytes:
    if not data:
        raise ValueError("empty padded data")
    size = data[-1]
    if size < 1 or size > 16 or data[-size:] != bytes([size]) * size:
        raise ValueError("invalid PKCS#7 padding")
    return data[:-size]


def _digest(payload: bytes) -> bytes:
    first = hashlib.sha1(DIGEST_SALT + b" " + payload).digest()
    return hashlib.sha1(DIGEST_SALT + first).digest()


def encrypt_request(payload: dict[str, Any] | str) -> bytes:
    plaintext = (
        payload.encode("utf-8")
        if isinstance(payload, str)
        else json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    encrypted = AES.new(NHN_KEY, AES.MODE_ECB).encrypt(
        _pkcs7_pad(_digest(plaintext) + plaintext)
    )
    return base64.urlsafe_b64encode(encrypted)


def decrypt_response(body: str) -> dict[str, Any]:
    encoded = body.strip().replace("-", "+").replace("_", "/")
    encoded += "=" * ((4 - len(encoded) % 4) % 4)
    decrypted = _pkcs7_unpad(
        AES.new(NHN_KEY, AES.MODE_ECB).decrypt(base64.b64decode(encoded))
    )
    return json.loads(gzip.decompress(decrypted[20:]).decode("utf-8"))


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as file:
        value = json.load(file)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def _save_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.write("\n")
        tmp.replace(path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


START_STATE_VERSION = 1


def _valid_start_response(value: Any) -> dict[str, Any] | None:
    if (
        isinstance(value, dict)
        and value.get("resultCode") == 0
        and value.get("requestId")
    ):
        return value
    return None


def _saved_successful_start(value: dict[str, Any]) -> dict[str, Any] | None:
    if value.get("startStateVersion") == START_STATE_VERSION:
        return _valid_start_response(value.get("lastSuccessfulResponse"))
    return _valid_start_response(value)


def _save_start_response(path: Path, result: dict[str, Any]) -> None:
    previous_success = None
    if path.exists():
        try:
            previous_success = _saved_successful_start(_load_json(path))
        except (OSError, ValueError):
            previous_success = None
    last_success = result if result.get("resultCode") == 0 else previous_success
    state = {
        "startStateVersion": START_STATE_VERSION,
        "latestResultCode": result.get("resultCode"),
        "latestResponse": result,
        "lastSuccessfulResponse": last_success,
    }
    path.unlink(missing_ok=True)
    _save_json(path, state)


def _load_start_response(path: Path) -> dict[str, Any]:
    value = _load_json(path)
    if value.get("startStateVersion") == START_STATE_VERSION:
        if value.get("latestResultCode") != 0:
            raise ValueError("the latest game-start failed")
        response = value.get("latestResponse")
    else:
        response = value
    valid_response = _valid_start_response(response)
    if valid_response is None:
        raise ValueError(f"{path} does not contain a successful game-start response")
    return valid_response


def _first_present(mapping: dict[str, Any], *names: str) -> Any:
    for name in names:
        if mapping.get(name) not in (None, ""):
            return mapping[name]
    return None


class YwpClient:
    def __init__(self, auth_path: Path, session_path: Path):
        self.auth_path = auth_path
        self.session_path = session_path
        self.auth = _load_json(auth_path)
        self.session = _load_json(session_path) if session_path.exists() else {}
        self._master_cache: dict[str, dict[str, Any]] = {}
        self.app_ver = str(self.auth.get("appVer") or self.auth.get("app_ver") or DEFAULT_APP_VER)
        self.os_type = int(self.auth.get("osType") or self.auth.get("os_type") or DEFAULT_OS_TYPE)
        self.device_id = str(_first_present(self.auth, "deviceId", "udkey", "udkeyValue"))
        self.level5_user_id = str(_first_present(self.auth, "level5UserId", "gdkey", "gdkeyValue"))
        self.device_name = str(self.auth.get("deviceName") or DEFAULT_DEVICE_NAME)
        self.model_name = str(self.auth.get("modelName") or DEFAULT_MODEL_NAME)
        self.os_version = str(self.auth.get("osVersion") or DEFAULT_OS_VERSION)
        self.is_l5id_linked = int(self.auth.get("isL5IDLinked") or 1)
        self.app_guard_device_id = str(self.auth.get("appGuardDeviceId") or uuid.uuid4())
        battery_info = self.auth.get("batteryInfo")
        self.battery_info = battery_info if isinstance(battery_info, dict) else dict(DEFAULT_BATTERY_INFO)
        if self.device_id == "None" or self.level5_user_id == "None":
            raise ValueError("auth JSON needs deviceId/udkey and level5UserId/gdkey")

    @property
    def token(self) -> str:
        return str(self.session.get("token") or "0")

    @property
    def user_id(self) -> str:
        return str(self.auth.get("userId") or self.session.get("userId") or "0")

    @property
    def ywp_token(self) -> str:
        return str(self.session.get("ywpToken") or "0")

    @property
    def active_deck_id(self) -> int:
        return int(self.session.get("activeDeckId") or self.auth.get("activeDeckId") or 1)

    @property
    def mst_version(self) -> int:
        return int(self.session.get("mstVersionVer") or self.auth.get("mstVersionVer") or 0)

    def _request_once(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        response = requests.post(
            API_BASE + endpoint,
            headers=DEFAULT_HEADERS,
            data=encrypt_request(payload),
            timeout=30,
        )
        response.raise_for_status()
        decoded = decrypt_response(response.text)
        self._update_session(decoded)
        return decoded

    def _refresh_auth_fields(self, payload: dict[str, Any]) -> None:
        payload.update(
            {
                "appVer": self.app_ver,
                "osType": self.os_type,
                "ywpToken": self.ywp_token,
                "activeDeckId": self.active_deck_id,
                "token": self.token,
                "deviceId": self.device_id,
                "level5UserId": self.level5_user_id,
                "mstVersionVer": self.mst_version,
                "userId": self.user_id,
            }
        )

    def _request(self, endpoint: str, payload: dict[str, Any], authenticate: bool = True) -> dict[str, Any]:
        if authenticate and self.token == "0":
            login_result = self.startup_login()
            if login_result.get("resultCode") != 0:
                return login_result
        if authenticate:
            self._refresh_auth_fields(payload)
        decoded = self._request_once(endpoint, payload)
        if authenticate and decoded.get("resultCode") in SESSION_EXPIRED_RESULT_CODES:
            login_result = self.startup_login()
            if login_result.get("resultCode") != 0:
                return login_result
            self._refresh_auth_fields(payload)
            decoded = self._request_once(endpoint, payload)
        return decoded

    def _update_session(self, response: dict[str, Any]) -> None:
        if response.get("token"):
            self.session["token"] = response["token"]
        if response.get("ywpToken") is not None:
            self.session["ywpToken"] = response.get("ywpToken")
        if response.get("mstVersionMaster"):
            self.session["mstVersionVer"] = response["mstVersionMaster"]
        user_data = response.get("ywp_user_data")
        if isinstance(user_data, dict) and user_data.get("userId"):
            self.session["userId"] = user_data["userId"]
        deck = response.get("ywp_user_youkai_deck")
        if isinstance(deck, str) and deck.split("|", 1)[0].isdigit():
            self.session["activeDeckId"] = int(deck.split("|", 1)[0])
        if self.session_path:
            _save_json(self.session_path, self.session)

    def common_payload(self, **extra: Any) -> dict[str, Any]:
        payload = {
            "appVer": self.app_ver,
            "osType": self.os_type,
            "ywpToken": self.ywp_token,
            "activeDeckId": self.active_deck_id,
            "token": self.token,
            "deviceId": self.device_id,
            "level5UserId": self.level5_user_id,
            "mstVersionVer": self.mst_version,
            "userId": self.user_id,
        }
        if self.auth.get("serverId") or self.session.get("serverId"):
            payload["serverId"] = self.session.get("serverId") or self.auth["serverId"]
        payload.update(extra)
        return payload

    def get_master(self, table_names: str = "ywp_mst_version_resource") -> dict[str, Any]:
        if table_names not in self._master_cache:
            self._master_cache[table_names] = self._request(
                "getMaster.nhn",
                {
                    "appVer": self.app_ver,
                    "deviceId": self.device_id,
                    "level5UserId": "0",
                    "osType": self.os_type,
                    "tableNames": table_names,
                    "userId": "0",
                    "ywpToken": "0",
                },
                authenticate=False,
            )
        return self._master_cache[table_names]

    @staticmethod
    def _master_rows(table_data: str, delimiter: str = "|") -> list[list[str]]:
        return [row.split(delimiter) for row in table_data.split("*") if row]

    def stage_condition_map(self) -> dict[int, dict[str, Any]]:
        response = self.get_master("ywp_mst_stage_condition")
        table_data = response.get("ywp_mst_stage_condition", {}).get("tableData") or ""
        conditions = {}
        for parts in self._master_rows(table_data, "^"):
            if len(parts) < 6 or not parts[0].isdigit():
                continue
            conditions[int(parts[0])] = {
                "conditionId": int(parts[0]),
                "conditionType": int(parts[1] or 0),
                "description": parts[2],
                "value1": int(parts[3] or 0),
                "value2": int(parts[4] or 0),
                "value3": int(parts[5] or 0),
            }
        return conditions

    def stage_conditions(self, stage_id: int) -> list[dict[str, Any]]:
        condition_map = self.stage_condition_map()
        return [
            condition_map[condition_id]
            for condition_id in (stage_id * 10 + number for number in (1, 2, 3))
            if condition_id in condition_map
        ]

    @staticmethod
    def _table_names(table_data: str, name_index: int = 2) -> dict[int, str]:
        names = {}
        for parts in YwpClient._master_rows(table_data):
            if len(parts) > name_index and parts[0].isdigit():
                names[int(parts[0])] = parts[name_index]
        return names

    def item_names(self) -> dict[int, str]:
        table_data = self.get_master("ywp_mst_item").get("ywp_mst_item", {}).get("tableData") or ""
        return self._table_names(table_data)

    def youkai_names(self) -> dict[int, str]:
        table_data = self.get_master("ywp_mst_youkai").get("ywp_mst_youkai", {}).get("tableData") or ""
        return self._table_names(table_data, 1)

    def master_maps(self) -> list[dict[str, Any]]:
        response = self.get_master("ywp_mst_map")
        rows = list(response.get("ywp_mst_map", {}).get("data") or [])
        known_ids = {int(row.get("mapId") or 0) for row in rows if row.get("mapId")}
        for row in self.map().get("ywp_mst_map") or []:
            map_id = int(row.get("mapId") or 0)
            if map_id and map_id not in known_ids:
                rows.append(row)
                known_ids.add(map_id)
        return sorted(rows, key=lambda row: (int(row.get("sort") or 0), int(row.get("mapId") or 0)))

    def master_stages(self, map_id: int | None = None) -> list[dict[str, Any]]:
        response = self.get_master("ywp_mst_stage")
        table_data = response.get("ywp_mst_stage", {}).get("tableData") or ""
        map_names = {
            int(row.get("mapId") or 0): str(row.get("mapName") or "")
            for row in self.master_maps()
            if row.get("mapId")
        }
        condition_map = self.stage_condition_map()
        stages = []
        for row in table_data.split("*"):
            parts = row.split("|")
            if len(parts) < 3 or not parts[0].isdigit():
                continue
            stage_map_id = int(parts[1] or 0)
            if map_id is not None and stage_map_id != map_id:
                continue
            condition_ids = [int(value) for value in parts[8:11] if value.isdigit()]
            stages.append(
                {
                    "stageId": int(parts[0]),
                    "mapId": stage_map_id,
                    "mapName": map_names.get(stage_map_id, ""),
                    "stageName": parts[2],
                    "conditions": [
                        condition_map[condition_id]
                        for condition_id in condition_ids
                        if condition_id in condition_map
                    ],
                }
            )
        return sorted(stages, key=lambda row: (row["mapId"], row["stageId"]))

    def hitodama_shop_products(self) -> list[dict[str, Any]]:
        response = self.get_master("ywp_mst_shop_hitodama_list")
        products = response.get("ywp_mst_shop_hitodama_list", {}).get("data") or []
        return sorted(products, key=lambda row: (int(row.get("sort") or 0), int(row.get("goodsId") or 0)))

    def buy_hitodama(self, goods_id: int) -> dict[str, Any]:
        return self._request("buyHitodama.nhn", self.common_payload(goodsId=goods_id))

    def delete_user(self, character_id: str, final_answer: bool = False) -> dict[str, Any]:
        return self._request(
            "deleteUser.nhn",
            {
                "appVer": self.app_ver,
                "deviceId": self.device_id,
                "characterId": character_id,
                "finalAnswerFlg": 1 if final_answer else 0,
                "level5UserId": self.level5_user_id,
                "mstVersionVer": self.mst_version,
                "osType": self.os_type,
                "userId": "0",
                "ywpToken": "0",
            },
            authenticate=False,
        )

    def _sync_level5_auth(self, active: dict[str, Any]) -> None:
        gdkey_entry = next(
            (entry for entry in active.get("gdkeys") or [] if entry.get("value") == self.level5_user_id),
            None,
        )
        if active.get("udkey"):
            self.auth["udkeySignature"] = active["udkey"].get("signature")
        if gdkey_entry:
            self.auth["gdkeySignature"] = gdkey_entry.get("signature")
        if active.get("sign_nonce"):
            self.auth["signNonce"] = active["sign_nonce"]
        if active.get("sign_timestamp") is not None:
            self.auth["signTimestamp"] = int(active["sign_timestamp"])
        if active.get("is_linked") is not None:
            self.auth["isL5IDLinked"] = int(bool(active["is_linked"]))
            self.is_l5id_linked = self.auth["isL5IDLinked"]
        _save_json(self.auth_path, self.auth)

    def _startup_l5_status(self, startup_device_id: str) -> dict[str, Any]:
        return self._request(
            "getL5IdStatus.nhn",
            {
                "appVer": self.app_ver,
                "deviceId": startup_device_id,
                "afterPurchaseCheck": 0,
                "isNotDistReward": 1,
                "level5UserId": "0",
                "mstVersionVer": self.mst_version,
                "osType": self.os_type,
                "userId": "0",
                "ywpToken": "0",
            },
            authenticate=False,
        )

    def startup_login(self) -> dict[str, Any]:
        init_result = self.init()
        if init_result.get("resultCode") != 0:
            return init_result
        if not init_result.get("apkey") or not init_result.get("l5idUrl"):
            return {"resultCode": -1, "dialogMsg": "init.nhn did not return LEVEL5 ID settings"}
        api_base = str(init_result["l5idUrl"]).rstrip("/")
        apkey = str(init_result["apkey"])
        device_cd = f"{self.device_name}_{self.os_version}"

        startup_device_id = str(self.auth.get("startupUdkey") or self.device_id)
        active = _level5_active(api_base, apkey, self.app_ver, device_cd, startup_device_id)
        l5_status = self._startup_l5_status(startup_device_id)
        if l5_status.get("resultCode") != 0:
            return l5_status
        init_result = self.init()
        if init_result.get("resultCode") != 0:
            return init_result
        master = self._request(
            "getMaster.nhn",
            {
                "appVer": self.app_ver,
                "deviceId": self.device_id,
                "level5UserId": "0",
                "mstVersionVer": self.mst_version,
                "osType": self.os_type,
                "tableNames": STARTUP_MASTER_TABLES,
                "userId": "0",
                "ywpToken": "0",
            },
            authenticate=False,
        )
        if master.get("resultCode") != 0:
            return master
        linked = _level5_active(api_base, apkey, self.app_ver, device_cd, startup_device_id, True)
        gdkeys: list[str] = []
        for key in linked.get("keys") or []:
            for gdkey in key.get("gdkeys") or []:
                value = gdkey.get("value")
                if value and value not in gdkeys:
                    gdkeys.append(value)
        if gdkeys:
            try:
                _get_gdkey_accounts(self.app_ver, self.os_type, self.mst_version, self.device_id, gdkeys)
            except ValueError as exc:
                return {"resultCode": -1, "dialogMsg": str(exc)}
        active = _level5_active(api_base, apkey, self.app_ver, device_cd, self.device_id)
        self._sync_level5_auth(active)
        return self.login()

    def login(self) -> dict[str, Any]:
        if self.mst_version <= 0:
            self.get_master()
        payload = {
            "appVer": self.app_ver,
            "batteryInfo": self.battery_info,
            "deviceId": self.device_id,
            "deviceName": self.device_name,
            "gdkeySignature": _first_present(self.auth, "gdkeySignature", "gdkey_signature"),
            "gdkeyValue": self.level5_user_id,
            "isL5IDLinked": self.is_l5id_linked,
            "level5UserId": self.level5_user_id,
            "modelName": self.model_name,
            "mstVersionVer": self.mst_version,
            "osType": self.os_type,
            "osVersion": self.os_version,
            "signNonce": _first_present(self.auth, "signNonce", "sign_nonce"),
            "signTimestamp": str(_first_present(self.auth, "signTimestamp", "sign_timestamp") or 0),
            "signature": "",
            "udkeySignature": _first_present(self.auth, "udkeySignature", "udkey_signature"),
            "udkeyValue": self.device_id,
            "userId": self.user_id,
            "ywpToken": "0",
        }
        login_result = self._request("login.nhn", payload, authenticate=False)
        if login_result.get("resultCode") != 0:
            return login_result
        if login_result.get("ywp_user_data", {}).get("userId"):
            self.auth["userId"] = str(login_result["ywp_user_data"]["userId"])
            _save_json(self.auth_path, self.auth)
        l5_status = self.get_l5_id_status(is_not_dist_reward=0)
        if l5_status.get("resultCode") != 0:
            return l5_status
        return login_result

    def get_l5_id_status(self, is_not_dist_reward: int = 1, after_purchase_check: int = 0) -> dict[str, Any]:
        return self._request(
            "getL5IdStatus.nhn",
            self.common_payload(
                afterPurchaseCheck=after_purchase_check,
                isNotDistReward=is_not_dist_reward,
            ),
        )

    def init(self) -> dict[str, Any]:
        return self._request(
            "init.nhn",
            {
                "appGuardDeviceId": self.app_guard_device_id,
                "appVer": self.app_ver,
                "deviceId": self.device_id,
                "level5UserId": "0",
                "mstVersionVer": self.mst_version,
                "osType": self.os_type,
                "signature": "",
                "userId": "0",
                "ywpToken": "0",
            },
            authenticate=False,
        )

    def web_page(self, path: str, params: dict[str, Any]) -> requests.Response:
        response = requests.get(
            urllib.parse.urljoin(API_BASE, path),
            params=params,
            headers=IPHONE_WEB_HEADERS,
            timeout=30,
        )
        response.raise_for_status()
        return response

    def web_account(self) -> dict[str, Any]:
        user_data = self.map().get("ywp_user_data") or {}
        user_id = str(user_data.get("userId") or self.user_id)
        params = {"webviewId": "NOTICE", "userId": user_id}
        response = self.web_page("web/viewpage.nhn", params)
        text = response.text
        web_user_match = re.search(r"[?&]userId=(\d+)", text)
        identity = {
            "resultCode": 0,
            "sourceUrl": response.url,
            "userId": user_id,
            "webUserId": web_user_match.group(1) if web_user_match else "",
            "characterId": str(user_data.get("characterId") or ""),
            "playerName": str(user_data.get("playerName") or ""),
            "webCode": str(user_data.get("webCode") or ""),
        }
        for key in ("characterId", "playerName", "webCode"):
            match = re.search(rf'["\']{key}["\']\s*[:=]\s*["\']([^"\']+)', text)
            if match:
                identity[key] = html.unescape(match.group(1))
        return identity

    def map(self) -> dict[str, Any]:
        return self._request("map.nhn", self.common_payload())

    def get_mission(self) -> dict[str, Any]:
        return self._request("getMission.nhn", self.common_payload())

    def user_info_refresh(self, require_info_list: list[str] | tuple[str, ...]) -> dict[str, Any]:
        return self._request(
            "userInfoRefresh.nhn",
            self.common_payload(requireInfoList=list(require_info_list)),
        )

    @staticmethod
    def parse_tutorial_list(value: Any) -> list[dict[str, int]]:
        rows: list[dict[str, int]] = []
        if isinstance(value, str):
            for row in value.split("*"):
                parts = row.split("|")
                if len(parts) < 3 or not all(part.lstrip("-").isdigit() for part in parts[:3]):
                    continue
                rows.append(
                    {
                        "tutorialType": int(parts[0]),
                        "tutorialId": int(parts[1]),
                        "tutorialStatus": int(parts[2]),
                    }
                )
        elif isinstance(value, list):
            for row in value:
                if not isinstance(row, dict):
                    continue
                rows.append(
                    {
                        "tutorialType": int(row.get("tutorialType") or row.get("tutorial_type") or 0),
                        "tutorialId": int(row.get("tutorialId") or row.get("tutorial_id") or 0),
                        "tutorialStatus": int(row.get("tutorialStatus") or row.get("tutorial_status") or 0),
                    }
                )
        return rows

    def tutorial_state(self) -> tuple[list[dict[str, int]], int]:
        response = self.login()
        rows = self.parse_tutorial_list(response.get("ywp_user_tutorial_list"))
        if rows or response.get("resultCode") != 0:
            return rows, int(response.get("resultCode") or 0)
        response = self.user_info_refresh(["ywp_user_tutorial_list"])
        return self.parse_tutorial_list(response.get("ywp_user_tutorial_list")), int(response.get("resultCode") or 0)

    def tutorial_rows(self) -> list[dict[str, int]]:
        return self.tutorial_state()[0]

    def tutorial_status(self, tutorial_type: int, tutorial_id: int) -> int:
        for row in self.tutorial_rows():
            if row["tutorialType"] == tutorial_type and row["tutorialId"] == tutorial_id:
                return row["tutorialStatus"]
        return -1

    def update_tutorial_flag(self, tutorial_type: int, tutorial_id: int, tutorial_status: int) -> dict[str, Any]:
        return self._request(
            "updateTutorialFlg.nhn",
            self.common_payload(
                tutorialType=tutorial_type,
                tutorialId=tutorial_id,
                tutorialStatus=tutorial_status,
            ),
        )

    @staticmethod
    def _deck_ids_from_table(value: Any) -> list[int]:
        if isinstance(value, str) and value:
            parts = value.split("*", 1)[0].split("|")
            if len(parts) >= 6 and all(part.isdigit() for part in parts[1:6]):
                return [int(part) for part in parts[1:6]]
        if isinstance(value, list):
            for row in value:
                if not isinstance(row, dict):
                    continue
                ids = [
                    int(row.get(name) or row.get(lower_name) or 0)
                    for name, lower_name in (
                        ("middleYoukaiId", "middleYoukaiID"),
                        ("middleLeftYoukaiId", "middleLeftYoukaiID"),
                        ("middleRightYoukaiId", "middleRightYoukaiID"),
                        ("farLeftYoukaiId", "farLeftYoukaiID"),
                        ("farRightYoukaiId", "farRightYoukaiID"),
                    )
                ]
                if all(ids):
                    return ids
        return []

    def current_deck_ids(self) -> list[int]:
        response = self.user_info_refresh(["ywp_user_youkai_deck"])
        ids = self._deck_ids_from_table(response.get("ywp_user_youkai_deck"))
        if ids:
            return ids
        response = self.login()
        return self._deck_ids_from_table(response.get("ywp_user_youkai_deck"))

    def deck_edit(self, youkai_ids: list[int] | tuple[int, ...]) -> dict[str, Any]:
        ids = [int(youkai_id) for youkai_id in youkai_ids]
        if len(ids) != 5 or any(youkai_id <= 0 for youkai_id in ids):
            raise ValueError("deck_edit requires exactly five positive youkai IDs")
        return self._request(
            "deckEdit.nhn",
            self.common_payload(youkaiIdList=[{"youkaiId": youkai_id} for youkai_id in ids]),
        )

    @staticmethod
    def _stage_cleared(stage_id: int, state: dict[str, Any]) -> bool:
        rows = state.get("ywp_user_stage")
        if isinstance(rows, str):
            for row in rows.split("*"):
                parts = row.split("|")
                if len(parts) >= 2 and parts[0].isdigit() and int(parts[0]) == stage_id:
                    return int(parts[1] or 0) != 0
        elif isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and int(row.get("stageId") or 0) == stage_id:
                    return int(row.get("stageStatus") or 0) != 0
        return False

    @staticmethod
    def _tutorial_pending(row: dict[str, int]) -> bool:
        if row["tutorialStatus"] == 0:
            return True
        return (
            row["tutorialType"] == TUTORIAL_OPENING_TYPE
            and row["tutorialId"] == TUTORIAL_OPENING_ID
            and row["tutorialStatus"] < 8
        )

    def _auto_tutorial_deck_edit(self, dry_run: bool) -> tuple[int, dict[str, Any], int]:
        action: dict[str, Any] = {"type": "deckEdit"}
        deck_ids = self.current_deck_ids()
        action["youkaiIdList"] = deck_ids
        if dry_run:
            action["dryRun"] = True
            return 0, action, 7
        if len(deck_ids) != 5:
            action["error"] = "current deck was unavailable"
            return 1, action, 6
        result = self.deck_edit(deck_ids)
        action["resultCode"] = result.get("resultCode")
        if result.get("resultCode") != 0:
            return int(result.get("resultCode") or 1), action, 6
        return 0, action, 7

    def auto_tutorial(self, clear_time_sec: int = DEFAULT_CLEAR_TIME_SEC, dry_run: bool = False) -> dict[str, Any]:
        actions: list[dict[str, Any]] = []
        status = self.tutorial_status(TUTORIAL_OPENING_TYPE, TUTORIAL_OPENING_ID)
        if status < 0:
            status = 0
        for stage_id, target_status in TUTORIAL_STAGE_TARGETS.items():
            action: dict[str, Any] = {"type": "quest", "stageId": stage_id, "targetStatus": target_status}
            if status >= target_status:
                action["skipped"] = True
                actions.append(action)
                if stage_id == 1001004 and status == 6:
                    deck_result_code, deck_action, status = self._auto_tutorial_deck_edit(dry_run)
                    actions.append(deck_action)
                    if deck_result_code != 0:
                        return {"resultCode": deck_result_code, "actions": actions, "tutorialStatus": status}
                continue
            state = self.user_info_refresh(["ywp_user_stage"])
            if state.get("resultCode") not in (None, 0):
                action["resultCode"] = state.get("resultCode")
                actions.append(action)
                return {"resultCode": state.get("resultCode"), "actions": actions, "tutorialStatus": status}
            cleared = self._stage_cleared(stage_id, state)
            if cleared:
                action["type"] = "updateTutorialFlg"
                if dry_run:
                    action["dryRun"] = True
                    status = target_status
                else:
                    update = self.update_tutorial_flag(TUTORIAL_OPENING_TYPE, TUTORIAL_OPENING_ID, target_status)
                    action["resultCode"] = update.get("resultCode")
                    if update.get("resultCode") != 0:
                        actions.append(action)
                        return {"resultCode": update.get("resultCode"), "actions": actions, "tutorialStatus": status}
                    status = target_status
            elif dry_run:
                action["dryRun"] = True
                status = target_status
            else:
                result = self.clear_stage(stage_id, clear_time_sec=clear_time_sec)
                action["resultCode"] = result.get("resultCode")
                action["gameStartAttempts"] = result.get("gameStartAttempts")
                action["gameEndAttempts"] = result.get("gameEndAttempts")
                if result.get("resultCode") != 0:
                    actions.append(action)
                    return {"resultCode": result.get("resultCode"), "actions": actions, "tutorialStatus": status}
                status = target_status
            actions.append(action)
            if stage_id == 1001004 and status == 6:
                deck_result_code, deck_action, status = self._auto_tutorial_deck_edit(dry_run)
                actions.append(deck_action)
                if deck_result_code != 0:
                    return {"resultCode": deck_result_code, "actions": actions, "tutorialStatus": status}
        return {"resultCode": 0, "actions": actions, "tutorialStatus": status, "dryRun": dry_run}

    @staticmethod
    def _stage_progress_ready(stage_id: int, state: dict[str, Any]) -> bool | None:
        if stage_id % 1000 <= 1:
            return None
        prerequisite_id = stage_id - 1
        rows = state.get("ywp_user_stage")
        if isinstance(rows, str):
            if not rows:
                return None
            for row in rows.split("*"):
                parts = row.split("|")
                if len(parts) >= 2 and parts[0].isdigit() and int(parts[0]) == prerequisite_id:
                    return int(parts[1] or 0) != 0
            return False
        if isinstance(rows, list):
            found = False
            for row in rows:
                if isinstance(row, dict) and int(row.get("stageId") or 0) == prerequisite_id:
                    found = True
                    if int(row.get("stageStatus") or 0) != 0:
                        return True
            return False if found or rows else None
        return None

    def _wait_for_stage_progress(
        self,
        stage_id: int,
        timeout_sec: float = 20.0,
        interval_sec: float = 1.0,
    ) -> tuple[bool | None, dict[str, Any]]:
        if stage_id % 1000 <= 1:
            return None, {}
        deadline = time.monotonic() + timeout_sec
        state: dict[str, Any] = {}
        while True:
            state = self.user_info_refresh(BATTLE_STATE_TABLES)
            if state.get("resultCode") != 0:
                return None, state
            ready = self._stage_progress_ready(stage_id, state)
            if ready is not False:
                return ready, state
            if time.monotonic() >= deadline:
                return False, state
            time.sleep(interval_sec)

    def _wait_for_battle_state(
        self,
        start_response: dict[str, Any],
        stage_id: int,
        timeout_sec: float = 20.0,
        interval_sec: float = 1.0,
    ) -> tuple[bool | None, dict[str, Any]]:
        request_id = str(start_response.get("requestId") or "")
        deadline = time.monotonic() + timeout_sec
        state: dict[str, Any] = {}
        while True:
            state = self.user_info_refresh(BATTLE_STATE_TABLES)
            if state.get("resultCode") != 0:
                return None, state
            observed_request_id = str(state.get("ywp_user_requestid") or "")
            request_ready = None if not observed_request_id else observed_request_id == request_id
            progress_ready = self._stage_progress_ready(stage_id, state)
            if request_ready is not False and progress_ready is not False:
                if request_ready is True or progress_ready is True:
                    return True, state
                return None, state
            if time.monotonic() >= deadline:
                return False, state
            time.sleep(interval_sec)

    def game_start(self, stage_id: int, battle_type: int = 1) -> dict[str, Any]:
        return self._request(
            "gameStart.nhn",
            self.common_payload(
                stageId=stage_id,
                battleType=battle_type,
                battleCode="",
                retryFlg=0,
            ),
        )

    @staticmethod
    def _enemy_clear_results(
        start_response: dict[str, Any], finish_type: int = 0, user_results: list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        def lot_rows(value: Any) -> list[tuple[str, str]]:
            rows = []
            if isinstance(value, str):
                for row in value.split("*"):
                    parts = row.split("|")
                    if len(parts) >= 2:
                        rows.append((parts[0], parts[1]))
            elif isinstance(value, list):
                for row in value:
                    if isinstance(row, dict):
                        rows.append((str(row.get("lotPattern") or ""), str(row.get("lotResult") or "")))
            return rows

        skill_usage = [min(3, int(result.get("skillUseNum") or 0)) for result in user_results or []]

        def lot_mismatch(row: tuple[str, str]) -> int:
            mismatch = 0
            for index, digit in enumerate(row[0]):
                if not digit.isdigit():
                    continue
                expected = skill_usage[index] if index < len(skill_usage) else 0
                mismatch += abs(int(digit) - expected)
            return mismatch

        results = []
        for index, enemy in enumerate(start_response.get("enemyYoukaiList") or [], 1):
            rows = lot_rows(enemy.get("lotYoukaiInfoList"))
            lot_pattern, lot_result = min(rows, key=lot_mismatch) if rows else ("00000", "")
            results.append(
                {
                    "deadEndOrder": index,
                    "deadEndType": 0,
                    "dropItemCheckKey": "00000",
                    "dropItemFlg": 0,
                    "dropItemId": 0,
                    "dropTreasureFlg": 0,
                    "dropTreasureId": 0,
                    "dropYoukaiCheckKey": lot_pattern or "00000",
                    "dropYoukaiFlg": 1 if lot_result.startswith("1") else 0,
                    "enemyId": int(enemy["enemyId"]),
                    "itemId": 0,
                    "useItemLLarge": 0,
                    "useItemLarge": 0,
                    "useItemMiddle": 0,
                    "useItemSmall": 0,
                }
            )
        if results and finish_type:
            results[-1]["deadEndType"] = finish_type
        return results

    @staticmethod
    def _enemy_retire_results(start_response: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {
                "defeatFlg": 0,
                "enemyId": int(enemy["enemyId"]),
                "hp": int(enemy.get("hp", 0)),
            }
            for enemy in start_response.get("enemyYoukaiList") or []
        ]

    @staticmethod
    def _user_results(
        start_response: dict[str, Any], damage_total: int, erase_total: int, erase_max: int
    ) -> list[dict[str, Any]]:
        users = start_response.get("userYoukaiList") or []
        attack_total = sum(max(1, int(youkai.get("atkPower", 1))) for youkai in users) or len(users)
        damage_done = 0
        erase_done = 0
        results = []
        for index, youkai in enumerate(users):
            remaining = len(users) - index
            if index == len(users) - 1:
                damage = damage_total - damage_done
                erase_num = erase_total - erase_done
            else:
                damage = round(damage_total * max(1, int(youkai.get("atkPower", 1))) / attack_total)
                damage = max(0, min(damage, damage_total - damage_done))
                erase_num = (erase_total - erase_done) // remaining
            damage_done += damage
            erase_done += erase_num
            erase_size = max(erase_num, round(erase_num * 2.1))
            per_youkai_max = max(2, min(erase_max, max(2, erase_num // 3))) if erase_max else 0
            results.append(
                {
                    "damageMax": max(0, min(damage, round(damage * 0.3))),
                    "damageTotal": damage,
                    "eraseNum": erase_num,
                    "eraseSize": erase_size,
                    "eraseSizeMax": per_youkai_max,
                    "linkSizeMax": per_youkai_max,
                    "recoveryActual": 0,
                    "recoveryMax": 0,
                    "sSkillUseNum": 0,
                    "skillUseNum": 0,
                    "youkaiId": int(youkai["youkaiId"]),
                }
            )
        return results

    @staticmethod
    def _star_targets(conditions: list[dict[str, Any]] | None) -> dict[str, Any]:
        targets: dict[str, Any] = {
            "score": 0,
            "max_clear_time": 0,
            "min_erase": 0,
            "max_erase": 0,
            "min_size": 0,
            "min_link": 0,
            "combo": 0,
            "bonus": 0,
            "fever": 0,
            "skill_uses": 0,
            "max_enemy_attacks": 0,
            "hp_rate": 0,
            "finish_type": 0,
            "specific": {},
        }
        for condition in conditions or []:
            condition_type = int(condition.get("conditionType") or 0)
            value1 = int(condition.get("value1") or 0)
            value2 = int(condition.get("value2") or 0)
            value3 = int(condition.get("value3") or 0)
            if condition_type == 1:
                targets["score"] = max(targets["score"], value1)
            elif condition_type == 3:
                targets["max_clear_time"] = min(targets["max_clear_time"] or value1, value1)
            elif condition_type == 4:
                targets["max_erase"] = min(targets["max_erase"] or value1, value1)
            elif condition_type == 6:
                targets["finish_type"] = value1
            elif condition_type == 8 and not targets["finish_type"]:
                targets["finish_type"] = -1
            elif condition_type == 10:
                targets["min_link"] = max(targets["min_link"], value1)
            elif condition_type == 11:
                targets["min_size"] = max(targets["min_size"], value1)
            elif condition_type == 14:
                targets["combo"] = max(targets["combo"], value1)
            elif condition_type == 15:
                targets["bonus"] = max(targets["bonus"], value1)
            elif condition_type == 16:
                targets["fever"] = max(targets["fever"], value1)
            elif condition_type == 24:
                targets["skill_uses"] = max(targets["skill_uses"], value1)
            elif condition_type == 25:
                targets["min_erase"] = max(targets["min_erase"], value1)
            elif condition_type == 27:
                targets["hp_rate"] = max(targets["hp_rate"], value1)
            elif condition_type == 28:
                targets["max_enemy_attacks"] = min(targets["max_enemy_attacks"] or value1, value1)
            elif condition_type in (31, 32, 33, 34):
                specific = targets["specific"].setdefault(value1, {"erase": 0, "link": 0, "skill": 0, "size": 0})
                if condition_type == 31:
                    specific["erase"] = max(specific["erase"], value3)
                elif condition_type == 32:
                    specific["link"] = max(specific["link"], value2)
                elif condition_type == 33:
                    specific["skill"] = max(specific["skill"], value2)
                elif condition_type == 34:
                    specific["size"] = max(specific["size"], value2)
        return targets

    def _game_end_payload(
        self,
        start_response: dict[str, Any],
        stage_id: int,
        battle_type: int,
        clear: bool,
        score: int,
        clear_time_sec: int,
        star_conditions: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        targets = self._star_targets(star_conditions)
        users = start_response.get("userYoukaiList") or []
        enemies = start_response.get("enemyYoukaiList") or []
        user_hp = sum(int(youkai.get("hp", 0)) for youkai in users)
        enemy_hp = sum(int(enemy.get("hp", 0)) for enemy in enemies)
        score_target = max(0, int(targets["score"] or 0) - 10000)
        if clear:
            if targets["max_clear_time"]:
                clear_time_sec = max(1, min(clear_time_sec, int(targets["max_clear_time"]) - 1))
        damage_total = enemy_hp + min(10, max(0, len(users))) if clear else 0
        erase_total = 0
        if clear:
            consts = {
                str(const.get("mstKey") or ""): float(const.get("mstValue") or 0)
                for const in start_response.get("ywp_mst_game_const") or []
            }
            rate1 = consts.get("blockSizeRate1", 0.0193)
            rate2 = consts.get("blockSizeRate2", 0.0586)
            rate3 = consts.get("blockSizeRate3", 0.1379)
            expected_size = max(2.0, float(targets["min_size"] or 0), float(targets["min_link"] or 0) / 2.0)
            if expected_size >= 3:
                expected_rate = rate3
            elif expected_size >= 2:
                expected_rate = rate2 + (rate3 - rate2) * (expected_size - 2)
            else:
                expected_rate = rate1 + (rate2 - rate1) * (expected_size - 1)
            attack_powers = [max(1, int(youkai.get("atkPower", 1))) for youkai in users]
            average_attack = sum(attack_powers) / max(1, len(attack_powers))
            damage_per_erase = max(1.0, average_attack * expected_rate * 1.15)
            erase_total = max(10, min(200, math.ceil(damage_total / damage_per_erase)))
            erase_total = max(
                erase_total,
                int(targets["min_erase"] or 0),
                int(targets["combo"] or 0),
                int(targets["skill_uses"] or 0) * 20,
                int(targets["fever"] or 0) * 30,
            )
            auto_score = score <= 0
            if auto_score:
                score_adjust = consts.get("scoreAdjustNumA", 11.223)
                score = round(damage_total * score_adjust * 1.2)
            score = max(score, score_target)
            if auto_score and score_target:
                score += 1
            if score and not targets["max_erase"]:
                erase_total = max(erase_total, min(350, score // 3000))
            if targets["max_erase"] and erase_total > int(targets["max_erase"]):
                erase_total = int(targets["max_erase"])
        erase_max = max(
            4 if clear else 0,
            int(targets["min_size"] or 0),
            *[int(specific.get("size") or 0) for specific in targets["specific"].values()],
        )
        link_max = max(
            erase_max,
            int(targets["min_link"] or 0),
            *[int(specific.get("link") or 0) for specific in targets["specific"].values()],
        )
        attack_num = 0
        recv_damage = 0
        if clear and not targets["max_enemy_attacks"] and not targets["hp_rate"]:
            for enemy in enemies:
                enemy_attacks = max(1, clear_time_sec // max(1, int(enemy.get("actionTurn", 10))))
                attack_num += enemy_attacks
                recv_damage += enemy_attacks * int(enemy.get("atkPower", 0))
        user_results = self._user_results(start_response, damage_total, erase_total, erase_max)
        skill_uses = int(targets["skill_uses"] or 0)
        if skill_uses and user_results:
            for index in range(skill_uses):
                result = max(user_results, key=lambda row: int(row["eraseNum"]) - int(row["skillUseNum"]) * 20)
                result["skillUseNum"] = int(result["skillUseNum"]) + 1
        for result in user_results:
            result["linkSizeMax"] = link_max
            specific = targets["specific"].get(int(result["youkaiId"]))
            if not specific:
                continue
            result["eraseNum"] = max(int(result["eraseNum"]), int(specific.get("erase") or 0))
            result["eraseSize"] = max(int(result["eraseNum"]), round(int(result["eraseNum"]) * 2.1))
            result["eraseSizeMax"] = max(int(result["eraseSizeMax"]), int(specific.get("size") or 0))
            result["linkSizeMax"] = max(int(result["linkSizeMax"]), int(specific.get("link") or 0))
            result["skillUseNum"] = max(int(result["skillUseNum"]), int(specific.get("skill") or 0))
        if user_results:
            erase_total = sum(int(result["eraseNum"]) for result in user_results)
            erase_size_total = sum(int(result["eraseSize"]) for result in user_results)
            erase_max = max(int(result["eraseSizeMax"]) for result in user_results)
            link_max = max(int(result["linkSizeMax"]) for result in user_results)
        else:
            erase_size_total = 0
        finish_type = int(targets["finish_type"] or 0)
        if finish_type == -1:
            finish_type = int(users[0].get("youkaiId", 1)) if users else 1
        return self.common_payload(
            requestId=str(start_response["requestId"]),
            stageId=stage_id,
            battleType=battle_type,
            bonusBlockNum=int(targets["bonus"] or 0) if clear else 0,
            cheatFlg=0,
            clearTimeLongSec=0,
            clearTimeSec=clear_time_sec,
            comboMax=max(1 if clear else 0, int(targets["combo"] or 0)),
            damageTotal=damage_total,
            enemyYoukaiResultList=self._enemy_clear_results(start_response, finish_type, user_results),
            eraseNumTotal=erase_total,
            eraseSizeAve=f"{erase_size_total / max(1, erase_total):.2f}",
            eraseSizeMax=erase_max,
            eventPoint=0,
            eventSubPoint=0,
            eventTeamPoint=0,
            feverTimeNum=int(targets["fever"] or 0) if clear else 0,
            linkSizeMax=link_max,
            pauseAtkNum=0,
            recvDamageTotal=recv_damage,
            resultRecvAtkNum=attack_num,
            resultYoukaiHP=max(1, user_hp - recv_damage),
            score=score,
            scoreLog="",
            spMissionIntValue1=0,
            suspendFlg=0,
            themeResultList=[],
            userYoukaiResultList=user_results,
            ywp_mst_game_const=self._game_consts(start_response),
        )

    def game_end(
        self,
        start_response: dict[str, Any],
        stage_id: int,
        battle_type: int = 1,
        score: int = 0,
        clear_time_sec: int = DEFAULT_CLEAR_TIME_SEC,
        star_conditions: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "gameEnd.nhn",
            self._game_end_payload(start_response, stage_id, battle_type, True, score, clear_time_sec, star_conditions),
        )

    def _ensure_opening_tutorial_ready(self, stage_id: int) -> dict[str, Any] | None:
        if stage_id != 1001005:
            return None
        status = self.tutorial_status(TUTORIAL_OPENING_TYPE, TUTORIAL_OPENING_ID)
        if status == 6:
            deck_ids = self.current_deck_ids()
            if len(deck_ids) != 5:
                return {
                    "resultCode": 1,
                    "dialogMsg": "チュートリアル用のデッキ情報を取得できませんでした。",
                    "questPhase": "tutorial",
                }
            result = self.deck_edit(deck_ids)
            result["questPhase"] = "tutorial"
            result["tutorialStatusBefore"] = status
            return result if result.get("resultCode") != 0 else None
        if 0 <= status < 6:
            return {
                "resultCode": 1,
                "dialogMsg": "先に tutorial-auto でオープニングチュートリアルを進めてください。",
                "questPhase": "tutorial",
                "tutorialStatus": status,
            }
        return None

    def clear_stage(
        self,
        stage_id: int,
        battle_type: int = 1,
        score: int = 0,
        clear_time_sec: int = DEFAULT_CLEAR_TIME_SEC,
    ) -> dict[str, Any]:
        if clear_time_sec < 0:
            raise ValueError("clear_time_sec must be non-negative")
        conditions = self.stage_conditions(stage_id)
        tutorial_error = self._ensure_opening_tutorial_ready(stage_id)
        if tutorial_error is not None:
            tutorial_error["starConditionList"] = conditions
            return tutorial_error
        pre_start_ready, pre_start_state = self._wait_for_stage_progress(stage_id)
        start = self.game_start(stage_id, battle_type)
        start["preStartStateReady"] = pre_start_ready
        start["preStartStateResultCode"] = pre_start_state.get("resultCode")
        if start.get("resultCode") != 0 or not start.get("requestId"):
            start["questPhase"] = "gameStart"
            start["starConditionList"] = conditions
            return start
        time.sleep(clear_time_sec)
        result = self.game_end(start, stage_id, battle_type, score, clear_time_sec, conditions)
        game_end_attempts = 1
        game_start_attempts = 1
        if result.get("resultCode") in TRANSIENT_BATTLE_RESULT_CODES:
            battle_state_ready, battle_state = self._wait_for_battle_state(start, stage_id)
            result["firstGameEndResultCode"] = result.get("resultCode")
            result["battleStateReady"] = battle_state_ready
            result["battleStateResultCode"] = battle_state.get("resultCode")
            if battle_state_ready is not False:
                retry_start = self.game_start(stage_id, battle_type)
                game_start_attempts += 1
                if retry_start.get("resultCode") != 0 or not retry_start.get("requestId"):
                    retry_start["questPhase"] = "gameStart"
                    retry_start["firstGameEndResultCode"] = result.get("resultCode")
                    retry_start["battleStateReady"] = battle_state_ready
                    retry_start["battleStateResultCode"] = battle_state.get("resultCode")
                    retry_start["gameStartAttempts"] = game_start_attempts
                    retry_start["gameEndAttempts"] = game_end_attempts
                    retry_start["starConditionList"] = conditions
                    return retry_start
                time.sleep(clear_time_sec)
                retry = self.game_end(retry_start, stage_id, battle_type, score, clear_time_sec, conditions)
                game_end_attempts += 1
                retry["firstGameEndResultCode"] = result.get("resultCode")
                retry["battleStateReady"] = battle_state_ready
                retry["battleStateResultCode"] = battle_state.get("resultCode")
                retry["retriedWithNewBattle"] = True
                result = retry
        result["questPhase"] = "gameEnd"
        result["preStartStateReady"] = pre_start_ready
        result["preStartStateResultCode"] = pre_start_state.get("resultCode")
        result["gameStartAttempts"] = game_start_attempts
        result["gameEndAttempts"] = game_end_attempts
        result["starConditionList"] = conditions
        return result

    @staticmethod
    def _game_consts(start_response: dict[str, Any]) -> list[dict[str, Any]]:
        wanted = {
            "blockComboAdjustNumA",
            "blockComboAdjustNumB",
            "blockSizeAdjustA",
            "blockSizeAdjustB",
            "blockSizeAdjustC",
            "blockSizeAdjustSkillA",
            "blockSizeAdjustSkillB",
            "blockSizeAdjustSkillC",
            "blockSizeRate1",
            "blockSizeRate2",
            "blockSizeRate3",
            "comboEnableSec",
            "comboEnableSize",
            "damageSwitchSize",
            "feverDamageAdjustNum",
            "feverScoreAdjustNum",
            "saBlockSizeAdjustSubA",
            "saBlockSizeAdjustSubB",
            "saBlockSizeAdjustSubC",
            "scoreAdjustNumA",
            "scoreAdjustNumB",
            "skillGaugeIncrementSize1",
            "skillGaugeIncrementSize2",
            "skillGaugeIncrementSize3",
        }
        consts = [
            const
            for const in start_response.get("ywp_mst_game_const") or []
            if const.get("mstKey") in wanted
        ]
        consts.sort(key=lambda const: const["mstKey"])
        integer_keys = {"comboEnableSize", "damageSwitchSize"}
        return [
            {
                "constType": int(const["constType"]),
                "mstKey": const["mstKey"],
                "mstValue": str(const["mstValue"])
                if const["mstKey"] in integer_keys
                else f"{float(const['mstValue']):.6f}",
            }
            for const in consts
        ]

    def _game_retire_payload(
        self, start_response: dict[str, Any], stage_id: int, battle_type: int
    ) -> dict[str, Any]:
        user_hp = sum(
            int(youkai.get("hp", 0))
            for youkai in start_response.get("userYoukaiList") or []
        )
        return self.common_payload(
            requestId=str(start_response["requestId"]),
            stageId=stage_id,
            battleType=battle_type,
            bonusBlockNum=0,
            comboMax=0,
            damageTotal=0,
            enemyYoukaiResultList=self._enemy_retire_results(start_response),
            eraseNumTotal=0,
            eraseSizeMax=0,
            feverTimeNum=0,
            pauseAtkNum=0,
            recvDamageTotal=user_hp,
            score=0,
            scoreLog="",
            skillNumTotal=0,
            userYoukaiResultList=self._user_results(start_response, 0, 0, 0),
            ywp_mst_game_const=self._game_consts(start_response),
        )

    def game_retire(
        self, start_response: dict[str, Any], stage_id: int, battle_type: int = 1
    ) -> dict[str, Any]:
        return self._request(
            "gameRetire.nhn",
            self._game_retire_payload(start_response, stage_id, battle_type),
        )


class _FirstFormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.action: str | None = None
        self.inputs: dict[str, str] = {}
        self._in_form = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value for name, value in attrs}
        if tag == "form" and self.action is None:
            self.action = values.get("action")
            self._in_form = True
        elif tag == "input" and self._in_form and values.get("name"):
            self.inputs[values["name"]] = values.get("value") or ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._in_form = False


def _first_form(url: str, body: str) -> tuple[str, dict[str, str]]:
    parser = _FirstFormParser()
    parser.feed(body)
    if not parser.action:
        raise ValueError("LEVEL5 ID login form was not found")
    return urllib.parse.urljoin(url, parser.action), parser.inputs


def _post_nhn(endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
    response = requests.post(
        API_BASE + endpoint,
        headers=DEFAULT_HEADERS,
        data=encrypt_request(payload),
        timeout=30,
    )
    response.raise_for_status()
    return decrypt_response(response.text)


def _bootstrap_init(
    app_ver: str,
    os_type: int,
    device_id: str,
    app_guard_device_id: str | None = None,
) -> tuple[dict[str, Any], int]:
    init = _post_nhn(
        "init.nhn",
        {
            "appGuardDeviceId": app_guard_device_id or str(uuid.uuid4()),
            "appVer": app_ver,
            "deviceId": device_id,
            "level5UserId": "0",
            "mstVersionVer": 0,
            "osType": os_type,
            "signature": "",
            "userId": "0",
            "ywpToken": "0",
        },
    )
    mst_version = int(init.get("mstVersionMaster") or 0)
    if init.get("resultCode") == 0 and mst_version > 0:
        return init, mst_version
    master = _post_nhn(
        "getMaster.nhn",
        {
            "appVer": app_ver,
            "deviceId": device_id,
            "level5UserId": "0",
            "osType": os_type,
            "tableNames": "ywp_mst_version_resource",
            "userId": "0",
            "ywpToken": "0",
        },
    )
    return init, int(master.get("mstVersionMaster") or mst_version)


def _level5_active(
    api_base: str,
    apkey: str,
    app_ver: str,
    device_cd: str,
    udkey: str | None = None,
    response_style: bool = False,
) -> dict[str, Any]:
    params = {
        "apkey": apkey,
        "device_cd": device_cd,
        "device_type_cd": "IOS",
    }
    if response_style:
        params["response_style"] = "1"
    params["sign"] = "true"
    if udkey:
        params["udkey"] = udkey
    params["version"] = app_ver
    response = requests.get(
        f"{api_base}/api/v1/active/", params=params, headers=LEVEL5_HEADERS, timeout=30
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("result"):
        raise ValueError(f"LEVEL5 ID active failed: {result.get('code')} {result.get('message')}")
    return result


def _level5_create_gdkey(api_base: str, apkey: str, udkey: str) -> str:
    response = requests.get(
        f"{api_base}/api/v1/create_gdkey",
        params={"apkey": apkey, "udkey": udkey},
        headers=LEVEL5_HEADERS,
        timeout=30,
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("result") or not result.get("gdkey"):
        raise ValueError(f"LEVEL5 ID create_gdkey failed: {result.get('code')} {result.get('message')}")
    return result["gdkey"]


def _level5_login_error(body: str) -> str | None:
    match = re.search(r'<p class="errorTxt">\s*(.*?)\s*</p>', body, re.DOTALL)
    if not match:
        return None
    text = re.sub(r"<[^>]+>", "", match.group(1))
    return re.sub(r"\s+", " ", html.unescape(text)).strip() or None


def _follow_redirects(
    session: requests.Session,
    response: requests.Response,
    terminal_netloc: str | None = None,
    callback_params: dict[str, str] | None = None,
) -> requests.Response:
    for _ in range(10):
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = response.headers.get("location")
        if not location:
            raise ValueError("redirect response did not include a location")
        next_url = urllib.parse.urljoin(response.url, location)
        parts = urllib.parse.urlsplit(next_url)
        if (
            callback_params
            and terminal_netloc
            and parts.netloc == terminal_netloc
            and parts.path == "/api/v1/link_account"
            and "code" in urllib.parse.parse_qs(parts.query)
        ):
            query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
            query.update(callback_params)
            next_url = urllib.parse.urlunsplit(
                (parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(query), parts.fragment)
            )
            parts = urllib.parse.urlsplit(next_url)
        if parts.scheme not in ("http", "https"):
            if terminal_netloc and urllib.parse.urlsplit(response.url).netloc == terminal_netloc:
                return response
            raise ValueError("LEVEL5 ID authorization redirected to an unsupported URL scheme")
        response = session.get(next_url, allow_redirects=False, timeout=30)
    raise ValueError("LEVEL5 ID authorization exceeded the redirect limit")


def _level5_link_account(api_base: str, apkey: str, udkey: str, email: str, password: str) -> None:
    session = requests.Session()
    session.headers.update(IPHONE_WEB_HEADERS)
    api_netloc = urllib.parse.urlsplit(api_base).netloc
    response = session.get(
        f"{api_base}/api/v1/link_account",
        params={"apkey": apkey, "udkey": udkey},
        allow_redirects=False,
        timeout=30,
    )
    if response.status_code not in (301, 302, 303, 307, 308) or not response.headers.get("location"):
        raise ValueError("LEVEL5 ID link_account did not return an authorization redirect")
    response = session.get(
        urllib.parse.urljoin(response.url, response.headers["location"]),
        allow_redirects=False,
        timeout=30,
    )
    response = _follow_redirects(session, response)
    action, fields = _first_form(response.url, response.text)
    if "authenticity_token" not in fields:
        raise ValueError("LEVEL5 ID login form did not contain a CSRF token")
    fields["form[email]"] = email
    fields["form[password]"] = password
    response = session.post(action, data=fields, allow_redirects=False, timeout=30)
    if response.status_code == 200:
        error = _level5_login_error(response.text)
        raise ValueError(f"LEVEL5 ID login failed: {error}" if error else "LEVEL5 ID login failed")

    for _ in range(3):
        response = _follow_redirects(
            session,
            response,
            api_netloc,
            {"apkey": apkey, "udkey": udkey},
        )
        if response.status_code >= 400:
            raise ValueError(f"LEVEL5 ID authorization failed with HTTP {response.status_code}")
        parsed = urllib.parse.urlsplit(response.url)
        if parsed.netloc == api_netloc:
            if parsed.path == "/api/v1/link_account":
                try:
                    result = response.json()
                except ValueError as exc:
                    raise ValueError("LEVEL5 ID account-link callback did not return JSON") from exc
                if not result.get("result"):
                    raise ValueError(
                        f"LEVEL5 ID account-link failed: {result.get('code')} {result.get('message')}"
                    )
            return
        if response.status_code != 200:
            break
        action, fields = _first_form(response.url, response.text)
        action_parts = urllib.parse.urlsplit(action)
        if action_parts.netloc != api_netloc and not action_parts.path.endswith("/oauth/authorize"):
            break
        response = session.post(action, data=fields, allow_redirects=False, timeout=30)
    raise ValueError("LEVEL5 ID authorization did not reach the account-link callback")


def _get_gdkey_accounts(
    app_ver: str,
    os_type: int,
    mst_version: int,
    udkey: str,
    gdkeys: list[str],
) -> list[dict[str, Any]]:
    result = _post_nhn(
        "getGdkeyAccounts.nhn",
        {
            "appVer": app_ver,
            "deviceId": udkey,
            "gdkeys": [{"gdkey": gdkey} for gdkey in gdkeys],
            "level5UserId": "0",
            "mstVersionVer": mst_version,
            "osType": os_type,
            "userId": "0",
            "ywpToken": "0",
        },
    )
    if result.get("resultCode") != 0:
        raise ValueError(f"getGdkeyAccounts failed: {result.get('resultCode')} {result.get('dialogMsg')}")
    return result.get("udkeyPlayerList") or []


def create_user(
    player_name: str,
    auth_path: Path,
    session_path: Path,
    icon_id: int = 1,
    sex_type: str = "\u0001",
    app_ver: str = DEFAULT_APP_VER,
    os_type: int = DEFAULT_OS_TYPE,
    device_cd: str = "iPhone14,5_16.3",
) -> dict[str, Any]:
    seed_device = "d-" + secrets.token_hex(31)
    app_guard_device_id = str(uuid.uuid4())
    init, mst_version = _bootstrap_init(app_ver, os_type, seed_device, app_guard_device_id)
    if init.get("resultCode") != 0:
        return init
    if not init.get("apkey") or not init.get("l5idUrl"):
        return {"resultCode": -1, "dialogMsg": "init.nhn did not return LEVEL5 ID settings"}
    api_base = str(init["l5idUrl"]).rstrip("/")
    apkey = str(init["apkey"])
    active = _level5_active(api_base, apkey, app_ver, device_cd)
    udkey = active["udkey"]["value"]
    gdkey = _level5_create_gdkey(api_base, apkey, udkey)
    create = _post_nhn(
        "createUser.nhn",
        {
            "appVer": app_ver,
            "deviceId": udkey,
            "iconId": icon_id,
            "level5UserId": gdkey,
            "mstVersionVer": mst_version,
            "osType": os_type,
            "playerName": player_name,
            "sexType": sex_type,
            "userId": "0",
            "ywpToken": "0",
        },
    )
    if create.get("resultCode") != 0:
        return create
    refreshed = _level5_active(api_base, apkey, app_ver, device_cd, udkey)
    gdkey_entry = next(
        (entry for entry in refreshed.get("gdkeys") or [] if entry.get("value") == gdkey),
        None,
    )
    if not gdkey_entry:
        raise ValueError("the created GDKey was not returned by active")
    auth = {
        "appVer": app_ver,
        "osType": os_type,
        "deviceId": udkey,
        "deviceName": device_cd.split("_", 1)[0],
        "modelName": DEFAULT_MODEL_NAME,
        "osVersion": device_cd.split("_", 1)[1] if "_" in device_cd else DEFAULT_OS_VERSION,
        "batteryInfo": dict(DEFAULT_BATTERY_INFO),
        "appGuardDeviceId": app_guard_device_id,
        "udkeyValue": udkey,
        "udkeySignature": refreshed["udkey"]["signature"],
        "level5UserId": gdkey,
        "gdkeyValue": gdkey,
        "gdkeySignature": gdkey_entry["signature"],
        "signNonce": refreshed["sign_nonce"],
        "signTimestamp": int(refreshed["sign_timestamp"]),
        "mstVersionVer": mst_version,
        "activeDeckId": 1,
        "isL5IDLinked": 0,
        "userId": str(create.get("ywp_user_data", {}).get("userId") or "0"),
    }
    _save_json(auth_path, auth)
    client = YwpClient(auth_path, session_path)
    login = client.startup_login()
    if login.get("resultCode") != 0:
        return login
    return {
        "resultCode": 0,
        "userId": client.user_id,
        "playerName": player_name,
        "authPath": str(auth_path),
    }


def level5_login(
    email: str,
    password: str,
    auth_path: Path,
    session_path: Path,
    player_name: str | None = None,
    user_id: str | None = None,
    app_ver: str = DEFAULT_APP_VER,
    os_type: int = DEFAULT_OS_TYPE,
    device_cd: str = "iPhone14,5_16.3",
) -> dict[str, Any]:
    seed_device = "d-" + secrets.token_hex(31)
    app_guard_device_id = str(uuid.uuid4())
    init, mst_version = _bootstrap_init(app_ver, os_type, seed_device, app_guard_device_id)
    if init.get("resultCode") != 0:
        return init
    if not init.get("apkey") or not init.get("l5idUrl"):
        return {
            "resultCode": -1,
            "dialogMsg": "init.nhn did not return LEVEL5 ID settings",
        }
    api_base = str(init["l5idUrl"]).rstrip("/")
    apkey = str(init["apkey"])
    created = _level5_active(api_base, apkey, app_ver, device_cd)
    created_udkey = created["udkey"]["value"]
    _level5_create_gdkey(api_base, apkey, created_udkey)
    _level5_link_account(api_base, apkey, created_udkey, email, password)

    linked = {}
    active_error = None
    for _ in range(3):
        try:
            linked = _level5_active(api_base, apkey, app_ver, device_cd, created_udkey, True)
            active_error = None
        except (ValueError, requests.RequestException) as exc:
            active_error = exc
        if linked.get("is_linked"):
            break
        time.sleep(1)
    if not linked.get("is_linked"):
        detail = f": {active_error}" if active_error else ""
        raise ValueError(f"LEVEL5 ID account was not linked{detail}")

    candidates: list[tuple[str, str, dict[str, Any]]] = []
    for key in linked.get("keys") or []:
        key_udkey = (key.get("udkey") or {}).get("value")
        key_gdkeys = [gdkey.get("value") for gdkey in key.get("gdkeys") or [] if gdkey.get("value")]
        if not key_udkey or not key_gdkeys:
            continue
        players = _get_gdkey_accounts(app_ver, os_type, mst_version, key_udkey, key_gdkeys)
        for player in players:
            gdkey = str(player.get("gdkey") or "")
            if gdkey in key_gdkeys:
                candidates.append((key_udkey, gdkey, player))
    if not candidates:
        raise ValueError("no game save is linked to the LEVEL5 ID account")

    if user_id:
        candidates = [candidate for candidate in candidates if str(candidate[2].get("userId")) == str(user_id)]
    elif player_name:
        candidates = [
            candidate for candidate in candidates if candidate[2].get("playerName") == player_name
        ]
        candidates.sort(key=lambda candidate: str(candidate[2].get("lastUpdateDate") or ""), reverse=True)
    elif len(candidates) > 1:
        names = sorted({str(candidate[2].get("playerName") or "?") for candidate in candidates})
        raise ValueError("multiple saves found; pass --player-name or --user-id: " + ", ".join(names))
    if not candidates:
        raise ValueError("the requested save was not found")

    selected_udkey, selected_gdkey, player = candidates[0]
    active = _level5_active(api_base, apkey, app_ver, device_cd, selected_udkey)
    gdkey_entry = next(
        (gdkey for gdkey in active.get("gdkeys") or [] if gdkey.get("value") == selected_gdkey),
        None,
    )
    if not gdkey_entry:
        raise ValueError("the selected GDKey was not returned by active")
    auth = {
        "appVer": app_ver,
        "osType": os_type,
        "deviceId": selected_udkey,
        "deviceName": device_cd.split("_", 1)[0],
        "modelName": DEFAULT_MODEL_NAME,
        "osVersion": device_cd.split("_", 1)[1] if "_" in device_cd else DEFAULT_OS_VERSION,
        "batteryInfo": dict(DEFAULT_BATTERY_INFO),
        "appGuardDeviceId": app_guard_device_id,
        "udkeyValue": selected_udkey,
        "udkeySignature": active["udkey"]["signature"],
        "level5UserId": selected_gdkey,
        "gdkeyValue": selected_gdkey,
        "gdkeySignature": gdkey_entry["signature"],
        "signNonce": active["sign_nonce"],
        "signTimestamp": int(active["sign_timestamp"]),
        "mstVersionVer": mst_version,
        "activeDeckId": 1,
        "isL5IDLinked": 1,
        "startupUdkey": created_udkey,
        "userId": str(player.get("userId") or "0"),
    }
    verify_suffix = uuid.uuid4().hex
    verify_auth_path = auth_path.parent / f".{auth_path.name}.verify-{verify_suffix}"
    verify_session_path = session_path.parent / f".{session_path.name}.verify-{verify_suffix}"
    try:
        _save_json(verify_auth_path, auth)
        client = YwpClient(verify_auth_path, verify_session_path)
        login = client.startup_login()
        if login.get("resultCode") != 0:
            return login
        verify_auth_path.replace(auth_path)
        if verify_session_path.exists():
            verify_session_path.replace(session_path)
        else:
            session_path.unlink(missing_ok=True)
    finally:
        verify_auth_path.unlink(missing_ok=True)
        verify_session_path.unlink(missing_ok=True)
    return {
        "resultCode": 0,
        "userId": client.user_id,
        "playerName": player.get("playerName"),
        "authPath": str(auth_path),
    }


def _prompt_value(title: str, secret: bool = False) -> str:
    value = getpass.getpass(f"{title}: ") if secret else input(f"{title}: ")
    if not value:
        raise ValueError(f"{title} was not provided")
    return value


def _print_result(response: dict[str, Any], verbose: bool) -> None:
    if verbose:
        print(json.dumps(response, ensure_ascii=False, indent=2))
        return
    summary = {
        key: response.get(key)
        for key in ("resultCode", "resultType", "nextScreenType", "dialogTitle", "dialogMsg", "mstVersionMaster", "userId", "webUserId", "characterId", "webCode", "playerName", "authPath")
        if key in response
    }
    if "requestId" in response:
        summary["requestId"] = response["requestId"]
    if "firstClearItemFlg" in response:
        summary["firstClearItemFlg"] = response["firstClearItemFlg"]
    if "userGameResultData" in response:
        summary["userGameResultData"] = response["userGameResultData"]
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def _print_clear_details(client: YwpClient, response: dict[str, Any]) -> None:
    result_data = response.get("userGameResultData") or {}
    if result_data:
        stars = sum(1 for index in (1, 2, 3) if int(result_data.get(f"starGetFlg{index}") or 0))
        print(f"星\t{stars}/3")
        print(f"スコア\t{result_data.get('score') or 0}")
        print(f"コイン\t{result_data.get('money') or 0}")
        print(f"経験値\t{result_data.get('exp') or 0}")
    item_names: dict[int, str] = {}
    youkai_names: dict[int, str] = {}
    items = response.get("userItemResultList") or []
    reward_youkai_id = int(result_data.get("rewardYoukaiId") or 0)
    youkai = response.get("youkai") or {}
    if items and any(int(item.get("itemType") or 0) == 1 for item in items):
        item_names = client.item_names()
    if reward_youkai_id or youkai.get("youkaiId"):
        youkai_names = client.youkai_names()
    for item in items:
        item_id = int(item.get("itemId") or 0)
        item_type = int(item.get("itemType") or 0)
        count = int(item.get("itemCnt") or 0)
        if item_type == 1:
            name = item_names.get(item_id, f"item:{item_id}")
        elif item_type == 3:
            name = "Yマネー"
        elif item_type == 4:
            name = "人魂"
        elif item_type == 12:
            name = f"アイコン:{item_id}"
        else:
            name = f"type{item_type}:{item_id}"
        first = " (初回)" if item.get("firstRewardFlg") else ""
        print(f"アイテム\t{name} x{count}{first}")
    if reward_youkai_id or youkai.get("youkaiId"):
        youkai_id = reward_youkai_id or int(youkai.get("youkaiId") or 0)
        print(f"妖怪\t{youkai_names.get(youkai_id, f'youkai:{youkai_id}')}")
    for unlocked in response.get("lockedStageResultList") or []:
        if unlocked.get("stageId"):
            print(f"解放ステージ\t{unlocked['stageId']}")


def _non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be non-negative")
    return parsed


def main() -> int:
    parser = argparse.ArgumentParser(description="Unofficial Yokai Watch Puni Puni CLI client")
    parser.add_argument("--auth", type=Path, default=Path(os.environ.get("PUNIPUNI_AUTH", DEFAULT_AUTH_PATH)))
    parser.add_argument("--session", type=Path, default=Path(os.environ.get("PUNIPUNI_SESSION", DEFAULT_SESSION_PATH)))
    parser.add_argument("--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("get-master")
    sub.add_parser("login")
    level5 = sub.add_parser("level5-login")
    level5.add_argument("--email", default=os.environ.get("PUNIPUNI_L5_EMAIL"))
    level5.add_argument("--player-name", default=os.environ.get("PUNIPUNI_PLAYER_NAME"))
    level5.add_argument("--user-id", default=os.environ.get("PUNIPUNI_USER_ID"))
    level5.add_argument("--device-cd", default=os.environ.get("PUNIPUNI_DEVICE_CD", "iPhone14,5_16.3"))
    sub.add_parser("init")
    sub.add_parser("l5-status")
    sub.add_parser("map")
    sub.add_parser("missions")
    sub.add_parser("maps")

    tutorials = sub.add_parser("tutorials")
    tutorials.add_argument("--type", type=int)
    tutorials.add_argument("--all", action="store_true")

    tutorial_set = sub.add_parser("tutorial-set")
    tutorial_set.add_argument("tutorial_type", type=int)
    tutorial_set.add_argument("tutorial_id", type=int)
    tutorial_set.add_argument("tutorial_status", type=int)

    tutorial_auto = sub.add_parser("tutorial-auto")
    tutorial_auto.add_argument("--clear-time-sec", type=_non_negative_int, default=DEFAULT_CLEAR_TIME_SEC)
    tutorial_auto.add_argument("--dry-run", action="store_true")

    stages = sub.add_parser("stages")
    stages.add_argument("map_id", type=int)
    stages.add_argument("--query", default="")

    sub.add_parser("status")
    sub.add_parser("web-account")
    sub.add_parser("hitodama-shop")
    create_user_parser = sub.add_parser("create-user")
    create_user_parser.add_argument("player_name")
    create_user_parser.add_argument("--icon-id", type=int, default=1)
    create_user_parser.add_argument("--sex-type", default="\u0001")
    create_user_parser.add_argument("--yes", action="store_true")
    delete_user_parser = sub.add_parser("delete-user")
    delete_user_parser.add_argument("character_id")
    delete_user_parser.add_argument("--yes", action="store_true")
    buy_hitodama = sub.add_parser("buy-hitodama")
    buy_hitodama.add_argument("goods_id", type=int)
    buy_hitodama.add_argument("--yes", action="store_true")

    quest = sub.add_parser("quest")
    quest.add_argument("stage_id", type=int)
    quest.add_argument("--battle-type", type=int, default=1)
    quest.add_argument("--score", type=int, default=0)
    quest.add_argument("--clear-time-sec", type=_non_negative_int, default=DEFAULT_CLEAR_TIME_SEC)

    start = sub.add_parser("game-start")
    start.add_argument("stage_id", type=int)
    start.add_argument("--battle-type", type=int, default=1)
    start.add_argument("--save", type=Path)

    end = sub.add_parser("game-end")
    end.add_argument("stage_id", type=int)
    end.add_argument("--battle-type", type=int, default=1)
    end.add_argument("--score", type=int, default=0)
    end.add_argument("--clear-time-sec", type=_non_negative_int, default=DEFAULT_CLEAR_TIME_SEC)
    end.add_argument("--start-response", type=Path, required=True)

    retire = sub.add_parser("game-retire")
    retire.add_argument("stage_id", type=int)
    retire.add_argument("--battle-type", type=int, default=1)
    retire.add_argument("--start-response", type=Path, required=True)

    args = parser.parse_args()
    if args.command is None:
        parser.error("the following arguments are required: command")

    if args.command == "create-user":
        if not args.yes:
            parser.error("create-user creates a new game account; pass --yes to confirm")
        result = create_user(
            args.player_name,
            args.auth,
            args.session,
            args.icon_id,
            args.sex_type,
        )
        _print_result(result, args.verbose)
        return 0 if result.get("resultCode") == 0 else 1

    if args.command == "level5-login":
        email = args.email or _prompt_value("LEVEL5 ID email")
        password = os.environ.get("PUNIPUNI_L5_PASSWORD") or _prompt_value("LEVEL5 ID password", True)
        result = level5_login(
            email,
            password,
            args.auth,
            args.session,
            args.player_name,
            args.user_id,
            device_cd=args.device_cd,
        )
        _print_result(result, args.verbose)
        return 0 if result.get("resultCode") == 0 else 1

    client = YwpClient(args.auth, args.session)

    if args.command == "maps":
        for row in client.master_maps():
            print(f"{row.get('mapId')}\t{row.get('mapName')}")
        return 0
    if args.command == "stages":
        query = args.query.casefold()
        for row in client.master_stages(args.map_id):
            label = f"{row['stageId']}\t{row['mapName'] or row['mapId']}\t{row['stageName']}"
            conditions = "/".join(condition["description"].replace("\n", "") for condition in row.get("conditions") or [])
            if conditions:
                label += f"\t{conditions}"
            if not query or query in label.casefold():
                print(label)
        return 0
    if args.command == "status":
        user_data = client.map().get("ywp_user_data") or {}
        hitodama = int(user_data.get("hitodama") or 0)
        free_hitodama = int(user_data.get("freeHitodama") or 0)
        print(f"ユーザーID\t{user_data.get('userId') or 0}")
        print(f"キャラクターID\t{user_data.get('characterId') or ''}")
        print(f"Yマネー\t{user_data.get('ymoney') or 0}")
        print(f"人魂\t{hitodama}")
        print(f"無料人魂\t{free_hitodama}")
        print(f"人魂合計\t{hitodama + free_hitodama}")
        return 0
    if args.command == "web-account":
        result = client.web_account()
        _print_result(result, args.verbose)
        return 0 if result.get("resultCode") == 0 else 1
    if args.command == "tutorials":
        rows, result_code = client.tutorial_state()
        if result_code != 0:
            print(f"resultCode\t{result_code}")
            return 1
        if args.type is not None:
            rows = [row for row in rows if row["tutorialType"] == args.type]
        pending = [row for row in rows if client._tutorial_pending(row)]
        print(f"チュートリアル\t{len(rows)}")
        print(f"未完了\t{len(pending)}")
        shown = rows if args.all else pending[:50]
        for row in shown:
            print(f"{row['tutorialType']}\t{row['tutorialId']}\t{row['tutorialStatus']}")
        if not args.all and len(pending) > len(shown):
            print(f"省略\t{len(pending) - len(shown)}件")
        return 0
    if args.command == "tutorial-auto":
        result = client.auto_tutorial(args.clear_time_sec, args.dry_run)
        for action in result.get("actions") or []:
            action_type = action.get("type")
            if action_type == "quest":
                state = "skip" if action.get("skipped") else "dry-run" if action.get("dryRun") else action.get("resultCode")
                print(f"ステージ{action.get('stageId')}\t{state}")
            elif action_type == "deckEdit":
                state = "dry-run" if action.get("dryRun") else action.get("error") or action.get("resultCode")
                print(f"デッキ編集\t{state}")
            else:
                print(f"{action_type}\t{action.get('resultCode')}")
        print(f"チュートリアル状態\t{result.get('tutorialStatus')}")
        return 0 if result.get("resultCode") == 0 else 1
    if args.command == "hitodama-shop":
        for row in client.hitodama_shop_products():
            bonus = int(row.get("bonusCnt") or 0)
            total = int(row.get("sellCnt") or 0) + bonus
            description = f"\t{row.get('description')}" if row.get("description") else ""
            print(f"{row.get('goodsId')}\t{total}個\t{row.get('price')}Yマネー{description}")
        return 0

    if args.command == "get-master":
        result = client.get_master()
    elif args.command == "login":
        result = client.startup_login()
    elif args.command == "init":
        result = client.init()
    elif args.command == "l5-status":
        result = client.get_l5_id_status()
    elif args.command == "map":
        result = client.map()
    elif args.command == "missions":
        result = client.get_mission()
    elif args.command == "game-start":
        result = client.game_start(args.stage_id, args.battle_type)
        if args.save:
            _save_start_response(args.save, result)
    elif args.command == "quest":
        result = client.clear_stage(args.stage_id, args.battle_type, args.score, args.clear_time_sec)
    elif args.command == "game-end":
        result = client.game_end(
            _load_start_response(args.start_response),
            args.stage_id,
            args.battle_type,
            args.score,
            args.clear_time_sec,
            client.stage_conditions(args.stage_id),
        )
    elif args.command == "delete-user":
        if not args.yes:
            parser.error("delete-user permanently deletes the save; pass --yes to confirm")
        result = client.delete_user(args.character_id, True)
        if result.get("resultCode") == 0 and result.get("responseCode") != 0:
            result["resultCode"] = result.get("responseCode")
    elif args.command == "buy-hitodama":
        if not args.yes:
            parser.error("buy-hitodama consumes Y money; pass --yes to confirm")
        result = client.buy_hitodama(args.goods_id)
    elif args.command == "tutorial-set":
        result = client.update_tutorial_flag(args.tutorial_type, args.tutorial_id, args.tutorial_status)
    elif args.command == "game-retire":
        result = client.game_retire(_load_start_response(args.start_response), args.stage_id, args.battle_type)
    else:
        raise AssertionError(args.command)
    _print_result(result, args.verbose)
    if not args.verbose and args.command in ("quest", "game-end") and result.get("resultCode") == 0:
        _print_clear_details(client, result)
    return 0 if result.get("resultCode") == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
