import io
import re
from contextlib import contextmanager
from datetime import timedelta

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import caches
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .forms import GQuestionForm
from . import checklist_services as svc
from .models import (
    BankQuestion, Checklist, ChecklistItem, ChecklistPermission, ChecklistRun, ChecklistSection,
    FormPermission, FormShareLink, GAnswer, GForm, GQuestion, GResponse, TodoList,
)


def make_user(username, verified=True, password='S3cure-pass-123', **extra):
    user = User.objects.create_user(
        username=username, email=f'{username}@example.com', password=password, **extra
    )
    profile = user.userprofile  # created by post_save signal
    profile.email_verified = verified
    profile.save()
    return user


def make_checklist(owner, title='IFP', sections=(("Criteria", ("Item one", "Item two")),), template=False):
    checklist = svc.create_checklist(owner, title)
    for s_pos, (sec_title, items) in enumerate(sections):
        section = ChecklistSection.objects.create(checklist=checklist, title=sec_title, position=s_pos)
        for i_pos, text in enumerate(items):
            ChecklistItem.objects.create(section=section, description=text, position=i_pos)
    if template:
        checklist.is_template = True
        checklist.save()
    return checklist


@contextmanager
def stale_worker_memory():
    """Afterwards this process remembers what it did before the block, like a
    gunicorn worker that did not serve the requests made inside it."""
    cache = caches['default']
    entries, expirations = cache._cache.copy(), cache._expire_info.copy()
    yield
    cache._cache.update(entries)
    cache._expire_info.update(expirations)


class PassFailQuestionTypeTests(TestCase):
    """Regression: migration 0024 dropped 'pass_fail' and answers were never saved."""

    def setUp(self):
        self.owner = make_user('owner')
        self.form = GForm.objects.create(title='Preflight', user=self.owner, is_published=True)
        self.q = GQuestion.objects.create(form=self.form, text='Fuel checked?', question_type='pass_fail')

    def test_pass_fail_is_a_valid_choice_on_both_models(self):
        self.assertIn('pass_fail', dict(GQuestion.QUESTION_TYPES))
        self.assertIn('pass_fail', dict(BankQuestion.QUESTION_TYPES))

    def test_question_form_accepts_pass_fail(self):
        form = GQuestionForm(data={'text': 'Q', 'question_type': 'pass_fail', 'is_required': False})
        self.assertTrue(form.is_valid(), form.errors)

    def _respond(self, value):
        self.client.force_login(make_user('respondent'))
        return self.client.post(
            reverse('gform_respond', args=[self.form.id]),
            {f'question_{self.q.id}': value},
        )

    def test_respond_saves_pass_fail_answer(self):
        self._respond('fail')
        answer = GAnswer.objects.get(question=self.q)
        self.assertEqual(answer.text_answer, 'fail')

    def test_respond_ignores_unknown_pass_fail_value(self):
        self._respond('<script>alert(1)</script>')
        answer = GAnswer.objects.get(question=self.q)
        self.assertIsNone(answer.text_answer)

    def test_bank_edit_rejects_unknown_question_type(self):
        bq = BankQuestion.objects.create(text='B', question_type='short_text', created_by=self.owner)
        self.client.force_login(self.owner)
        self.client.post(reverse('gform_question_bank_edit', args=[bq.id]),
                         {'text': 'B', 'question_type': 'not_a_type'})
        bq.refresh_from_db()
        self.assertEqual(bq.question_type, 'short_text')


class FormPermissionTests(TestCase):
    def setUp(self):
        self.owner = make_user('owner')
        self.form = GForm.objects.create(title='F', user=self.owner, is_published=False)

    def _perm(self, role):
        user = make_user(f'u_{role}')
        FormPermission.objects.create(form=self.form, user=user, permission_type=role)
        return user

    def test_roles(self):
        self.assertEqual(self.form.get_user_permission(self.owner), 'owner')
        editor, responder, viewer = self._perm('editor'), self._perm('responder'), self._perm('viewer')
        stranger = make_user('stranger')
        self.assertTrue(self.form.can_edit(editor))
        self.assertFalse(self.form.can_edit(responder))
        self.assertTrue(self.form.can_respond(responder))
        self.assertFalse(self.form.can_respond(viewer))
        self.assertTrue(self.form.can_view(viewer))
        self.assertFalse(self.form.can_view(stranger))

    def test_stranger_cannot_view_unpublished_form(self):
        self.client.force_login(make_user('stranger'))
        response = self.client.get(reverse('gform_questions_json', args=[self.form.id]))
        self.assertEqual(response.status_code, 403)

    def test_published_form_is_viewable_by_anyone_logged_in(self):
        self.form.is_published = True
        self.form.save()
        self.assertTrue(self.form.can_view(make_user('stranger')))

    def test_stranger_cannot_open_editor(self):
        self.client.force_login(make_user('stranger'))
        response = self.client.get(reverse('gform_edit', args=[self.form.id]))
        self.assertNotEqual(response.status_code, 200)


class ShareLinkTests(TestCase):
    def setUp(self):
        self.owner = make_user('owner')
        self.form = GForm.objects.create(title='F', user=self.owner)

    def test_expiry(self):
        live = FormShareLink.objects.create(form=self.form, permission_type='viewer',
                                            expires_at=timezone.now() + timedelta(days=1))
        dead = FormShareLink.objects.create(form=self.form, permission_type='viewer',
                                            expires_at=timezone.now() - timedelta(minutes=1))
        forever = FormShareLink.objects.create(form=self.form, permission_type='viewer')
        self.assertTrue(live.is_valid())
        self.assertFalse(dead.is_valid())
        self.assertTrue(forever.is_valid())

    def test_expired_link_renders_expired_page(self):
        dead = FormShareLink.objects.create(form=self.form, permission_type='viewer',
                                            expires_at=timezone.now() - timedelta(minutes=1))
        response = self.client.get(reverse('gform_shared_link', args=[dead.token]))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'shared_link_expired.html')


