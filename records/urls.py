"""UI routes from the plan's §6 table, one CRUD block per resource."""

from django.urls import path
from django.views.generic import RedirectView

from records import views as V

app_name = "records"

urlpatterns = [
    path("", V.dashboard, name="dashboard"),
    path("context/person", V.person, name="person"),
    path("context/environment", V.environment, name="environment"),
    path("context/program", V.program_page_moved, name="program"),
    path("context/goals", V.RESOURCE_VIEWS["goals"]["list"], name="goals_list"),
    path("goals/new", V.RESOURCE_VIEWS["goals"]["new"], name="goals_new"),
    path("goals/<int:pk>", V.RESOURCE_VIEWS["goals"]["detail"], name="goals_detail"),
    path("goals/<int:pk>/edit", V.RESOURCE_VIEWS["goals"]["edit"], name="goals_edit"),
    path("goals/<int:pk>/delete", V.RESOURCE_VIEWS["goals"]["delete"], name="goals_delete"),
    path("quick", V.quick, name="quick"),
    path("quick/symptom", V.quick_symptom, name="quick_symptom"),
    path("quick/dose", V.quick_dose, name="quick_dose"),
    path("quick/note", V.quick_note, name="quick_note"),
    path("quick/checkin", V.quick_checkin, name="quick_checkin"),
    path("quick/event", V.quick_event, name="quick_event"),
    path("timeline", V.timeline, name="timeline"),
    path("regimen", V.regimen, name="regimen"),
    path("doses/<int:pk>", V.doses_detail, name="doses_detail"),
    path("doses/<int:pk>/edit", V.DoseEdit, name="doses_edit"),
    path("doses/<int:pk>/delete", V.DoseDeleteView, name="doses_delete"),
    path("memory", V.memory_list, name="memory_list"),
    path("memory/new", V.memory_new, name="memory_new"),
    path("memory/review", V.memory_review, name="memory_review"),
    path("memory/<int:pk>", V.memory_detail, name="memory_detail"),
    path("memory/<int:pk>/edit", V.memory_edit, name="memory_edit"),
    path("memory/<int:pk>/correct", V.memory_correct, name="memory_correct"),
    path("memory/<int:pk>/delete", V.memory_delete, name="memory_delete"),
    path("memory/<int:pk>/pin", V.memory_pin, name="memory_pin"),
    path("memory/<int:pk>/lock", V.memory_lock, name="memory_lock"),
    path("memory/<int:pk>/done", V.memory_done, name="memory_done"),
    path("tokens", V.tokens, name="tokens"),
    path("tokens/<int:pk>/revoke", V.token_revoke, name="token_revoke"),
    path("tokens/<int:pk>/delete", V.token_delete, name="token_delete"),
    path("proposals", V.proposals, name="proposals"),
    path("settings", V.settings_page, name="settings"),
    path("settings/domains/<slug:domain>", V.domain_setting, name="domain_setting"),
    path("audit", V.audit_log, name="audit"),
    path("labs", V.labs_list, name="labs_list"),
    path("labs/import", V.labs_import, name="labs_import"),
    path("labs/new", V.labs_new, name="labs_new"),
    path("labs/analytes/<path:code>", V.labs_analyte, name="labs_analyte"),
    path("labs/<int:pk>", V.labs_detail, name="labs_detail"),
    path("labs/<int:pk>/edit", V.LabEdit, name="labs_edit"),
    path("labs/<int:pk>/delete", V.LabDelete, name="labs_delete"),
    path("export", V.export_data, name="export"),
    path("purge", V.purge, name="purge"),
    path("search", V.search, name="search"),
]

urlpatterns += [
    path(
        "symptoms/<int:pk>/promote/<slug:target>",
        V.promote_symptom,
        name="promote_symptom",
    ),
]

for slug in (
    "programs",
    "conditions",
    "injuries",
    "allergies",
    "medications",
    "vaccinations",
    "practitioners",
    "appointments",
    "events",
    "measurements",
    "symptoms",
    "checkins",
    "notes",
):
    views = V.RESOURCE_VIEWS[slug]
    urlpatterns += [
        path(slug, views["list"], name=f"{slug}_list"),
        path(f"{slug}/new", views["new"], name=f"{slug}_new"),
        path(f"{slug}/<int:pk>", views["detail"], name=f"{slug}_detail"),
        path(f"{slug}/<int:pk>/edit", views["edit"], name=f"{slug}_edit"),
        path(f"{slug}/<int:pk>/delete", views["delete"], name=f"{slug}_delete"),
    ]

# The rename left /periods*, /quick/period and /quick/measurement in bookmarks and links;
# they are the same pages under their new names. The API paths stay 404 on purpose.
for suffix, view_name in (
    ("", "records:events_list"),
    ("/new", "records:events_new"),
    ("/<int:pk>", "records:events_detail"),
    ("/<int:pk>/edit", "records:events_edit"),
    ("/<int:pk>/delete", "records:events_delete"),
):
    urlpatterns += [
        path(f"periods{suffix}", RedirectView.as_view(pattern_name=view_name, permanent=True))
    ]

urlpatterns += [
    path(
        "quick/period",
        RedirectView.as_view(pattern_name="records:quick_event", permanent=True),
    ),
    path(
        "quick/measurement",
        RedirectView.as_view(pattern_name="records:measurements_new", permanent=True),
    ),
]
