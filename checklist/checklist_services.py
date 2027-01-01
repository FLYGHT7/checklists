"""Business logic for the Checklists module (kept out of the views for testability)."""
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from .models import (
    Checklist, ChecklistHeaderField, ChecklistItem, ChecklistRun, ChecklistRunHeaderValue,
    ChecklistRunItem, ChecklistSection,
)
from .translation import translate

DEFAULT_HEADER_FIELDS = ['Procedure Name', 'Airport', 'Minima Lines']
VALID_RESULTS = {'', 'pass', 'partial', 'fail', 'na'}
RESULTS_WITH_REMARK = ('partial', 'fail')
MAX_REMARKS = 2000
MAX_HEADER_VALUE = 255


@transaction.atomic
def create_checklist(owner, title, description=''):
    checklist = Checklist.objects.create(owner=owner, title=title, description=description)
    ChecklistHeaderField.objects.bulk_create([
        ChecklistHeaderField(checklist=checklist, label=label, position=i)
        for i, label in enumerate(DEFAULT_HEADER_FIELDS)
    ])
    return checklist


@transaction.atomic
def copy_checklist(source, owner):
    """Independent deep copy. Editing the copy never touches the source."""
    origin = source if source.is_template else source.source_template
    copy = Checklist.objects.create(
        owner=owner, title=source.title, description=source.description,
        is_template=False, source_template=origin, allow_partial=source.allow_partial,
    )
    ChecklistHeaderField.objects.bulk_create([
        ChecklistHeaderField(checklist=copy, label=h.label, position=h.position)
        for h in source.header_fields.all()
    ])
    for section in source.sections.prefetch_related('items'):
        new_section = ChecklistSection.objects.create(
            checklist=copy, title=section.title, position=section.position
        )
        ChecklistItem.objects.bulk_create([
            ChecklistItem(section=new_section, description=i.description, position=i.position)
            for i in section.items.all()
        ])
    return copy


@transaction.atomic
def start_run(checklist, user, name, header_values=None):
    """Create run #N with a snapshot of the headers and every item."""
    header_values = header_values or {}
    locked = Checklist.objects.select_for_update().get(pk=checklist.pk)
    sections = list(locked.sections.prefetch_related('items'))
    if not any(s.items.all() for s in sections):
        raise ValueError('Checklist has no items')

    last = locked.runs.aggregate(m=Max('sequence'))['m'] or 0
    run = ChecklistRun.objects.create(
        checklist=locked, sequence=last + 1, name=name.strip(), created_by=user
    )
    ChecklistRunHeaderValue.objects.bulk_create([
        ChecklistRunHeaderValue(
            run=run, label=h.label, position=i,
            value=(header_values.get(h.id) or '').strip()[:MAX_HEADER_VALUE],
        )
        for i, h in enumerate(locked.header_fields.all())
    ])
    rows = []
    position = 0
    for s_index, section in enumerate(sections, start=1):
        for i_index, item in enumerate(section.items.all(), start=1):
            rows.append(ChecklistRunItem(
                run=run, item=item, section_title=section.title,
                number=f'{s_index}.{i_index}', description=item.description, position=position,
            ))
            position += 1
    ChecklistRunItem.objects.bulk_create(rows)
    return run


@transaction.atomic
def save_run_results(run, data):
    """data: {run_item_id: (result, remarks)}. None leaves that value as it is.

    Unknown ids / bad results are ignored. Returns False if a Partially Pass was
    left out because the checklist does not allow it.
    """
    shows_partial = run.shows_partial()
    refused = False
    items = {i.id: i for i in run.items.select_for_update()}
    changed = []
    for item_id, (result, remarks) in data.items():
        item = items.get(item_id)
        if result == 'partial' and not shows_partial:
            result, refused = None, True
        if item is None or (result is None and remarks is None):
            continue
        if result is not None:
            item.result = result if result in VALID_RESULTS else ''
        if remarks is not None:
            # Browsers send line breaks as two characters but count them as one.
            item.remarks = remarks.replace('\r\n', '\n')[:MAX_REMARKS]
        changed.append(item)
    if changed:
        ChecklistRunItem.objects.bulk_update(changed, ['result', 'remarks'])
        run.save(update_fields=['updated_at'])
    return not refused


def missing_remarks(run):
    """Numbers of the items whose result needs a remark and have none."""
    return [i.number for i in run.items.filter(result__in=RESULTS_WITH_REMARK) if not i.remarks.strip()]


@transaction.atomic
def complete_run(run):
    if run.items.filter(result='').exists():
        raise ValueError('Run has pending items')
    if missing_remarks(run):
        raise ValueError('Run has items without a remark')
    run.status = 'completed'
    run.completed_at = timezone.now()
    run.save(update_fields=['status', 'completed_at', 'updated_at'])


def reopen_run(run):
    run.status = 'in_progress'
    run.completed_at = None
    run.save(update_fields=['status', 'completed_at', 'updated_at'])


