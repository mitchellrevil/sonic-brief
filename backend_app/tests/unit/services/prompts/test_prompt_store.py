from unittest.mock import AsyncMock
import asyncio

import pytest

from app.services.prompts.prompt_store import PromptStore


@pytest.mark.asyncio
async def test_vocabulary_round_trips_through_template_documents_and_can_be_cleared():
    from app.repositories.prompts import meeting_type_from_document, meeting_type_to_document

    repository = AsyncMock()
    repository.create_meeting_type.side_effect = lambda item: meeting_type_from_document(meeting_type_to_document(item))
    repository.save_meeting_type.side_effect = lambda item: meeting_type_from_document(meeting_type_to_document(item))
    store = PromptStore(repository)
    store.get_business_unit_id_from_folder = AsyncMock(return_value="bu-1")
    created = await store.create_template("folder-1", "Meeting", {"main": "Summarise"}, [], [],
                                          transcription_phrases=["EHCP", "Athersley"])
    assert created["transcription_phrases"] == ["EHCP", "Athersley"]
    repository.get_meeting_type.return_value = created
    updated = await store.update_template(created["id"], transcription_phrases=[])
    assert updated["transcription_phrases"] == []


@pytest.mark.asyncio
async def test_legacy_template_list_and_detail_inherit_business_unit_without_writing():
    repository = AsyncMock()
    repository.list_folders.return_value = [
        {"id": "children-services", "parent_id": None},
        {"id": "cpc", "parent_id": "children-services"},
    ]
    template = {
        "id": "cp-midway", "name": "CP Midway Review", "folder_id": "cpc",
        "prompts": {"default": "Original content"}, "visibility": "only_editors",
    }
    repository.list_meeting_types.return_value = [template]
    repository.get_meeting_type.return_value = template
    store = PromptStore(repository)

    listed = (await store.list_templates())["items"][0]
    detail = await store.get_template("cp-midway")

    assert listed == detail
    assert detail["business_unit_id"] == "children-services"
    assert detail["visibility"] == "only_editors"
    assert detail["prompts"] == template["prompts"]
    assert "business_unit_id" not in template
    repository.save_meeting_type.assert_not_awaited()
    repository.list_folders.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("folders", [
    [],
    [{"id": "cpc", "parent_id": "missing"}],
    [{"id": "cpc", "parent_id": "other"}, {"id": "other", "parent_id": "cpc"}],
])
async def test_legacy_template_with_broken_hierarchy_does_not_gain_business_unit(folders):
    repository = AsyncMock()
    repository.list_folders.return_value = folders
    repository.get_meeting_type.return_value = {"id": "cp-midway", "folder_id": "cpc"}

    detail = await PromptStore(repository).get_template("cp-midway")

    assert not detail.get("business_unit_id")


@pytest.mark.asyncio
async def test_explicit_template_business_unit_is_preserved_without_folder_lookup():
    repository = AsyncMock()
    repository.get_meeting_type.return_value = {
        "id": "cp-midway", "folder_id": "cpc", "business_unit_id": "existing-bu",
    }

    detail = await PromptStore(repository).get_template("cp-midway")

    assert detail["business_unit_id"] == "existing-bu"
    repository.list_folders.assert_not_awaited()


@pytest.mark.asyncio
async def test_saving_legacy_template_persists_inherited_business_unit():
    repository = AsyncMock()
    repository.list_folders.return_value = [{"id": "cpc", "parent_id": "children-services"},
                                           {"id": "children-services", "parent_id": None}]
    repository.get_meeting_type.return_value = {"id": "cp-midway", "folder_id": "cpc"}
    repository.save_meeting_type.side_effect = lambda template: template

    saved = await PromptStore(repository).update_template("cp-midway", name="CP Midway Review")

    assert saved["business_unit_id"] == "children-services"
    assert repository.save_meeting_type.await_args.args[0]["business_unit_id"] == "children-services"


@pytest.mark.asyncio
async def test_folder_reference_reads_overlap_with_a_bounded_concurrency_limit():
    repository = AsyncMock()
    active = peak = 0
    async def read_folder(folder_id):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        return {"id": folder_id, "name": "Archived folder"}
    repository.get_folder_reference.side_effect = read_folder
    ids = [f"folder-{i}" for i in range(23)]
    result = await PromptStore(repository).get_folder_references_by_ids(ids + ids)
    assert set(result) == set(ids)
    assert repository.get_folder_reference.await_count == 23
    assert 1 < peak <= 10


@pytest.fixture(autouse=True)
def clear_prompt_snapshots():
    PromptStore._invalidate_folders()
    PromptStore._invalidate_templates()
    yield
    PromptStore._invalidate_folders()
    PromptStore._invalidate_templates()


@pytest.mark.asyncio
async def test_folder_snapshot_is_complete_stably_sorted_and_shared():
    repository = AsyncMock()
    repository.list_folders.return_value = [
        {"id": "folder-z", "name": "Beta"},
        {"id": "folder-b", "name": "alpha"},
        {"id": "folder-a", "name": "Alpha"},
    ]
    first_store = PromptStore(repository)
    second_store = PromptStore(repository)

    first = await first_store.list_folders(limit=2, offset=0)
    second = await second_store.list_folders(limit=2, offset=2)

    assert [item["id"] for item in first["items"]] == ["folder-a", "folder-b"]
    assert [item["id"] for item in second["items"]] == ["folder-z"]
    repository.list_folders.assert_awaited_once()


