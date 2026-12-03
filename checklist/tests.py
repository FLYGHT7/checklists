import io
import re
from datetime import timedelta

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import caches
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .forms import GQuestionForm
from .models import (
    BankQuestion, FormPermission, FormShareLink, GAnswer, GForm, GQuestion, GResponse,
)


def make_user(username, verified=True, password='S3cure-pass-123', **extra):
    user = User.objects.create_user(
        username=username, email=f'{username}@example.com', password=password, **extra
    )
    profile = user.userprofile  # created by post_save signal
    profile.email_verified = verified
    profile.save()
    return user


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


class EmailVerificationGateTests(TestCase):
    def test_unverified_user_is_redirected(self):
        self.client.force_login(make_user('pending', verified=False))
        response = self.client.get(reverse('dashboard'))
        self.assertRedirects(response, reverse('verify_email_sent'), fetch_redirect_response=False)

    def test_verified_user_reaches_dashboard(self):
        self.client.force_login(make_user('ok'))
        self.assertEqual(self.client.get(reverse('dashboard')).status_code, 200)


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
        self.client.force_login(user)
        urls = [reverse('dashboard'), reverse('todo_lists'), reverse('gform_list'),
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
