from django.contrib import admin

from .models import (
    Checklist, ChecklistHeaderField, ChecklistItem, ChecklistPermission,
    ChecklistRun, ChecklistRunHeaderValue, ChecklistRunItem, ChecklistSection,
)

for _model in (
    Checklist, ChecklistHeaderField, ChecklistSection, ChecklistItem, ChecklistPermission,
    ChecklistRun, ChecklistRunHeaderValue, ChecklistRunItem,
):
    admin.site.register(_model)