def _siblings(obj):
    if isinstance(obj, ChecklistItem):
        return ChecklistItem.objects.filter(section=obj.section_id)
    if isinstance(obj, ChecklistSection):
        return ChecklistSection.objects.filter(checklist=obj.checklist_id)
    if isinstance(obj, ChecklistHeaderField):
        return ChecklistHeaderField.objects.filter(checklist=obj.checklist_id)
    raise TypeError(type(obj))


@transaction.atomic
def move(obj, position, section=None):
    """Put ``obj`` at ``position`` among its siblings. An item can also change ``section``."""
    checklist_id = obj.section.checklist_id if isinstance(obj, ChecklistItem) else obj.checklist_id
    Checklist.objects.select_for_update().get(pk=checklist_id)  # one move at a time
    if section is not None:
        obj.section = section
        obj.save(update_fields=['section'])
    siblings = list(_siblings(obj).exclude(pk=obj.pk))
    siblings.insert(max(0, min(position, len(siblings))), obj)
    for index, sibling in enumerate(siblings):
        sibling.position = index
    type(obj).objects.bulk_update(siblings, ['position'])


def next_position(queryset):
    last = queryset.aggregate(m=Max('position'))['m']
    return 0 if last is None else last + 1


# ── Excel export ──────────────────────────────────────────────────────────────

_GREY = PatternFill('solid', fgColor='D9D9D9')
_FILLS = {
    'pass': PatternFill('solid', fgColor='C6E0B4'),
    'partial': PatternFill('solid', fgColor='FFE699'),
    'fail': PatternFill('solid', fgColor='F8CBAD'),
    'na': PatternFill('solid', fgColor='D9D9D9'),
}
_THIN = Side(style='thin', color='999999')
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


def export_run_xlsx(run, lang='en'):
    t = lambda text: translate(text, lang)
    result_label = {'': '', **{value: t(label) for value, label in ChecklistRunItem.RESULT_CHOICES}}
    shows_partial = run.shows_partial()
    result_title = t('Result') if shows_partial else t('Pass, Fail or N/A')

    wb = Workbook()
    ws = wb.active
    ws.title = f'Run {run.sequence}'[:31]
    for col, width in zip('ABCD', (8, 50, 14, 40)):
        ws.column_dimensions[col].width = width

    row = 1
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)
    ws.cell(row, 1, run.checklist.title).font = Font(bold=True, size=14)
    ws.cell(row, 1).alignment = Alignment(horizontal='center')
    row += 1

    ws.cell(row, 1, f'{t("Run")} #{run.sequence}')
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=2)
    ws.cell(row, 3, run.name)
    ws.merge_cells(start_row=row, start_column=3, end_row=row, end_column=4)
    for c in range(1, 5):
        ws.cell(row, c).fill = _GREY
    ws.cell(row, 1).font = Font(bold=True)
    row += 1

    for hv in run.header_values.all():
        ws.cell(row, 1, hv.label).font = Font(bold=True)
        ws.cell(row, 1).alignment = Alignment(horizontal='right')
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=2)
        ws.cell(row, 3, hv.value)
        ws.merge_cells(start_row=row, start_column=3, end_row=row, end_column=4)
        for c in range(1, 5):
            ws.cell(row, c).fill = _GREY
        row += 1

    current_section = None
    for item in run.items.all():
        if item.section_title != current_section or current_section is None:
            current_section = item.section_title
            section_no = item.number.split('.')[0]
            ws.cell(row, 1, f'{section_no}. {item.section_title}').font = Font(bold=True)
            ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)
            for c in range(1, 5):
                ws.cell(row, c).fill = _GREY
            row += 1
            for c, text in enumerate(
                ('Id', t('Description'), result_title, t('Remarks')), start=1
            ):
                cell = ws.cell(row, c, text)
                cell.font = Font(bold=True)
                cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                cell.border = _BORDER
            row += 1
        values = (item.number, item.description, result_label[item.result], item.remarks)
        for c, value in enumerate(values, start=1):
            cell = ws.cell(row, c, value)
            cell.border = _BORDER
            cell.alignment = Alignment(
                vertical='center', wrap_text=c in (2, 4),
                horizontal='center' if c in (1, 3) else None,
            )
            if item.result in _FILLS:
                cell.fill = _FILLS[item.result]
        row += 1

    summary = run.summary()
    row += 1
    status = t('Completed') if run.status == 'completed' else t('In progress')
    ws.cell(row, 1, f'{t("Status")}: {status}').font = Font(bold=True)
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=2)
    partial = f'{t("Partially Pass")}: {summary["partial"]}  ' if shows_partial else ''
    ws.cell(row, 3, (
        f'{t("Pass")}: {summary["pass"]}  {partial}{t("Fail")}: {summary["fail"]}  '
        f'{t("N/A")}: {summary["na"]}  {t("Pending")}: {summary["pending"]}'
    ))
    ws.merge_cells(start_row=row, start_column=3, end_row=row, end_column=4)
    if run.completed_at:
        row += 1
        ws.cell(row, 1, f'{t("Completed")}: {run.completed_at:%d/%m/%Y %H:%M}')
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)
    return wb
