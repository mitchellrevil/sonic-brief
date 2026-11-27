from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from azure.core import MatchConditions
from azure.cosmos.exceptions import CosmosHttpResponseError, CosmosResourceNotFoundError

from ..core.cosmos import CosmosService


class ChatApprovalRepository:
    """Single-use approval authority shared by workers, stored in the jobs container."""

    def __init__(self, cosmos_service: CosmosService):
        self.cosmos = cosmos_service

    @property
    def container(self):
        return self.cosmos.get_container("jobs")

    @staticmethod
    def record_id(scope: str, approval_id: str) -> str:
        identity = json.dumps([scope, approval_id], separators=(",", ":"))
        return "chat-approval:" + hashlib.sha256(identity.encode()).hexdigest()

    async def create(self, scope: str, approval: dict[str, Any]) -> None:
        now = int(time.time())
        document = {
            **approval,
            "id": self.record_id(scope, approval["approval_id"]),
            "type": "chat_approval",
            "scope": scope,
            "status": "pending",
            "created_at": now,
            "expires_at": now + 86_400,
            "ttl": 604_800,
        }
        try:
            await self.container.create_item(body=document)
        except CosmosHttpResponseError as exc:
            if exc.status_code == 409:
                raise ValueError(
                    "Approval already exists; refresh the conversation"
                ) from exc
            raise

    async def get(self, scope: str, approval_id: str) -> dict[str, Any] | None:
        record_id = self.record_id(scope, approval_id)
        try:
            document = await self.container.read_item(
                item=record_id, partition_key=record_id
            )
        except CosmosResourceNotFoundError:
            return None
        if document.get("type") != "chat_approval" or document.get("scope") != scope:
            return None
        return document

    async def claim(self, scope: str, approval_id: str) -> dict[str, Any]:
        document = await self.get(scope, approval_id)
        if document is None:
            raise ValueError(
                "Approval is unavailable; refresh the analysis and request a new patch"
            )
        if document.get("expires_at", 0) <= time.time():
            raise ValueError("Approval has expired; request a new patch")
        if document.get("status") != "pending":
            raise ValueError(
                "Approval has already been used or its outcome is uncertain; refresh the analysis"
            )
        # Fail closed: an unversioned read cannot authorise execution.
        etag = document.get("_etag")
        if not etag:
            raise RuntimeError("Approval version is unavailable")
        document["status"] = "claimed"
        document["claimed_at"] = int(time.time())
        try:
            return await self.container.replace_item(
                item=document["id"],
                body=document,
                etag=etag,
                match_condition=MatchConditions.IfNotModified,
            )
        except CosmosHttpResponseError as exc:
            if exc.status_code == 412:
                raise ValueError(
                    "Approval is already being handled; refresh the analysis"
                ) from exc
            raise

    async def finish(self, document: dict[str, Any], status: str) -> None:
        if status not in {"completed", "rejected", "indeterminate"}:
            raise ValueError("Invalid approval outcome")
        etag = document.get("_etag")
        if not etag or document.get("status") != "claimed":
            raise RuntimeError("Approval claim version is unavailable")
        await self.container.replace_item(
            item=document["id"],
            body={**document, "status": status, "finished_at": int(time.time())},
            etag=etag,
            match_condition=MatchConditions.IfNotModified,
        )
