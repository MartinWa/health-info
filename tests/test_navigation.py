"""The header carries the navigation and the account menu carries the account.

Every destination the old account panel held has to be reachable from somewhere: the primary
nav, the header's More panel, the account menu, or the section page that owns it.
"""

from django.urls import reverse

PRIMARY = ["records:dashboard", "records:regimen", "records:measurements_list"]
LISTED = [
    "records:labs_list",
    "records:timeline",
    "records:quick",
    "records:quick_dose",
    "records:symptoms_list",
    "records:checkins_list",
    "records:notes_list",
    "records:events_list",
    "records:conditions_list",
    "records:injuries_list",
    "records:allergies_list",
    "records:vaccinations_list",
    "records:appointments_list",
    "records:practitioners_list",
    "records:goals_list",
    "records:medications_list",
    "records:programs_list",
    "records:person",
    "records:environment",
    "records:search",
    "records:memory_list",
    "records:audit",
]
# Settings is an account concern, not navigation: it sits with the tokens and the API reference.
ACCOUNT = ["records:tokens", "records:settings"]


def header_of(response):
    body = response.content.decode()
    return body[: body.find("<main")]


def test_every_navigation_destination_is_in_the_header(logged_in):
    header = header_of(logged_in.get(reverse("records:dashboard")))

    missing = [name for name in PRIMARY + LISTED + ACCOUNT if reverse(name) not in header]
    assert missing == []


def test_the_more_panel_is_a_labelled_disclosure(logged_in):
    header = header_of(logged_in.get(reverse("records:dashboard")))

    assert 'id="nav-more"' in header
    assert 'popover="auto"' in header
    assert 'aria-controls="nav-more"' in header
    assert 'aria-expanded="false"' in header


def test_the_account_menu_holds_account_actions_only(logged_in):
    header = header_of(logged_in.get(reverse("records:dashboard")))
    account = header[header.find('id="account-menu"') :]

    for name in LISTED:
        assert reverse(name) not in account, name
    assert reverse("records:tokens") in account
    assert reverse("set_language") in account
    assert reverse("logout") in account


def test_the_current_page_is_marked_in_the_panel_too(logged_in):
    body = logged_in.get(reverse("records:conditions_list")).content.decode()
    header = body[: body.find("<main>")]

    panel = header[header.find('id="nav-more"') :]
    assert f'href="{reverse("records:conditions_list")}" aria-current="page"' in panel


def test_a_destination_dropped_from_the_header_is_reachable_from_its_section(logged_in):
    settings = logged_in.get(reverse("records:settings")).content.decode()

    assert reverse("records:memory_review") in settings
    assert reverse("password") in settings


def test_the_anonymous_header_carries_no_navigation(client):
    header = header_of(client.get(reverse("login")))

    assert 'id="nav-more"' not in header
    assert 'id="account-menu"' not in header