class FormShareAccessTests(TestCase):
    """Issues #39, #53 and #55: links work on drafts and without an account."""

    def setUp(self):
        self.owner = make_user('owner')
        self.form = GForm.objects.create(title='Draft', user=self.owner)
        self.question = GQuestion.objects.create(form=self.form, question_type='short_text', text='Q')

    def link(self, role, **extra):
        return FormShareLink.objects.create(form=self.form, permission_type=role, **extra)

    def open(self, link, **extra):
        return self.client.get(reverse('gform_shared_link', args=[link.token]), follow=True, **extra)

    def answer(self, view):
        return self.client.post(reverse(view, args=[self.form.id]), {
            'email': 'guest@example.com', f'question_{self.question.id}': 'hello',
        })

    def test_guest_responds_to_a_draft_without_an_account(self):
        response = self.open(self.link('responder'))
        self.assertTemplateUsed(response, 'forms_google/respond_form.html')
        self.assertRedirects(self.answer('gform_respond'), reverse('gform_thank_you', args=[self.form.id]))
        self.assertEqual(GAnswer.objects.get().text_answer, 'hello')

    def test_viewer_link_shows_the_form_but_takes_no_answers(self):
        response = self.open(self.link('viewer'))
        self.assertTemplateUsed(response, 'forms_google/view_form.html')
        self.assertNotContains(response, 'type="submit" class="fs-submit-btn"')
        for view in ('gform_view', 'gform_respond'):
            self.assertEqual(self.answer(view).status_code, 403)
        self.assertFalse(GResponse.objects.exists())

    def test_access_ends_with_the_link(self):
        for end in ('delete', 'expire'):
            with self.subTest(end):
                link = self.link('responder')
                self.open(link)
                if end == 'delete':
                    link.delete()
                else:
                    link.expires_at = timezone.now() - timedelta(minutes=1)
                    link.save()
                self.assertEqual(self.answer('gform_respond').status_code, 403)

    def test_a_link_opens_only_its_own_form(self):
        other = GForm.objects.create(title='Other', user=self.owner)
        self.open(self.link('responder'))
        self.assertEqual(self.client.get(reverse('gform_respond', args=[other.id])).status_code, 403)

    def test_deleted_link_explains_itself(self):
        link = self.link('responder')
        link.delete()
        response = self.open(link)
        self.assertTemplateUsed(response, 'shared_link_expired.html')
        self.assertEqual(response.status_code, 404)

    def test_a_link_never_lowers_a_role(self):
        editor = make_user('editor')
        FormPermission.objects.create(form=self.form, user=editor, permission_type='editor')
        self.client.force_login(editor)
        self.open(self.link('viewer'))
        self.assertEqual(self.form.get_user_permission(editor), 'editor')

    def test_a_guest_keeps_responding_after_a_viewer_link(self):
        self.open(self.link('responder'))
        self.open(self.link('viewer'))
        self.assertRedirects(self.answer('gform_respond'), reverse('gform_thank_you', args=[self.form.id]))

    def test_owner_gets_no_permission_of_their_own_form(self):
        self.client.force_login(self.owner)
        self.open(self.link('responder'))
        self.assertFalse(self.form.permissions.exists())

    def test_editor_link_works_after_signing_in(self):
        caches['ratelimit'].clear()
        make_user('pilot')
        self.open(self.link('editor'))
        response = self.client.post(
            reverse('login'), {'username': 'pilot', 'password': 'S3cure-pass-123'}, follow=True,
        )
        self.assertTemplateUsed(response, 'forms_google/edit_form.html')

    def test_respond_page_has_no_app_header_and_uses_the_browser_language(self):
        for header, lang in (('en-US,en;q=0.9', 'en'), ('es-MX', 'es'), ('fr', 'es')):
            with self.subTest(header):
                self.client.cookies.clear()
                response = self.open(self.link('responder'), HTTP_ACCEPT_LANGUAGE=header)
                self.assertContains(response, f'<html lang="{lang}"')
                self.assertNotContains(response, '<header')
                self.assertNotContains(response, 'fs-back-link')

    def test_share_page_offers_email_and_links(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse('gform_share_form', args=[self.form.id]))
        self.assertContains(response, 'name="user_email"')
        self.assertContains(response, 'name="expires_in"')


class ChecklistShareLinkTests(TestCase):
    """Issue #64."""

    def setUp(self):
        self.owner, self.guest = make_user('owner'), make_user('guest')
        self.checklist = make_checklist(self.owner)

    def link(self, role, **extra):
        return self.checklist.share_links.create(permission_type=role, **extra)

    def url(self, link):
        return reverse('checklist_shared_link', args=[link.token])

    def test_owner_creates_and_deletes_a_link(self):
        self.client.force_login(self.owner)
        self.client.post(reverse('checklist_link_add', args=[self.checklist.id]),
                         {'permission_type': 'runner', 'expires_in': '7d'})
        link = self.checklist.share_links.get()
        self.assertAlmostEqual(link.expires_at, timezone.now() + timedelta(days=7), delta=timedelta(minutes=1))
        self.assertContains(self.client.get(reverse('checklist_share', args=[self.checklist.id])), self.url(link))
        self.client.post(reverse('checklist_link_delete', args=[link.id]))
        self.assertFalse(self.checklist.share_links.exists())

    def test_only_the_owner_manages_links(self):
        link = self.link('viewer')
        ChecklistPermission.objects.create(checklist=self.checklist, user=self.guest, permission_type='editor')
        self.client.force_login(self.guest)
        data = {'permission_type': 'editor', 'expires_in': 'never'}
        self.assertEqual(self.client.post(reverse('checklist_link_add', args=[self.checklist.id]), data).status_code, 403)
        self.assertEqual(self.client.post(reverse('checklist_link_delete', args=[link.id])).status_code, 403)
        self.assertEqual(self.checklist.share_links.count(), 1)

    def test_link_gives_its_role_and_never_lowers_it(self):
        self.client.force_login(self.guest)
        for role, expected in (('viewer', 'viewer'), ('editor', 'editor'), ('runner', 'editor')):
            self.assertRedirects(self.client.get(self.url(self.link(role))),
                                 reverse('checklist_detail', args=[self.checklist.id]))
            self.assertEqual(self.checklist.get_user_permission(self.guest), expected)

    def test_guest_signs_in_and_comes_back(self):
        caches['ratelimit'].clear()
        link = self.link('runner')
        self.assertRedirects(self.client.get(self.url(link)), f"{reverse('login')}?next={self.url(link)}")
        self.client.post(reverse('login'), {'username': 'guest', 'password': 'S3cure-pass-123'}, follow=True)
        self.assertTrue(self.checklist.can_run(self.guest))

    def test_expired_and_deleted_links_give_nothing(self):
        self.client.force_login(self.guest)
        expired, deleted = self.link('editor', expires_at=timezone.now() - timedelta(minutes=1)), self.link('editor')
        deleted.delete()
        for link in (expired, deleted):
            self.assertTemplateUsed(self.client.get(self.url(link)), 'shared_link_expired.html')
        self.assertIsNone(self.checklist.get_user_permission(self.guest))

    def test_owner_gets_no_permission(self):
        self.client.force_login(self.owner)
        self.client.get(self.url(self.link('viewer')))
        self.assertFalse(self.checklist.permissions.exists())


