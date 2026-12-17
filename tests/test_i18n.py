"""The UI language: cookie only, English everywhere else, and a complete catalogue."""

from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from records import models as M
from records import registries as R
from tools.compile_translations import catalogue_paths, catalogue_problems, parse


def test_the_cookie_switches_the_page_and_its_language_attribute(client):
    response = client.get(reverse("login"), HTTP_COOKIE="django_language=sv")
    body = response.content.decode()

    assert response["Content-Language"] == "sv"
    assert 'lang="sv"' in body
    assert "Logga in" in body
    assert "Sign in" not in body


def test_a_first_visit_is_english_whatever_the_browser_asks_for(client):
    response = client.get(reverse("login"), HTTP_ACCEPT_LANGUAGE="sv-SE,sv;q=0.9")

    assert response["Content-Language"] == "en"
    assert 'lang="en"' in response.content.decode()
    assert "Sign in" in response.content.decode()


def test_an_unknown_cookie_falls_back_to_english(client):
    response = client.get(reverse("login"), HTTP_COOKIE="django_language=de")

    assert response["Content-Language"] == "en"


def test_the_switcher_sets_the_cookie_and_returns_to_the_page(client):
    response = client.post(reverse("set_language"), {"language": "sv", "next": "/login/"})

    assert response.status_code == 302
    assert response["Location"] == "/login/"
    assert response.cookies["django_language"].value == "sv"


def test_the_ui_varies_on_the_cookie_so_a_cache_cannot_mix_languages(client):
    assert "Cookie" in client.get(reverse("login")).headers["Vary"]


def test_the_api_and_the_admin_stay_english(api, client):
    assert api.get("/api/v1/goals").headers["Content-Language"] == "en"

    response = client.get("/admin/login/", HTTP_COOKIE="django_language=sv")
    assert response.status_code == 200
    assert response.headers["Content-Language"] == "en"
    assert "Logga in" not in response.content.decode()


def test_the_catalogue_is_complete_and_has_no_placeholders_of_its_own():
    sources = catalogue_paths()

    assert sources, "the Swedish catalogue is the point of the language switcher"
    assert {problem for source in sources for problem in catalogue_problems(source)} == set()

    msgids = {entry.msgid for source in sources for entry in parse(source)[0]}
    assert set(R.LAB_GROUPS) <= msgids


def test_the_audit_snapshot_count_speaks_the_page_language(user, logged_in):
    entry = M.MemoryEntry._default_manager.create(
        user=user,
        kind="fact",
        subject="sleep",
        statement="Synthetic claim going away.",
        observed_at=timezone.now(),
    )
    logged_in.post(reverse("records:memory_delete", args=[entry.pk]))

    english = logged_in.get(reverse("records:audit")).content.decode()
    logged_in.post(reverse("set_language"), {"language": "sv", "next": reverse("records:audit")})
    swedish = logged_in.get(reverse("records:audit")).content.decode()

    assert " fields" in english
    assert "fält" in swedish
    assert " fields" not in swedish


def test_the_labs_page_translates_the_group_names(user, logged_in):
    M.Lab._default_manager.create(
        user=user,
        panel="Metabolic",
        analyte="ALAT",
        value=Decimal("0.45"),
        unit="µkat/L",
        collected_at=timezone.now(),
    )

    english = logged_in.get(reverse("records:labs_list")).content.decode()
    logged_in.post(
        reverse("set_language"), {"language": "sv", "next": reverse("records:labs_list")}
    )
    swedish = logged_in.get(reverse("records:labs_list")).content.decode()

    assert "Liver function tests" in english
    assert "Leverstatus" not in english
    assert "Leverstatus" in swedish
    assert "Liver function tests" not in swedish


def test_an_entry_missing_its_blank_line_does_not_swallow_the_next_one(tmp_path):
    source = tmp_path / "django.po"
    source.write_text('msgid "one"\nmsgstr "ett"\nmsgid "two"\nmsgstr "två"\n', encoding="utf-8")

    entries, _ = parse(source)

    assert [entry.msgid for entry in entries] == ["one", "two"]


def test_a_fuzzy_mark_without_its_blank_line_stays_on_the_entry_it_marks(tmp_path):
    source = tmp_path / "django.po"
    source.write_text(
        'msgid "one"\nmsgstr "ett"\n#, fuzzy\nmsgid "two"\nmsgstr "två"\n', encoding="utf-8"
    )

    entries, _ = parse(source)

    assert [(entry.msgid, entry.fuzzy) for entry in entries] == [("one", False), ("two", True)]
