from types import SimpleNamespace

import pytest

from ved_backend.config import Settings
from ved_backend.permissions import (
    CONFIRMATION_WORDS,
    PermissionPolicy,
    names_from,
    words_in,
)
from ved_backend.tools.servers import permission_policy_for

POLICY = PermissionPolicy()


def annotated(*, destructive=None, read_only=None):
    return SimpleNamespace(destructive_hint=destructive, read_only_hint=read_only)


@pytest.mark.parametrize(
    "tool_name",
    [
        "plan.delete_reminder",
        "crm.delete_all",
        "notes.forget",
        "family.forget",
        "people.forget",
        "reminders.delete",
        "mail.send_email",
        "bank.transfer_funds",
        "bank.pay_bill",
        "shop.purchase_item",
        "home.shutdown",
        "home.shut_down_server",
        "trash.clear_all",
        "jobs.cancel_job",
        "settings.reset_defaults",
        "plan.removeItem",
        "files.remove_file",
        "door.unlock",
        "delete_everything",
    ],
)
def test_destructive_names_need_confirmation(tool_name):
    assert POLICY.needs_confirmation(tool_name) is True


@pytest.mark.parametrize(
    "tool_name",
    [
        "memory.search",
        "documents.search",
        "web.fetch",
        "reminders.create",
        "reminders.list",
        "reminders.reschedule",
        "reminders.complete",
        "notes.remember",
        "notes.recall",
        "family.notes",
        "people.remember",
        "plan.list_my_tasks",
        "plan.create_task",
        "plan.list_purchases",
        "tv.power_off",
        "tv.volume_up",
        "photos.search_photos",
        "payments.list_invoices",
        "sender.list_contacts",
        "crm.contacts.lookup_01",
        "plan.payload_size",
    ],
)
def test_read_and_ordinary_write_tools_are_safe(tool_name):
    assert POLICY.needs_confirmation(tool_name) is False


def test_the_connection_name_never_triggers_a_match():
    assert POLICY.needs_confirmation("delete.list_things") is False
    assert POLICY.needs_confirmation("send.list_things") is False


def test_a_destructive_annotation_needs_confirmation():
    assert POLICY.needs_confirmation("tv.press", annotated(destructive=True)) is True


@pytest.mark.parametrize(
    "annotations",
    [None, annotated(), annotated(read_only=True), annotated(destructive=False)],
)
def test_other_annotations_leave_a_tool_safe(annotations):
    assert POLICY.needs_confirmation("tv.press", annotations) is False


def test_a_name_match_wins_over_a_read_only_annotation():
    assert (
        POLICY.needs_confirmation("mail.send_email", annotated(read_only=True))
        is True
    )


def test_the_configured_confirm_list_adds_tools():
    policy = PermissionPolicy(always_confirm=frozenset({"tv.power_off"}))

    assert policy.needs_confirmation("tv.power_off") is True
    assert policy.needs_confirmation("tv.volume_up") is False


def test_the_configured_safe_list_overrides_names_and_annotations():
    policy = PermissionPolicy(
        always_safe=frozenset({"tv.shutdown", "plan.add_purchase"})
    )

    assert policy.needs_confirmation("tv.shutdown") is False
    assert policy.needs_confirmation("plan.add_purchase") is False
    assert (
        policy.needs_confirmation("tv.shutdown", annotated(destructive=True)) is False
    )
    assert policy.needs_confirmation("tv.power_off", annotated(destructive=True))


def test_the_confirm_list_wins_over_the_safe_list():
    policy = PermissionPolicy(
        always_confirm=frozenset({"x.run"}), always_safe=frozenset({"x.run"})
    )

    assert policy.needs_confirmation("x.run") is True


def test_the_word_list_is_replaceable():
    policy = PermissionPolicy(confirmation_words=frozenset({"launch"}))

    assert policy.needs_confirmation("rocket.launch_missile") is True
    assert policy.needs_confirmation("plan.delete_reminder") is False


def test_the_default_words_cover_the_required_verbs():
    required = {
        "delete",
        "remove",
        "clear",
        "cancel",
        "reset",
        "send",
        "pay",
        "transfer",
        "shutdown",
        "purchase",
    }

    assert required <= CONFIRMATION_WORDS


def test_words_in_splits_camel_case_and_drops_the_connection():
    assert words_in("plan.removeItem") == "remove_item"
    assert words_in("crm.contacts.lookup-01") == "contacts_lookup_01"
    assert words_in("delete_all") == "delete_all"


def test_names_from_trims_and_drops_blanks():
    assert names_from([" a.b ", "", "  "]) == frozenset({"a.b"})


def test_settings_build_the_policy_from_the_two_lists():
    settings = Settings(
        _env_file=None,
        confirmation_tools="tv.power_off, lights.all_off",
        safe_tools="plan.add_purchase",
    )

    policy = permission_policy_for(settings)

    assert policy.always_confirm == frozenset({"tv.power_off", "lights.all_off"})
    assert policy.always_safe == frozenset({"plan.add_purchase"})


def test_plan_purchase_bookkeeping_is_safe_by_default():
    policy = permission_policy_for(Settings(_env_file=None))

    assert policy.needs_confirmation("plan.add_purchase") is False
    assert policy.needs_confirmation("plan.delete_reminder") is True