class ChecklistMoveTests(TestCase):
    """Issues #30 and #32."""

    def setUp(self):
        self.owner = make_user('owner')
        self.checklist = make_checklist(self.owner, sections=(('A', ('a1', 'a2')), ('B', ('b1',)), ('C', ())))
        self.a, self.b, self.c = self.checklist.sections.all()
        self.client.force_login(self.owner)

    def move(self, kind, obj, **data):
        return self.client.post(reverse(f'checklist_{kind}_move', args=[obj.id]), data)

    def texts(self, section):
        return list(section.items.values_list('description', flat=True))

    def test_moves_headers_and_sections(self):
        for kind, related in (('header', self.checklist.header_fields), ('section', self.checklist.sections)):
            with self.subTest(kind):
                ids = list(related.values_list('id', flat=True))
                self.assertRedirects(self.move(kind, related.last(), position=0),
                                     reverse('checklist_edit', args=[self.checklist.id]))
                self.assertEqual(list(related.values_list('id', flat=True)), ids[-1:] + ids[:-1])

    def test_moves_an_item_to_another_section(self):
        item = self.a.items.first()
        self.move('item', item, section=self.b.id, position=1)
        self.assertEqual((self.texts(self.a), self.texts(self.b)), (['a2'], ['b1', 'a1']))
        self.move('item', item, section=self.c.id, position=0)
        self.assertEqual((self.texts(self.b), self.texts(self.c)), (['b1'], ['a1']))

    def test_moving_an_item_keeps_the_runs(self):
        run = svc.start_run(self.checklist, self.owner, 'R')
        self.move('item', self.a.items.first(), section=self.b.id, position=0)
        self.assertEqual(list(run.items.values_list('number', 'description')),
                         [('1.1', 'a1'), ('1.2', 'a2'), ('2.1', 'b1')])

    def test_rejects_a_section_of_another_checklist_and_bad_numbers(self):
        item = self.a.items.first()
        foreign = make_checklist(self.owner).sections.first()
        for data, status in (({'section': foreign.id, 'position': 0}, 404), ({'position': 0}, 400),
                             ({'section': 'x', 'position': 0}, 400), ({'section': self.b.id}, 400)):
            with self.subTest(data):
                self.assertEqual(self.move('item', item, **data).status_code, status)
        self.assertEqual(self.texts(self.a), ['a1', 'a2'])

    def test_only_editors_move(self):
        viewer = make_user('viewer')
        ChecklistPermission.objects.create(checklist=self.checklist, user=viewer, permission_type='viewer')
        self.client.force_login(viewer)
        self.assertEqual(self.move('item', self.a.items.first(), section=self.b.id, position=0).status_code, 403)
        self.assertEqual(self.move('section', self.c, position=0).status_code, 403)
        self.assertEqual(self.move('header', self.checklist.header_fields.last(), position=0).status_code, 403)


class EmailVerificationGateTests(TestCase):
    def test_anonymous_dashboard_redirects_to_login(self):
        dashboard_url = reverse('dashboard')
        response = self.client.get(dashboard_url)
        self.assertRedirects(response, f"{reverse('login')}?next={dashboard_url}")

    def test_unverified_user_is_redirected(self):
        self.client.force_login(make_user('pending', verified=False))
        response = self.client.get(reverse('dashboard'))
        self.assertRedirects(response, reverse('verify_email_sent'), fetch_redirect_response=False)

    def test_verified_user_reaches_dashboard(self):
        self.client.force_login(make_user('ok'))
        self.assertEqual(self.client.get(reverse('dashboard')).status_code, 200)


class DashboardChecklistTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user('dashboard-user')
        cls.other = make_user('other-owner')

    def setUp(self):
        self.client.force_login(self.user)
        self.dashboard_url = reverse('dashboard')

    def test_dashboard_lists_only_owned_and_directly_shared_checklists(self):
        own = Checklist.objects.create(owner=self.user, title='Own checklist')
        own_template = Checklist.objects.create(
            owner=self.user, title='Own template', is_template=True,
        )
        for recipient in (self.other, make_user('additional-recipient')):
            ChecklistPermission.objects.create(checklist=own, user=recipient, permission_type='viewer')

        shared = [
            Checklist.objects.create(owner=self.other, title=f'Shared with {role}')
            for role in ('editor', 'runner', 'viewer')
        ]
        for checklist, role in zip(shared, ('editor', 'runner', 'viewer')):
            ChecklistPermission.objects.create(checklist=checklist, user=self.user, permission_type=role)

        hidden = [
            Checklist.objects.create(owner=self.other, title='Someone else’s private checklist'),
            Checklist.objects.create(owner=self.other, title='Gallery-only template', is_template=True),
        ]
        response = self.client.get(self.dashboard_url)
        self.assertCountEqual(response.context['recent_checklists'], [own, own_template, *shared])
        for checklist in [own, own_template, *shared]:
            self.assertContains(response, f'href="{reverse("checklist_detail", args=[checklist.pk])}"')
            self.assertContains(response, checklist.title)
        for checklist in hidden:
            self.assertNotContains(response, f'href="{reverse("checklist_detail", args=[checklist.pk])}"')
            self.assertNotContains(response, checklist.title)

        ChecklistPermission.objects.filter(checklist=shared[0], user=self.user).delete()
        response = self.client.get(self.dashboard_url)
        self.assertNotContains(response, shared[0].title)
        self.assertNotContains(response, f'href="{reverse("checklist_detail", args=[shared[0].pk])}"')

    def test_dashboard_filters_before_ordering_and_limiting_recent_checklists(self):
        now = timezone.now()
        owned = [
            Checklist.objects.create(owner=self.user, title=f'Owned {number}')
            for number in range(20)
        ]
        for days_ago, checklist in enumerate(reversed(owned)):
            Checklist.objects.filter(pk=checklist.pk).update(updated_at=now - timedelta(days=days_ago))
        shared = Checklist.objects.create(owner=self.other, title='Shared')
        ChecklistPermission.objects.create(checklist=shared, user=self.user, permission_type='viewer')
        Checklist.objects.filter(pk=shared.pk).update(updated_at=now)
        Checklist.objects.create(owner=self.other, title='More recent private checklist')

        response = self.client.get(self.dashboard_url)
        self.assertEqual(list(response.context['recent_checklists']), [shared, *reversed(owned[1:])])

    def test_empty_panel_keeps_its_actions_and_supports_both_languages(self):
        for language, heading, message in (
            ('en', 'Recent Checklists', 'No recent checklists.'),
            ('es', 'Checklists recientes', 'No hay checklists recientes.'),
        ):
            with self.subTest(language=language):
                self.client.post(reverse('change_language'), {'language': language})
                response = self.client.get(self.dashboard_url)
                self.assertContains(response, heading)
                self.assertContains(response, message)
                self.assertRegex(
                    response.content.decode(),
                    rf'id="recent-checklists-title">\s*<i[^>]*></i>\s*{heading}\s*'
                    r'<span class="section-count-badge">0</span>',
                )
                self.assertContains(response, f'href="{reverse("checklist_create")}"')
                self.assertContains(response, f'href="{reverse("checklist_list")}"')
                self.assertNotContains(response, 'id="checklistsContainer"')


class LanguageTests(TestCase):
    """Regression for issue #74: the language must not change on its own."""

    def setUp(self):
        self.url = reverse('login')

    def choose(self, language, **extra):
        return self.client.post(reverse('change_language'), {'language': language, **extra})

    def assertLanguage(self, language):
        self.assertContains(self.client.get(self.url), f'<html lang="{language}"')

    def test_spanish_is_the_default(self):
        self.assertLanguage('es')

    def test_memory_of_another_worker_is_ignored(self):
        self.choose('en')
        self.assertLanguage('en')
        with stale_worker_memory():
            self.choose('es')
        self.assertLanguage('es')

    def test_logout_is_not_undone_by_another_worker(self):
        self.client.force_login(make_user('pilot'))
        self.client.get(reverse('dashboard'))
        old_cookie = self.client.cookies['sessionid'].value
        with stale_worker_memory():
            self.client.post(reverse('logout'))
        self.client.cookies['sessionid'] = old_cookie
        self.assertEqual(self.client.get(reverse('dashboard')).status_code, 302)

    def test_language_survives_logout(self):
        self.client.force_login(make_user('pilot'))
        self.choose('en')
        self.client.post(reverse('logout'))
        self.assertLanguage('en')

    def test_opening_the_change_url_keeps_the_language(self):
        self.choose('en')
        self.client.get(reverse('change_language'))
        self.assertLanguage('en')

    def test_unknown_languages_are_ignored(self):
        self.choose('en')
        self.choose('xx')
        self.assertLanguage('en')
        self.client.cookies.clear()
        self.client.cookies['django_language'] = 'xx'
        self.assertLanguage('es')

    def test_returns_to_the_same_page_with_its_query(self):
        response = self.choose('en', next='/checklists/templates/?q=SID')
        self.assertRedirects(response, '/checklists/templates/?q=SID', fetch_redirect_response=False)

    def test_does_not_redirect_to_other_sites(self):
        response = self.choose('en', next='https://evil.example.com/')
        self.assertRedirects(response, '/', fetch_redirect_response=False)

    def test_verification_email_uses_the_cookie_language(self):
        self.client.force_login(make_user('pilot', verified=False))
        self.client.cookies['django_language'] = 'en'
        self.client.post(reverse('verify_email_resend'))
        self.assertEqual(mail.outbox[0].subject, 'Verify your email address — DragTask')


class LoginTests(TestCase):
    def setUp(self):
        self.user = make_user('pilot')

    def _login(self, **extra):
        data = {'username': 'pilot', 'password': 'S3cure-pass-123', **extra}
        return self.client.post(reverse('login'), data)

    def test_remember_me_unchecked_uses_browser_session(self):
        self._login()
        self.assertTrue(self.client.session.get_expire_at_browser_close())

    def test_remember_me_checked_keeps_session(self):
        self._login(remember='on')
        self.assertFalse(self.client.session.get_expire_at_browser_close())

    def test_open_redirect_is_blocked(self):
        self.client.get(reverse('login'), {'next': 'https://evil.example.com/'})
        response = self._login()
        self.assertRedirects(response, reverse('dashboard'), fetch_redirect_response=False)

    def test_login_page_has_no_dead_links(self):
        html = self.client.get(reverse('login')).content.decode()
        card = html[html.index('class="login-card"'):html.index('</section>')]
        self.assertIn(reverse('password_reset'), card)
        self.assertNotIn('href="#"', card)
        self.assertNotIn('social-login', html)


