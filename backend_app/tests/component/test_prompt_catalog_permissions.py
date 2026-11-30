import pytest

from app.repositories.prompts import PromptRepository
from app.services.auth.permission_service import PermissionService
from app.services.prompts.prompt_store import PromptStore
from app.utils.permission_cache import InMemoryPermissionCache
from app.services.prompts.prompt_catalog import PromptCatalog
from unittest.mock import AsyncMock, MagicMock
from tests.common.factories import user_factory


pytestmark = pytest.mark.component


@pytest.mark.asyncio
async def test_legacy_cp_midway_catalog_and_authorisation_agree_on_inherited_ownership(cosmos_fake):
    PromptStore._invalidate_folders()
    PromptStore._invalidate_templates()
    container = cosmos_fake.get_container("prompts")
    for document in [
        {"id": "children-services", "type": "prompt_category", "name": "Childrens Services"},
        {"id": "cpc", "type": "prompt_category", "name": "CPC",
         "parent_category_id": "children-services"},
        {"id": "cp-midway", "type": "prompt_subcategory", "name": "CP Midway Review",
         "category_id": "cpc", "prompt_visibility": "only_editors"},
    ]:
        await container.create_item(document)
    store = PromptStore(PromptRepository(cosmos_fake))
    permissions = PermissionService(InMemoryPermissionCache())
    catalog = PromptCatalog(
        store=store, permission_service=permissions, talking_points_service=MagicMock(),
        version_repository=AsyncMock(), inference_catalog_service=AsyncMock(),
    )
    alice = user_factory(permission="Editor", business_unit_ids=["children-services"])
    other_editor = user_factory(permission="Editor", business_unit_ids=["other-service"])
    basic_user = user_factory(permission="User", business_unit_ids=["children-services"])
    try:
        listed = await catalog.list_templates(
            folder_id=None, view="management", limit=100, offset=0, current_user=alice,
        )
        detail = await catalog.get_template("cp-midway", view="management", current_user=alice)

        listed_prompt = next(item for item in listed["items"] if item["id"] == "cp-midway")
        assert listed_prompt["business_unit_id"] == "children-services"
        assert detail["business_unit_id"] == alice["business_unit_ids"][0]
        assert await permissions.can_edit_prompt_template(alice, detail) is True
        assert await permissions.can_edit_prompt_template(other_editor, detail) is False
        assert await permissions.can_edit_prompt_template(basic_user, detail) is False
        persisted = await container.read_item(item="cp-midway", partition_key="cp-midway")
        assert "business_unit_id" not in persisted
    finally:
        PromptStore._invalidate_folders()
        PromptStore._invalidate_templates()


@pytest.mark.asyncio
async def test_editor_folder_access_is_scoped_to_assigned_business_unit(cosmos_fake):
    store = PromptStore(PromptRepository(cosmos_fake))
    folder = await store.create_folder("Test business unit")
    permissions = PermissionService(InMemoryPermissionCache()).set_prompt_store(store)

    denied = user_factory(id="editor-no-bu", permission="editor", business_unit_ids=[])
    allowed = user_factory(
        id="editor-with-bu",
        permission="editor",
        business_unit_ids=[folder["id"]],
    )

    assert await permissions.can_edit_folder(denied, folder) is False
    assert await permissions.can_edit_folder(allowed, folder) is True

