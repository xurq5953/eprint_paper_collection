from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

import requests

from .config import load_settings
from .jsonio import read_json
from .paths import SELECTED


API_ROOT = "https://api.zotero.org"


class ZoteroClient:
    def __init__(self) -> None:
        settings = load_settings()
        library_type = settings.zotero_library_type.strip().lower()
        library_id = settings.zotero_library_id.strip()
        api_key = settings.zotero_api_key.strip()
        if library_type not in {"user", "group"}:
            raise ValueError("ZOTERO_LIBRARY_TYPE must be user or group")
        if not library_id or not api_key:
            raise ValueError("ZOTERO_LIBRARY_ID and ZOTERO_API_KEY are required for Zotero import")
        plural = "users" if library_type == "user" else "groups"
        self.base = f"{API_ROOT}/{plural}/{library_id}"
        self.session = requests.Session()
        self.session.headers.update({"Zotero-API-Key": api_key, "Content-Type": "application/json"})

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        response = self.session.request(method, self.base + path, timeout=45, **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(f"Zotero API {method} {path} failed: {response.status_code} {response.text}")
        return response

    def get_template(self) -> dict[str, Any]:
        for item_type in ["preprint", "report", "journalArticle"]:
            response = self.session.get(
                self.base + "/items/new",
                params={"itemType": item_type},
                timeout=45,
            )
            if response.ok:
                return response.json()
        raise RuntimeError("Could not fetch a usable Zotero item template")

    def find_item(self, paper: dict[str, Any]) -> dict[str, Any] | None:
        query = paper.get("eprint_id") or paper.get("paper_url") or paper.get("title", "")
        response = self._request(
            "GET",
            "/items",
            params={"q": query, "qmode": "everything", "format": "json", "limit": 25},
        )
        eprint_id = paper.get("eprint_id", "")
        url = paper.get("paper_url", "")
        for item in response.json():
            data = item.get("data", {})
            text = " ".join(
                [
                    data.get("url", ""),
                    data.get("extra", ""),
                    data.get("title", ""),
                ]
            )
            if eprint_id and eprint_id in text:
                return item
            if url and url in text:
                return item
        return None

    def _collections(self, parent: str | bool = False) -> list[dict[str, Any]]:
        params = {"format": "json", "limit": 100}
        if parent:
            params["collection"] = str(parent)
        response = self._request("GET", "/collections", params=params)
        return response.json()

    def find_or_create_collection(self, name: str, parent: str | bool = False) -> str:
        for collection in self._collections(parent):
            data = collection.get("data", {})
            if data.get("name") == name and data.get("parentCollection", False) == parent:
                return data["key"]
        payload = [{"name": name, "parentCollection": parent}]
        response = self._request("POST", "/collections", json=payload)
        successful = _successful(response.json())
        if not successful:
            raise RuntimeError(f"Zotero collection creation failed: {response.text}")
        return _result_key(next(iter(successful.values())))

    def ensure_inbox_collection(self) -> str:
        root = self.find_or_create_collection("ePrint Inbox", False)
        month = date.today().strftime("%Y-%m")
        return self.find_or_create_collection(month, root)

    def create_or_update_item(self, paper: dict[str, Any], collection_key: str) -> str:
        existing = self.find_item(paper)
        if existing:
            data = existing["data"]
            data.setdefault("collections", [])
            if collection_key not in data["collections"]:
                data["collections"].append(collection_key)
            data["tags"] = _merged_tags(data.get("tags", []), paper.get("tags", []))
            extra = data.get("extra", "")
            obsidian = paper.get("obsidian_note", "")
            if obsidian and obsidian not in extra:
                data["extra"] = extra.rstrip() + f"\nObsidian Note: {obsidian}"
            headers = {"If-Unmodified-Since-Version": str(existing.get("version", 0))}
            self._request("PATCH", f"/items/{data['key']}", json=data, headers=headers)
            return data["key"]

        item = self.get_template()
        paper_data = _paper_to_zotero_data(paper, collection_key)
        item.update(
            {
                key: value
                for key, value in paper_data.items()
                if key in item or key in {"creators", "tags", "collections"}
            }
        )
        response = self._request("POST", "/items", json=[item])
        successful = _successful(response.json())
        if not successful:
            raise RuntimeError(f"Zotero item creation failed: {response.text}")
        return _result_key(next(iter(successful.values())))


def _successful(payload: dict[str, Any]) -> dict[str, Any]:
    return payload.get("successful") or payload.get("success") or {}


def _result_key(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        if "key" in result:
            return str(result["key"])
        data = result.get("data")
        if isinstance(data, dict) and "key" in data:
            return str(data["key"])
    raise RuntimeError(f"Could not read Zotero object key from response: {result}")


def _merged_tags(existing: list[dict[str, Any]], new_tags: list[str]) -> list[dict[str, str]]:
    names = []
    for tag in existing:
        name = tag.get("tag") if isinstance(tag, dict) else str(tag)
        if name and name not in names:
            names.append(name)
    for tag in new_tags:
        if tag and tag not in names:
            names.append(tag)
    return [{"tag": name} for name in names]


def _creator(name: str) -> dict[str, str]:
    name = re.sub(r"\s+", " ", name).strip()
    parts = name.split(" ")
    if len(parts) >= 2:
        return {"creatorType": "author", "firstName": " ".join(parts[:-1]), "lastName": parts[-1]}
    return {"creatorType": "author", "lastName": name}


def _paper_to_zotero_data(paper: dict[str, Any], collection_key: str) -> dict[str, Any]:
    extra_lines = [
        f"Cryptology ePrint Archive: {paper.get('eprint_id', '')}",
        f"Match Level: {paper.get('match_level', '')}",
        f"Relevance Score: {paper.get('relevance_score', '')}",
        f"AI Summary: {paper.get('chinese_summary', '')}",
    ]
    if paper.get("obsidian_note"):
        extra_lines.append(f"Obsidian Note: {paper['obsidian_note']}")

    data = {
        "title": paper.get("title", ""),
        "creators": [_creator(author) for author in paper.get("authors", [])],
        "abstractNote": paper.get("abstract", ""),
        "url": paper.get("paper_url", ""),
        "date": paper.get("updated", ""),
        "archive": "Cryptology ePrint Archive",
        "archiveLocation": paper.get("eprint_id", ""),
        "reportNumber": paper.get("eprint_id", ""),
        "language": "en",
        "extra": "\n".join(extra_lines),
        "tags": [{"tag": tag} for tag in paper.get("tags", [])],
        "collections": [collection_key],
    }
    return {key: value for key, value in data.items() if value not in ("", [], None)}


def import_to_zotero(selected_path=SELECTED, dry_run: bool = True) -> tuple[list[dict[str, Any]], dict[str, str]]:
    if not Path(selected_path).exists():
        return [], {}
    payload = read_json(selected_path)
    papers = payload["papers"] if isinstance(payload, dict) and "papers" in payload else payload
    if dry_run:
        return papers, {}

    client = ZoteroClient()
    collection_key = client.ensure_inbox_collection()
    keys: dict[str, str] = {}
    for paper in papers:
        keys[paper["eprint_id"]] = client.create_or_update_item(paper, collection_key)
    return papers, keys