class RateLimitTests(TestCase):
    """Counters must live in the shared 'ratelimit' cache, not per-process LocMemCache."""

    def setUp(self):
        caches['ratelimit'].clear()

    def tearDown(self):
        caches['ratelimit'].clear()

    def test_ratelimit_cache_is_shared(self):
        backend = caches['ratelimit'].__class__.__name__
        self.assertNotEqual(backend, 'LocMemCache')

    def test_login_is_blocked_after_limit(self):
        url = reverse('login')
        codes = [self.client.post(url, {'username': 'x', 'password': 'y'}).status_code for _ in range(11)]
        self.assertNotIn(403, codes[:10])
        self.assertEqual(codes[10], 403)


class PasswordResetTests(TestCase):
    def setUp(self):
        caches['ratelimit'].clear()
        self.user = make_user('pilot')

    def test_full_reset_flow(self):
        response = self.client.post(reverse('password_reset'), {'email': 'pilot@example.com'})
        self.assertRedirects(response, reverse('password_reset_done'))
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ['pilot@example.com'])
        self.assertEqual(len(message.alternatives), 1)  # HTML part
        link = re.search(r'https?://\S+/password-reset/\S+/\S+/', message.body).group(0)
        path = link.split('://', 1)[1].split('/', 1)[1]
        confirm = self.client.get('/' + path, follow=True)
        self.assertEqual(confirm.status_code, 200)
        self.assertTrue(confirm.context['validlink'])
        set_url = confirm.redirect_chain[-1][0]
        done = self.client.post(set_url, {'new_password1': 'Brand-new-pass-456',
                                          'new_password2': 'Brand-new-pass-456'})
        self.assertRedirects(done, reverse('password_reset_complete'))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('Brand-new-pass-456'))

    def test_unknown_email_sends_nothing_but_looks_the_same(self):
        response = self.client.post(reverse('password_reset'), {'email': 'nobody@example.com'})
        self.assertRedirects(response, reverse('password_reset_done'))
        self.assertEqual(len(mail.outbox), 0)

    def test_spanish_email_by_default(self):
        self.client.post(reverse('password_reset'), {'email': 'pilot@example.com'})
        self.assertIn('Restablece', mail.outbox[0].subject)


class SecurityHeaderTests(TestCase):
    """The CSP uses a per-request nonce instead of 'unsafe-inline' for scripts."""

    PAGES = ['home', 'login', 'register', 'password_reset']

    def test_csp_has_nonce_and_no_unsafe_inline_scripts(self):
        response = self.client.get(reverse('home'))
        csp = response['Content-Security-Policy']
        script_src = re.search(r"script-src ([^;]+);", csp).group(1)
        self.assertNotIn("'unsafe-inline'", script_src)
        self.assertRegex(script_src, r"'nonce-[\w-]+'")

    def test_every_inline_script_carries_the_response_nonce(self):
        user = make_user('pilot')
        form = GForm.objects.create(title='F', user=user)
        GQuestion.objects.create(form=form, text='Q', question_type='pass_fail')
        checklist = make_checklist(user)
        run = svc.start_run(checklist, user, 'Run A', {})
        self.client.force_login(user)
        urls = [reverse('checklist_list'), reverse('checklist_templates'),
                reverse('checklist_detail', args=[checklist.id]),
                reverse('checklist_edit', args=[checklist.id]),
                reverse('checklist_run_start', args=[checklist.id]),
                reverse('checklist_run_detail', args=[run.id]),
                reverse('checklist_share', args=[checklist.id]),
                reverse('dashboard'), reverse('todo_lists'), reverse('gform_list'),
                reverse('gform_edit', args=[form.id]), reverse('gform_respond', args=[form.id]),
                reverse('gform_question_bank'), reverse('settings'),
                reverse('gform_share_form', args=[form.id])]
        self.client.logout()
        urls += [reverse(name) for name in self.PAGES]
        self.client.force_login(user)
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                nonce = re.search(r"'nonce-([\w-]+)'", response['Content-Security-Policy']).group(1)
                html = response.content.decode()
                for tag in re.findall(r'<script\b[^>]*>', html):
                    if 'src=' not in tag:
                        self.assertIn(f'nonce="{nonce}"', tag)
                self.assertIsNone(re.search(r'\son[a-z]+\s*=\s*"', html), 'inline event handler found')

    def test_csrf_cookie_is_readable_by_js(self):
        # AJAX code reads it with getCookie('csrftoken').
        response = self.client.get(reverse('login'))
        cookie = response.cookies.get('csrftoken')
        self.assertIsNotNone(cookie)
        self.assertFalse(cookie['httponly'])


class ExcelExportTests(TestCase):
    def setUp(self):
        self.owner = make_user('owner')
        self.form = GForm.objects.create(title='F', user=self.owner, is_published=True)
        q = GQuestion.objects.create(form=self.form, text='Q', question_type='pass_fail')
        self.response = GResponse.objects.create(form=self.form, respondent=self.owner)
        GAnswer.objects.create(response=self.response, question=q, text_answer='pass')

    def test_owner_downloads_xlsx(self):
        self.client.force_login(self.owner)
        r = self.client.get(reverse('export_response_to_excel', args=[self.response.id]))
        self.assertEqual(r.status_code, 200)
        self.assertIn('spreadsheetml', r['Content-Type'])

    def test_stranger_cannot_download(self):
        self.client.force_login(make_user('stranger'))
        r = self.client.get(reverse('export_response_to_excel', args=[self.response.id]))
        self.assertNotEqual(r.status_code, 200)


class MigrationTests(TestCase):
    def test_no_missing_migrations(self):
        out = io.StringIO()
        try:
            call_command('makemigrations', '--check', '--dry-run', stdout=out, stderr=out)
        except SystemExit:
            self.fail(f'Missing migrations:\n{out.getvalue()}')


