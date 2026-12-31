"""Views for the Checklists module (issues #21 and #22)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import BadRequest, PermissionDenied
from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import checklist_services as svc
from .forms_checklists import (
    ChecklistForm, ChecklistShareForm, ChecklistShareLinkForm, HeaderFieldForm, ItemForm, RunNameForm,
    SectionForm, StartRunForm,
)
from .models import (
    Checklist, ChecklistHeaderField, ChecklistItem, ChecklistPermission, ChecklistRun,
    ChecklistSection, ChecklistShareLink,
)
from .views import _t, link_not_available, raise_permission

CHECKLIST_LEVELS = ('viewer', 'runner', 'editor')


def _deny(request, text):
    raise PermissionDenied(_t(request, text))


def _editable(request, checklist_id):
    checklist = get_object_or_404(Checklist, id=checklist_id)
    if not checklist.can_edit(request.user):
        _deny(request, "You don't have permission to edit this checklist")
    return checklist


def _owned(request, checklist_id):
    checklist = get_object_or_404(Checklist, id=checklist_id)
    if checklist.owner != request.user:
        _deny(request, "Only the owner can do this")
    return checklist


def _first_error(form):
    for errors in form.errors.values():
        return errors[0]
    return ''


def _numbered_sections(checklist):
    """[(section_no, section, [(item_no, item)])] for display."""
    out = []
    for s_no, section in enumerate(checklist.sections.prefetch_related('items'), start=1):
        out.append((s_no, section, [(f'{s_no}.{i}', it) for i, it in enumerate(section.items.all(), start=1)]))
    return out


# ── Lists, gallery, create ────────────────────────────────────────────────────

@login_required
def checklist_list(request):
    own = Checklist.objects.filter(owner=request.user).annotate(run_count=Count('runs', distinct=True))
    shared = (
        Checklist.objects.filter(permissions__user=request.user)
        .select_related('owner').annotate(run_count=Count('runs', distinct=True)).distinct()
    )
    return render(request, 'checklists/checklist_list.html', {
        'checklists': own,
        'shared_checklists': shared,
        'template_count': Checklist.objects.filter(is_template=True).count(),
    })


@login_required
def checklist_templates(request):
    q = request.GET.get('q', '').strip()
    templates = (
        Checklist.objects.filter(is_template=True).select_related('owner')
        .annotate(item_count=Count('sections__items', distinct=True))
    )
    if q:
        templates = templates.filter(title__icontains=q)
    return render(request, 'checklists/checklist_templates.html', {'templates': templates, 'q': q})


@login_required
def checklist_create(request):
    if request.method == 'POST':
        form = ChecklistForm(request.POST)
        if form.is_valid():
            checklist = svc.create_checklist(
                request.user, form.cleaned_data['title'], form.cleaned_data['description'] or ''
            )
            messages.success(request, _t(request, 'Checklist created'))
            return redirect('checklist_edit', checklist_id=checklist.id)
    else:
        form = ChecklistForm()
    return render(request, 'checklists/checklist_create.html', {'form': form})


@login_required
def checklist_detail(request, checklist_id):
    checklist = get_object_or_404(Checklist.objects.select_related('owner'), id=checklist_id)
    if not checklist.can_view(request.user):
        _deny(request, "You don't have permission to view this checklist")
    runs = []
    if checklist.can_view_runs(request.user):
        runs = list(checklist.runs.select_related('created_by'))
        for run in runs:
            run.stats = run.summary()
    return render(request, 'checklists/checklist_detail.html', {
        'checklist': checklist,
        'sections': _numbered_sections(checklist),
        'header_fields': checklist.header_fields.all(),
        'runs': runs,
        'permission': checklist.get_user_permission(request.user),
        'can_edit': checklist.can_edit(request.user),
        'can_run': checklist.can_run(request.user),
        'is_owner': checklist.owner == request.user,
    })


@login_required
def checklist_edit(request, checklist_id):
    checklist = _editable(request, checklist_id)
    if request.method == 'POST':
        form = ChecklistForm(request.POST, instance=checklist)
        if form.is_valid():
            form.save()
            messages.success(request, _t(request, 'Checklist updated'))
            return redirect('checklist_edit', checklist_id=checklist.id)
    else:
        form = ChecklistForm(instance=checklist)
    return render(request, 'checklists/checklist_edit.html', {
        'checklist': checklist,
        'form': form,
        'sections': _numbered_sections(checklist),
        'header_fields': checklist.header_fields.all(),
        'section_form': SectionForm(),
        'item_form': ItemForm(),
        'header_form': HeaderFieldForm(),
        'is_owner': checklist.owner == request.user,
    })


@login_required
def checklist_delete(request, checklist_id):
    checklist = _owned(request, checklist_id)
    if request.method == 'POST':
        checklist.delete()
        messages.success(request, _t(request, 'Checklist deleted'))
        return redirect('checklist_list')
    return render(request, 'checklists/confirm_delete.html', {
        'object_label': checklist.title,
        'cancel_url': 'checklist_edit',
        'cancel_id': checklist.id,
    })


@login_required
@require_POST
def checklist_toggle_template(request, checklist_id):
    checklist = _owned(request, checklist_id)
    checklist.is_template = not checklist.is_template
    checklist.save(update_fields=['is_template', 'updated_at'])
    messages.success(request, _t(
        request, 'Published as template' if checklist.is_template else 'Removed from templates'
    ))
    target = 'checklist_detail' if request.POST.get('next_url') == 'detail' else 'checklist_edit'
    return redirect(target, checklist_id=checklist.id)


@login_required
@require_POST
def checklist_use_template(request, checklist_id):
    checklist = get_object_or_404(Checklist, id=checklist_id)
    if not checklist.can_view(request.user):
        _deny(request, "You don't have permission to view this checklist")
    copy = svc.copy_checklist(checklist, request.user)
    messages.success(request, _t(request, 'Copy created. You can now edit it or start a run.'))
    return redirect('checklist_edit', checklist_id=copy.id)


# ── Builder: header fields / sections / items ─────────────────────────────────

def _back(checklist):
    return redirect('checklist_edit', checklist_id=checklist.id)


def _number(request, name):
    try:
        return int(request.POST.get(name, ''))
    except ValueError:
        raise BadRequest(f'{name} must be a number')


@login_required
@require_POST
def checklist_header_add(request, checklist_id):
    checklist = _editable(request, checklist_id)
    form = HeaderFieldForm(request.POST)
    if form.is_valid():
        ChecklistHeaderField.objects.create(
            checklist=checklist, label=form.cleaned_data['label'].strip(),
            position=svc.next_position(checklist.header_fields),
        )
    else:
        messages.error(request, _first_error(form))
    return _back(checklist)


def _header(request, header_id):
    header = get_object_or_404(ChecklistHeaderField.objects.select_related('checklist'), id=header_id)
    if not header.checklist.can_edit(request.user):
        _deny(request, "You don't have permission to edit this checklist")
    return header


@login_required
@require_POST
def checklist_header_edit(request, header_id):
    header = _header(request, header_id)
    form = HeaderFieldForm(request.POST)
    if form.is_valid():
        header.label = form.cleaned_data['label'].strip()
        header.save(update_fields=['label'])
    else:
        messages.error(request, _first_error(form))
    return _back(header.checklist)


@login_required
@require_POST
def checklist_header_delete(request, header_id):
    header = _header(request, header_id)
    checklist = header.checklist
    header.delete()
    return _back(checklist)


@login_required
@require_POST
def checklist_header_move(request, header_id):
    header = _header(request, header_id)
    svc.move(header, _number(request, 'position'))
    return _back(header.checklist)


@login_required
@require_POST
def checklist_section_add(request, checklist_id):
    checklist = _editable(request, checklist_id)
    form = SectionForm(request.POST)
    if form.is_valid():
        ChecklistSection.objects.create(
            checklist=checklist, title=form.cleaned_data['title'].strip(),
            position=svc.next_position(checklist.sections),
        )
    else:
        messages.error(request, _first_error(form))
    return _back(checklist)


def _section(request, section_id):
    section = get_object_or_404(ChecklistSection.objects.select_related('checklist'), id=section_id)
    if not section.checklist.can_edit(request.user):
        _deny(request, "You don't have permission to edit this checklist")
    return section


@login_required
@require_POST
def checklist_section_edit(request, section_id):
    section = _section(request, section_id)
    form = SectionForm(request.POST)
    if form.is_valid():
        section.title = form.cleaned_data['title'].strip()
        section.save(update_fields=['title'])
    else:
        messages.error(request, _first_error(form))
    return _back(section.checklist)


@login_required
@require_POST
def checklist_section_delete(request, section_id):
    section = _section(request, section_id)
    checklist = section.checklist
    section.delete()
    return _back(checklist)


@login_required
@require_POST
def checklist_section_move(request, section_id):
    section = _section(request, section_id)
    svc.move(section, _number(request, 'position'))
    return _back(section.checklist)


@login_required
@require_POST
def checklist_item_add(request, section_id):
    section = _section(request, section_id)
    form = ItemForm(request.POST)
    if form.is_valid():
        ChecklistItem.objects.create(
            section=section, description=form.cleaned_data['description'].strip(),
            position=svc.next_position(section.items),
        )
    else:
        messages.error(request, _first_error(form))
    return _back(section.checklist)


def _item(request, item_id):
    item = get_object_or_404(ChecklistItem.objects.select_related('section__checklist'), id=item_id)
    if not item.section.checklist.can_edit(request.user):
        _deny(request, "You don't have permission to edit this checklist")
    return item


@login_required
@require_POST
def checklist_item_edit(request, item_id):
    item = _item(request, item_id)
    form = ItemForm(request.POST)
    if form.is_valid():
        item.description = form.cleaned_data['description'].strip()
        item.save(update_fields=['description'])
    else:
        messages.error(request, _first_error(form))
    return _back(item.section.checklist)


@login_required
@require_POST
def checklist_item_delete(request, item_id):
    item = _item(request, item_id)
    checklist = item.section.checklist
    item.delete()
    return _back(checklist)


@login_required
@require_POST
def checklist_item_move(request, item_id):
    item = _item(request, item_id)
    section = get_object_or_404(item.section.checklist.sections, id=_number(request, 'section'))
    svc.move(item, _number(request, 'position'), section)
    return _back(item.section.checklist)


# ── Sharing ───────────────────────────────────────────────────────────────────

@login_required
def checklist_share(request, checklist_id):
    checklist = _owned(request, checklist_id)
    return render(request, 'checklists/checklist_share.html', {
        'checklist': checklist,
        'permissions': checklist.permissions.select_related('user'),
        'share_form': ChecklistShareForm(),
        'share_links': checklist.share_links.all(),
        'link_form': ChecklistShareLinkForm(),
    })


@login_required
@require_POST
def checklist_share_add(request, checklist_id):
    checklist = _owned(request, checklist_id)
    form = ChecklistShareForm(request.POST)
    if form.is_valid():
        email = form.cleaned_data['user_email']
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            messages.error(request, f"{_t(request, 'No user found with email')} {email}")
        elif user == checklist.owner:
            messages.error(request, _t(request, 'You cannot add permissions to the owner'))
        else:
            ChecklistPermission.objects.update_or_create(
                checklist=checklist, user=user,
                defaults={'permission_type': form.cleaned_data['permission_type']},
            )
            messages.success(request, f"{_t(request, 'Permission saved for')} {user.username}")
    else:
        messages.error(request, _first_error(form))
    return redirect('checklist_share', checklist_id=checklist.id)


@login_required
@require_POST
def checklist_share_remove(request, permission_id):
    permission = get_object_or_404(ChecklistPermission.objects.select_related('checklist'), id=permission_id)
    if permission.checklist.owner != request.user:
        _deny(request, "Only the owner can do this")
    checklist_id = permission.checklist_id
    permission.delete()
    messages.success(request, _t(request, 'Permission removed'))
    return redirect('checklist_share', checklist_id=checklist_id)


@login_required
@require_POST
def checklist_link_add(request, checklist_id):
    checklist = _owned(request, checklist_id)
    form = ChecklistShareLinkForm(request.POST)
    if form.is_valid():
        checklist.share_links.create(
            permission_type=form.cleaned_data['permission_type'], expires_at=form.expires_at(),
        )
        messages.success(request, _t(request, 'Share link created successfully'))
    else:
        messages.error(request, _first_error(form))
    return redirect('checklist_share', checklist_id=checklist.id)


@login_required
@require_POST
def checklist_link_delete(request, link_id):
    link = get_object_or_404(ChecklistShareLink.objects.select_related('checklist'), id=link_id)
    if link.checklist.owner != request.user:
        _deny(request, "Only the owner can do this")
    link.delete()
    messages.success(request, _t(request, 'Share link deleted successfully'))
    return redirect('checklist_share', checklist_id=link.checklist_id)


@login_required
def checklist_shared_link(request, token):
    """Signed-out visitors go through the login page and come back here."""
    link = ChecklistShareLink.objects.select_related('checklist').filter(token=token).first()
    if link is None or not link.is_valid():
        return link_not_available(request, status=200 if link else 404)
    checklist = link.checklist
    if request.user != checklist.owner and raise_permission(
        checklist.permissions, request.user, link.permission_type, CHECKLIST_LEVELS
    ):
        messages.success(request, _t(request, 'This checklist is now in your list'))
    return redirect('checklist_detail', checklist_id=checklist.id)


# ── Runs ──────────────────────────────────────────────────────────────────────

@login_required
def checklist_run_start(request, checklist_id):
    checklist = get_object_or_404(Checklist, id=checklist_id)
    if not checklist.can_run(request.user):
        _deny(request, "You don't have permission to run this checklist")
    if request.method == 'POST':
        form = StartRunForm(checklist, request.POST)
        if form.is_valid():
            try:
                run = svc.start_run(checklist, request.user, form.cleaned_data['name'], form.header_values())
            except ValueError:
                messages.error(request, _t(request, 'Add at least one item before starting a run'))
            else:
                return redirect('checklist_run_detail', run_id=run.id)
    else:
        form = StartRunForm(checklist)
    return render(request, 'checklists/run_start.html', {'checklist': checklist, 'form': form})


def _run(request, run_id):
    run = get_object_or_404(ChecklistRun.objects.select_related('checklist'), id=run_id)
    if not run.checklist.can_view_runs(request.user):
        _deny(request, "You don't have permission to view this run")
    return run


@login_required
def checklist_run_detail(request, run_id):
    run = _run(request, run_id)
    can_run = run.checklist.can_run(request.user)
    if request.method == 'POST':
        if not can_run or run.status != 'in_progress':
            _deny(request, "You don't have permission to edit this run")
        saved = svc.save_run_results(run, {
            item.id: (request.POST.get(f'result_{item.id}'), request.POST.get(f'remarks_{item.id}'))
            for item in run.items.all()
        })
        if not saved:
            messages.error(request, _t(request, 'This checklist no longer allows Partially Pass. Choose another result.'))
            return redirect('checklist_run_detail', run_id=run.id)
        name_form = RunNameForm(request.POST) if 'name' in request.POST else None
        if name_form and not name_form.is_valid():
            messages.error(request, _first_error(name_form))
            return redirect('checklist_run_detail', run_id=run.id)
        if name_form:
            run.name = name_form.cleaned_data['name']
            run.save(update_fields=['name', 'updated_at'])
        if request.POST.get('action') == 'complete':
            try:
                svc.complete_run(run)
            except ValueError:
                if run.items.filter(result='').exists():
                    messages.error(request, _t(request, 'Every question needs a result before completing'))
                missing = svc.missing_remarks(run)
                if missing:
                    text = _t(request, 'Fail and Partially Pass need a remark. Missing in:')
                    messages.error(request, f"{text} {', '.join(missing)}")
            else:
                messages.success(request, _t(request, 'Run completed'))
        else:
            messages.success(request, _t(request, 'Progress saved'))
        return redirect('checklist_run_detail', run_id=run.id)
    groups = []
    for item in run.items.all():
        section_no = item.number.split('.')[0]
        if not groups or groups[-1]['no'] != section_no:
            groups.append({'no': section_no, 'title': item.section_title, 'items': []})
        groups[-1]['items'].append(item)
    return render(request, 'checklists/run_detail.html', {
        'run': run,
        'checklist': run.checklist,
        'groups': groups,
        'header_values': run.header_values.all(),
        'stats': run.summary(),
        'show_partial': run.shows_partial(),
        'can_run': can_run,
        'editable': can_run and run.status == 'in_progress',
        'can_edit': run.checklist.can_edit(request.user),
    })


@login_required
@require_POST
def checklist_run_reopen(request, run_id):
    run = _run(request, run_id)
    if not run.checklist.can_edit(request.user):
        _deny(request, "You don't have permission to edit this run")
    svc.reopen_run(run)
    return redirect('checklist_run_detail', run_id=run.id)


@login_required
def checklist_run_delete(request, run_id):
    run = _run(request, run_id)
    if not run.checklist.can_edit(request.user):
        _deny(request, "You don't have permission to edit this run")
    if request.method == 'POST':
        checklist_id = run.checklist_id
        run.delete()
        messages.success(request, _t(request, 'Run deleted'))
        return redirect('checklist_detail', checklist_id=checklist_id)
    return render(request, 'checklists/confirm_delete.html', {
        'object_label': f'#{run.sequence} {run.name}',
        'cancel_url': 'checklist_run_detail',
        'cancel_id': run.id,
    })


@login_required
def checklist_run_export(request, run_id):
    run = _run(request, run_id)
    wb = svc.export_run_xlsx(run, getattr(request, 'LANGUAGE_CODE', 'en'))
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = (
        f'attachment; filename="checklist_{run.checklist_id}_run_{run.sequence}.xlsx"'
    )
    wb.save(response)
    return response
