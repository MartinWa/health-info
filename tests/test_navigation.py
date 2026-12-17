"""The header carries the navigation and the account menu carries the account.

Every destination the old account panel held has to be reachable from somewhere: the
header's Today link, one of its group panels, the account menu, or the section page that
owns it.
"""

from django.urls import reverse

from records import registries as R

# Settings is an account concern, not navigation: it sits with the tokens and the API reference.
ACCOUNT = ["records:tokens", "records:settings"]
SETTINGS_LINKS = ["records:person", "records:environment"]


def header_of(response):
    body = response.content.decode()
    return body[: body.find("<main")]


def test_every_navigation_destination_is_in_the_header(logged_in):
    header = header_of(logged_in.get(reverse("records:dashboard")))

    names = ["records:dashboard"] + [name for _, rows in R.NAV_GROUPS for _, name, _ in rows]
    missing = [name for name in names + ACCOUNT if reverse(name) not in header]
    assert missing == []


def test_each_group_is_its_own_labelled_popover(logged_in):
    header = header_of(logged_in.get(reverse("records:dashboard")))

    for index, (label, _) in enumerate(R.NAV_GROUPS, start=1):
        assert f'aria-controls="nav-group-{index}"' in header, label
        assert f'id="nav-group-{index}"' in header, label
        assert f'aria-label="{label}"' in header, label
    assert 'aria-expanded="false"' in header
    assert 'popover="auto"' in header


def test_the_account_menu_holds_account_actions_only(logged_in):
    header = header_of(logged_in.get(reverse("records:dashboard")))
    account = header[header.find('id="account-menu"') :]

    for _, rows in R.NAV_GROUPS:
        for _, name, _ in rows:
            assert reverse(name) not in account, name
    assert reverse("records:tokens") in account
    assert reverse("set_language") in account
    assert reverse("logout") in account


def test_the_current_page_marks_its_link_and_its_group(logged_in):
    header = header_of(logged_in.get(reverse("records:conditions_list")))

    assert f'href="{reverse("records:conditions_list")}" aria-current="page"' in header
    assert "nav-more-toggle is-current" in header


def test_a_subpage_marks_its_link_and_its_group(logged_in):
    header = header_of(logged_in.get(reverse("records:memory_review")))

    assert f'href="{reverse("records:memory_list")}" aria-current="page"' in header
    assert "nav-more-toggle is-current" in header


def test_a_destination_dropped_from_the_header_is_reachable_from_its_section(logged_in):
    settings = logged_in.get(reverse("records:settings")).content.decode()

    for name in [*SETTINGS_LINKS, "records:memory_review"]:
        assert reverse(name) in settings, name
    assert reverse("password") in settings


def test_the_anonymous_header_carries_no_navigation(client):
    header = header_of(client.get(reverse("login")))

    assert "nav-group-1" not in header
    assert 'id="account-menu"' not in header