class HealthzTests(TestCase):
    def test_reports_revision_and_db(self):
        response = self.client.get(reverse('healthz'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['db'], 'ok')
        self.assertIn('revision', response.json())
        self.assertEqual(response['Cache-Control'], 'no-store')



class ChecklistServiceTests(TestCase):
    def setUp(self):
        self.owner = make_user('owner')
        self.other = make_user('other')

    def test_create_adds_default_header_fields(self):
        checklist = svc.create_checklist(self.owner, 'X')
        self.assertEqual(
            [h.label for h in checklist.header_fields.all()],
            ['Procedure Name', 'Airport', 'Minima Lines'],
        )

    def test_copy_is_deep_and_independent(self):
        master = make_checklist(self.owner, template=True)
        master.allow_partial = True
        copy = svc.copy_checklist(master, self.other)
        self.assertTrue(copy.allow_partial)
        self.assertEqual(copy.owner, self.other)
        self.assertFalse(copy.is_template)
        self.assertEqual(copy.source_template, master)
        self.assertEqual(copy.header_fields.count(), 3)
        self.assertEqual(ChecklistItem.objects.filter(section__checklist=copy).count(), 2)
        ChecklistItem.objects.filter(section__checklist=copy).update(description='changed')
        self.assertFalse(ChecklistItem.objects.filter(section__checklist=master, description='changed').exists())
        # a copy of a copy still points at the original master
        self.assertEqual(svc.copy_checklist(copy, self.owner).source_template, master)

    def test_start_run_sequences_and_snapshots(self):
        checklist = make_checklist(self.owner, sections=(('A', ('a1', 'a2')), ('B', ('b1',))))
        field = checklist.header_fields.first()
        run1 = svc.start_run(checklist, self.owner, 'First', {field.id: 'LOW-RNAV'})
        run2 = svc.start_run(checklist, self.owner, 'Second', {})
        self.assertEqual((run1.sequence, run2.sequence), (1, 2))
        self.assertEqual([i.number for i in run1.items.all()], ['1.1', '1.2', '2.1'])
        self.assertEqual(run1.header_values.first().value, 'LOW-RNAV')
        ChecklistItem.objects.filter(description='a1').update(description='edited')
        ChecklistItem.objects.filter(description='a2').delete()
        self.assertEqual(run1.items.count(), 3)
        self.assertTrue(run1.items.filter(description='a1').exists())

    def test_start_run_on_empty_checklist_fails(self):
        with self.assertRaises(ValueError):
            svc.start_run(svc.create_checklist(self.owner, 'Empty'), self.owner, 'x', {})

    def test_save_results_ignores_foreign_ids_and_bad_values(self):
        checklist = make_checklist(self.owner)
        run = svc.start_run(checklist, self.owner, 'r', {})
        other_run = svc.start_run(checklist, self.owner, 'r2', {})
        mine = run.items.first()
        theirs = other_run.items.first()
        svc.save_run_results(run, {mine.id: ('bogus', 'x' * 5000), theirs.id: ('pass', 'hack')})
        mine.refresh_from_db(); theirs.refresh_from_db()
        self.assertEqual(mine.result, '')
        self.assertEqual(len(mine.remarks), svc.MAX_REMARKS)
        self.assertEqual(theirs.result, '')

    def test_complete_requires_all_answered(self):
        run = svc.start_run(make_checklist(self.owner), self.owner, 'r', {})
        with self.assertRaises(ValueError):
            svc.complete_run(run)
        svc.save_run_results(run, {i.id: ('fail', ' ') for i in run.items.all()})
        with self.assertRaises(ValueError):  # Fail needs a remark
            svc.complete_run(run)
        svc.save_run_results(run, {i.id: ('pass', '') for i in run.items.all()})
        svc.complete_run(run)
        run.refresh_from_db()
        self.assertEqual(run.status, 'completed')
        self.assertIsNotNone(run.completed_at)
        self.assertEqual(run.summary()['pass'], 2)

    def test_move_puts_the_row_at_the_position(self):
        checklist = make_checklist(self.owner, sections=(('A', ('1', '2', '3')),))
        items = checklist.sections.get().items
        for text, position, expected in (('3', 0, '312'), ('3', 1, '132'), ('1', 99, '321'), ('1', -5, '132')):
            with self.subTest(text=text, position=position):
                svc.move(items.get(description=text), position)
                self.assertEqual(''.join(items.values_list('description', flat=True)), expected)


class ChecklistPermissionTests(TestCase):
    def setUp(self):
        self.owner = make_user('owner')
        self.stranger = make_user('stranger')
        self.checklist = make_checklist(self.owner)
        self.run = svc.start_run(self.checklist, self.owner, 'r', {})

    def get(self, user, name, *args):
        self.client.force_login(user)
        return self.client.get(reverse(name, args=args))

    def post(self, user, name, *args, data=None):
        self.client.force_login(user)
        return self.client.post(reverse(name, args=args), data or {})

    def test_stranger_is_blocked_from_private_checklist(self):
        for name, arg in (('checklist_detail', self.checklist.id), ('checklist_edit', self.checklist.id),
                          ('checklist_run_detail', self.run.id), ('checklist_run_export', self.run.id),
                          ('checklist_run_start', self.checklist.id), ('checklist_share', self.checklist.id)):
            with self.subTest(name=name):
                self.assertEqual(self.get(self.stranger, name, arg).status_code, 403)

    def test_template_is_previewable_and_copyable_but_runs_stay_private(self):
        self.checklist.is_template = True
        self.checklist.save()
        self.assertEqual(self.get(self.stranger, 'checklist_detail', self.checklist.id).status_code, 200)
        self.assertEqual(self.get(self.stranger, 'checklist_run_detail', self.run.id).status_code, 403)
        self.assertEqual(self.get(self.stranger, 'checklist_edit', self.checklist.id).status_code, 403)
        response = self.post(self.stranger, 'checklist_use_template', self.checklist.id)
        copy = Checklist.objects.get(owner=self.stranger)
        self.assertRedirects(response, reverse('checklist_edit', args=[copy.id]))
        self.assertEqual(copy.source_template, self.checklist)
        self.assertIn(self.checklist.title, self.get(self.stranger, 'checklist_templates').content.decode())

    def test_private_checklist_cannot_be_copied_by_stranger(self):
        self.assertEqual(self.post(self.stranger, 'checklist_use_template', self.checklist.id).status_code, 403)

    def test_runner_runs_but_cannot_edit(self):
        ChecklistPermission.objects.create(checklist=self.checklist, user=self.stranger, permission_type='runner')
        self.assertEqual(self.get(self.stranger, 'checklist_edit', self.checklist.id).status_code, 403)
        response = self.post(self.stranger, 'checklist_run_start', self.checklist.id, data={'name': 'mine'})
        new_run = ChecklistRun.objects.get(name='mine')
        self.assertRedirects(response, reverse('checklist_run_detail', args=[new_run.id]))
        self.assertEqual(self.post(self.stranger, 'checklist_item_delete',
                                   ChecklistItem.objects.first().id).status_code, 403)

    def test_viewer_cannot_start_run(self):
        ChecklistPermission.objects.create(checklist=self.checklist, user=self.stranger, permission_type='viewer')
        self.assertEqual(self.get(self.stranger, 'checklist_detail', self.checklist.id).status_code, 200)
        self.assertEqual(self.get(self.stranger, 'checklist_run_start', self.checklist.id).status_code, 403)

    def test_only_owner_toggles_shares_deletes(self):
        ChecklistPermission.objects.create(checklist=self.checklist, user=self.stranger, permission_type='editor')
        for name in ('checklist_toggle_template', 'checklist_delete', 'checklist_share_add'):
            with self.subTest(name=name):
                self.assertEqual(self.post(self.stranger, name, self.checklist.id).status_code, 403)
        self.checklist.refresh_from_db()
        self.assertFalse(self.checklist.is_template)
        self.post(self.owner, 'checklist_toggle_template', self.checklist.id)
        self.checklist.refresh_from_db()
        self.assertTrue(self.checklist.is_template)

    def test_share_by_email_and_listing(self):
        self.post(self.owner, 'checklist_share_add', self.checklist.id,
                  data={'user_email': self.stranger.email, 'permission_type': 'runner'})
        self.assertEqual(self.checklist.permissions.get().permission_type, 'runner')
        self.assertIn(self.checklist.title, self.get(self.stranger, 'checklist_list').content.decode())
        self.post(self.owner, 'checklist_share_add', self.checklist.id,
                  data={'user_email': 'nobody@example.com', 'permission_type': 'runner'})
        self.assertEqual(self.checklist.permissions.count(), 1)

    def test_editing_requires_post(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse('checklist_section_add', args=[self.checklist.id])).status_code, 405)