@pytest.mark.asyncio
async def test_folder_mutation_invalidates_only_the_folder_snapshot():
    repository = AsyncMock()
    repository.list_folders.side_effect = [
        [{"id": "folder-1", "name": "Original", "parent_id": None}],
        [{"id": "folder-1", "name": "Renamed", "parent_id": None}],
    ]
    repository.list_meeting_types.return_value = [
        {"id": "template-1", "name": "Template", "folder_id": "folder-1"}
    ]
    repository.save_folder.side_effect = lambda folder: folder
    repository.get_folder.return_value = {"id": "folder-1", "name": "Original", "parent_id": None}
    store = PromptStore(repository)

    await store.list_folders()
    await store.list_templates()
    await store.update_folder("folder-1", name="Renamed")
    result = await store.list_folders()
    await store.list_templates()

    assert result["items"][0]["name"] == "Renamed"
    assert repository.list_folders.await_count == 2
    assert repository.list_meeting_types.await_count == 1


@pytest.mark.asyncio
async def test_folder_save_repairs_missing_business_unit_from_existing_parent():
    repository = AsyncMock()
    repository.list_folders.return_value = [
        {"id": "children-services", "name": "Children's Services", "parent_id": None},
        {"id": "cpc", "name": "CPC", "parent_id": "children-services"},
    ]
    repository.save_folder.side_effect = lambda folder: folder
    repository.get_folder.side_effect = lambda identifier: next(dict(f) for f in repository.list_folders.return_value if f['id'] == identifier)
    store = PromptStore(repository)

    updated = await store.update_folder("cpc", name="CPC meetings")

    assert updated["business_unit_id"] == "children-services"
    assert updated["is_business_unit"] is False


@pytest.mark.asyncio
async def test_template_mutation_invalidates_the_template_snapshot():
    repository = AsyncMock()
    repository.list_folders.return_value = []
    repository.list_meeting_types.side_effect = [
        [{"id": "template-1", "name": "Original", "folder_id": "folder-1"}],
        [{"id": "template-1", "name": "Renamed", "folder_id": "folder-1"}],
    ]
    repository.save_meeting_type.side_effect = lambda meeting_type: meeting_type
    repository.get_meeting_type.return_value = {"id": "template-1", "name": "Original", "folder_id": "folder-1"}
    store = PromptStore(repository)

    await store.list_templates()
    await store.update_template("template-1", name="Renamed")
    result = await store.list_templates()

    assert result["items"][0]["name"] == "Renamed"
    assert repository.list_meeting_types.await_count == 2


@pytest.mark.asyncio
async def test_folder_delete_archives_tree_and_invalidates_both_snapshots():
    repository = AsyncMock()
    repository.list_folders.return_value = []
    repository.list_meeting_types.return_value = []
    store = PromptStore(repository)
    store._now_ms = lambda: 1234

    await store.list_folders()
    await store.list_templates()
    await store.delete_folder_and_templates(
        "folder-1", deleted_by_user_id="editor-1"
    )

    repository.archive_folder_tree.assert_awaited_once_with(
        "folder-1", deleted_at=1234, deleted_by_user_id="editor-1"
    )
    assert PromptStore._folders is None
    assert PromptStore._templates is None


@pytest.mark.asyncio
async def test_historical_reference_reads_include_archived_documents():
    repository = AsyncMock()
    repository.get_folder_reference.side_effect = [
        {"id": "folder-1", "name": "Historic folder"},
        None,
    ]
    repository.get_meeting_type_reference.return_value = {
        "id": "template-1",
        "folder_id": "folder-1",
        "name": "Historic template",
        "visibility": "all",
    }
    store = PromptStore(repository)

    folders = await store.get_folder_references_by_ids(
        ["folder-1", "folder-1", "missing"]
    )
    template = await store.get_template_reference("template-1")

    assert folders == {"folder-1": {"id": "folder-1", "name": "Historic folder"}}
    assert template and template["name"] == "Historic template"
    assert repository.get_folder_reference.await_count == 2


@pytest.mark.asyncio
async def test_id_reads_observe_another_process_mutations_despite_warm_list_snapshots():
    repository = AsyncMock()
    repository.list_folders.return_value = [{"id": "folder-1", "name": "Cached folder"}]
    repository.list_meeting_types.return_value = [{"id": "template-1", "name": "Cached template"}]
    store = PromptStore(repository)
    await store.list_folders()
    await store.list_templates()

    # Another process created/edited persisted records without invalidating this cache.
    repository.get_folder.return_value = {"id": "new-folder", "name": "Persisted folder"}
    repository.get_meeting_type.return_value = {"id": "template-1", "name": "Edited", "visibility": "only_editors", "visible_to_user_ids": ["u1"]}
    assert (await store.get_folder("new-folder"))["name"] == "Persisted folder"
    template = await store.get_template("template-1")
    assert template["name"] == "Edited"
    assert template["visible_to_user_ids"] == ["u1"]

    # Deleted items must never reappear through the stale cached list.
    repository.get_folder.return_value = None
    repository.get_meeting_type.return_value = None
    assert await store.get_folder("folder-1") is None
    assert await store.get_template("template-1") is None