class ChecklistRunViewTests(TestCase):
    def setUp(self):
        self.owner = make_user('owner')
        self.checklist = make_checklist(self.owner)
        self.run = svc.start_run(self.checklist, self.owner, 'SKBO', {})
        self.client.force_login(self.owner)
        self.set_language('en')
        self.url = reverse('checklist_run_detail', args=[self.run.id])

    def set_language(self, code):
        session = self.client.session
        session['language'] = code
        session.save()

    def payload(self, result='pass', action='save'):
        data = {'action': action}
        for item in self.run.items.all():
            data[f'result_{item.id}'] = result
            data[f'remarks_{item.id}'] = f'note {item.number}'
        return data

    def test_save_stores_results_and_remarks(self):
        self.client.post(self.url, self.payload('fail'))
        item = self.run.items.first()
        self.assertEqual((item.result, item.remarks), ('fail', 'note 1.1'))
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'in_progress')

    def test_save_changes_only_what_was_sent(self):
        """Two people can fill in the same run (issue #67)."""
        first, second = self.run.items.all()
        self.client.post(self.url, {f'result_{first.id}': 'pass', f'remarks_{second.id}': 'theirs'})
        self.client.post(self.url, {f'remarks_{first.id}': 'mine'})
        self.assertEqual(
            list(self.run.items.values_list('result', 'remarks')), [('pass', 'mine'), ('', 'theirs')]
        )

    def test_remarks_with_line_breaks_are_not_cut(self):
        item = self.run.items.first()
        text = 'x\n' * (svc.MAX_REMARKS // 2)
        self.client.post(self.url, {f'remarks_{item.id}': text.replace('\n', '\r\n')})
        item.refresh_from_db()
        self.assertEqual(item.remarks, text)

    def test_rename_run(self):
        """Issue #70: anyone who can fill in the run, until it is completed."""
        for role, status, saved in (('runner', 302, True), ('viewer', 403, False)):
            with self.subTest(role=role):
                user = make_user(role)
                ChecklistPermission.objects.create(checklist=self.checklist, user=user, permission_type=role)
                self.client.force_login(user)
                self.assertEqual(self.client.post(self.url, {'name': f' {role} '}).status_code, status)
                self.run.refresh_from_db()
                self.assertEqual(self.run.name == role, saved)

    def test_empty_name_is_refused_but_the_answers_are_kept(self):
        self.client.post(self.url, {**self.payload(action='complete'), 'name': '  '})
        self.run.refresh_from_db()
        self.assertEqual((self.run.name, self.run.status), ('SKBO', 'in_progress'))
        self.assertEqual(self.run.summary()['pass'], 2)

    def test_header_values_come_before_the_first_section(self):
        """Issue #34: a <thead> is drawn first wherever it is in the table."""
        html = self.client.get(self.url).content.decode()
        self.assertNotIn('<thead', html)
        self.assertLess(html.index('Procedure Name'), html.index('1. Criteria'))
        self.assertLess(html.index('1. Criteria'), html.index('scope="col"'))

    def test_complete_with_pending_items_is_refused(self):
        data = self.payload(action='complete')
        data.pop(f'result_{self.run.items.first().id}')
        response = self.client.post(self.url, data, follow=True)
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'in_progress')
        self.assertContains(response, 'Every question needs a result')

    def test_partial_and_fail_need_a_remark_to_complete(self):
        """Issue #69. The answers are saved anyway."""
        Checklist.objects.filter(pk=self.checklist.pk).update(allow_partial=True)
        first, second = self.run.items.all()
        for result in ('partial', 'fail'):
            with self.subTest(result=result):
                response = self.client.post(self.url, {
                    'action': 'complete', f'result_{first.id}': 'pass', f'result_{second.id}': result,
                }, follow=True)
                self.assertContains(response, 'need a remark. Missing in: 1.2<')
                self.assertEqual(list(self.run.items.values_list('result', flat=True)), ['pass', result])
        self.client.post(self.url, {'action': 'complete', f'remarks_{second.id}': 'why'})
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'completed')

    def test_partially_pass_is_a_setting_of_the_checklist(self):
        """Issue #33: off by default, and a run that already uses it keeps it."""
        item = self.run.items.first()
        partial = {f'result_{item.id}': 'partial', f'remarks_{item.id}': 'half'}
        self.assertNotContains(self.client.get(self.url), 'value="partial"')
        self.assertContains(self.client.post(self.url, partial, follow=True), 'no longer allows Partially Pass')
        item.refresh_from_db()
        self.assertEqual((item.result, item.remarks), ('', 'half'))

        edit = reverse('checklist_edit', args=[self.checklist.id])
        self.client.post(edit, {'title': 'IFP', 'allow_partial': 'on'})
        self.client.post(self.url, partial)
        self.client.post(edit, {'title': 'IFP'})
        self.checklist.refresh_from_db()
        self.assertFalse(self.checklist.allow_partial)
        self.assertContains(self.client.get(self.url), 'value="partial"')
        self.assertEqual(self.run.summary()['partial'], 1)
        self.assertEqual(self.run.summary()['pending'], 1)

    def test_partially_pass_in_excel(self):
        import openpyxl
        self.run.items.update(result='partial')
        response = self.client.get(reverse('checklist_run_export', args=[self.run.id]))
        ws = openpyxl.load_workbook(io.BytesIO(response.content)).active
        cells = [c.value for row in ws.iter_rows() for c in row if c.value is not None]
        self.assertEqual(cells.count('Partially Pass'), 2)
        self.assertIn('Result', cells)
        self.assertIn('Pass: 0  Partially Pass: 2  Fail: 0  N/A: 0  Pending: 0', cells)

    def test_complete_then_locked_until_reopened(self):
        self.client.post(self.url, self.payload(action='complete'))
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'completed')
        self.assertEqual(self.client.post(self.url, self.payload('fail')).status_code, 403)
        self.assertEqual(self.run.items.first().result, 'pass')
        self.client.post(reverse('checklist_run_reopen', args=[self.run.id]))
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'in_progress')

    def test_run_page_lists_in_sequence_on_detail(self):
        svc.start_run(self.checklist, self.owner, 'Second', {})
        html = self.client.get(reverse('checklist_detail', args=[self.checklist.id])).content.decode()
        self.assertLess(html.index('#2 Second'), html.index('#1 SKBO'))

    def test_excel_export(self):
        import openpyxl
        self.client.post(self.url, self.payload())
        response = self.client.get(reverse('checklist_run_export', args=[self.run.id]))
        self.assertEqual(response.status_code, 200)
        self.assertIn('spreadsheetml', response['Content-Type'])
        ws = openpyxl.load_workbook(io.BytesIO(response.content)).active
        cells = [c.value for row in ws.iter_rows() for c in row if c.value is not None]
        self.assertIn('IFP', cells)
        self.assertIn('1. Criteria', cells)
        self.assertIn('Pass', cells)
        self.assertIn('Item one', cells)

    def test_excel_export_denied_for_stranger(self):
        self.client.force_login(make_user('stranger'))
        self.assertEqual(self.client.get(reverse('checklist_run_export', args=[self.run.id])).status_code, 403)

    def test_spanish_ui_is_translated(self):
        self.set_language('es')
        html = self.client.get(reverse('checklist_list')).content.decode()
        self.assertIn('Mis checklists', html)
        self.assertIn('Aprobado', self.client.get(self.url).content.decode())


class SeedChecklistTemplatesTests(TestCase):
    def test_seed_is_idempotent(self):
        owner = make_user('curator')
        out = io.StringIO()
        call_command('seed_checklist_templates', owner='curator', stdout=out)
        call_command('seed_checklist_templates', owner='curator', stdout=out)
        templates = Checklist.objects.filter(is_template=True)
        self.assertEqual(templates.count(), 1)
        self.assertEqual(ChecklistItem.objects.filter(section__checklist=templates.get()).count(), 8)
        self.assertEqual(templates.get().owner, owner)


class GFormViewTests(TestCase):
    def setUp(self):
        self.owner = make_user('formowner')
        self.client.force_login(self.owner)
        self.form = GForm.objects.create(
            user=self.owner, title='ICAO Annex 4', description='x', is_published=False,
        )
        self.url = reverse('gform_view', args=[self.form.id])

    def test_empty_draft_renders_for_owner(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_every_question_type_renders_its_input(self):
        from .models import GOption
        q = {}
        for pos, (qtype, _label) in enumerate(GQuestion.QUESTION_TYPES):
            q[qtype] = GQuestion.objects.create(
                form=self.form, text=f'Q {qtype}', question_type=qtype, position=pos,
            )
        for qtype in ('multiple_choice', 'checkbox', 'dropdown'):
            GOption.objects.create(question=q[qtype], text=f'{qtype} option', position=0)
        html = self.client.get(self.url).content.decode()
        self.assertIn(f'type="radio" name="question_{q["multiple_choice"].id}"', html)
        self.assertIn(f'type="checkbox" name="question_{q["checkbox"].id}"', html)
        self.assertIn(f'<select class="form-select" id="question_{q["dropdown"].id}"', html)
        for i in range(1, 6):
            self.assertIn(f'id="scale_{q["linear_scale"].id}_{i}"', html)
        self.assertIn(f'type="date" class="form-control" id="question_{q["date"].id}"', html)
        self.assertIn(f'type="time" class="form-control" id="question_{q["time"].id}"', html)
        self.assertIn(f'id="pf_pass_{q["pass_fail"].id}"', html)


class TemplateSyntaxTests(TestCase):
    def test_all_app_templates_compile(self):
        from pathlib import Path

        from django.template.loader import get_template
        root = Path(__file__).resolve().parent / 'templates'
        names = sorted(p.relative_to(root).as_posix() for p in root.rglob('*.html'))
        self.assertGreater(len(names), 40)
        for name in names:
            with self.subTest(template=name):
                get_template(name)
