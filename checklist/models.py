import logging
from django.db import models
from django.contrib.auth.models import User
from django.utils.timezone import now
from django.utils import timezone
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.core.exceptions import ValidationError
import os
import uuid
import hashlib
from datetime import datetime, timedelta

_ALLOWED_IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}
_ALLOWED_VIDEO_EXTENSIONS = {'.mp4', '.webm', '.ogg', '.mov'}
_MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024    # 5 MB
_MAX_VIDEO_SIZE_BYTES = 50 * 1024 * 1024   # 50 MB


def validate_image_extension(file):
    ext = os.path.splitext(file.name)[1].lower()
    if ext not in _ALLOWED_IMAGE_EXTENSIONS:
        raise ValidationError(f"Only {', '.join(_ALLOWED_IMAGE_EXTENSIONS)} images are allowed.")


def validate_image_size(file):
    if file.size > _MAX_IMAGE_SIZE_BYTES:
        raise ValidationError("Image must be under 5 MB.")


def validate_video_extension(file):
    ext = os.path.splitext(file.name)[1].lower()
    if ext not in _ALLOWED_VIDEO_EXTENSIONS:
        raise ValidationError(f"Only {', '.join(_ALLOWED_VIDEO_EXTENSIONS)} videos are allowed.")


def validate_video_size(file):
    if file.size > _MAX_VIDEO_SIZE_BYTES:
        raise ValidationError("Video must be under 50 MB.")

# Models todo_list
class TodoList(models.Model):
  name = models.CharField(max_length=255)
  user = models.ForeignKey(User, on_delete=models.CASCADE)
  created_at = models.DateTimeField(default=now)

  def __str__(self):
      return self.name

# Models task
class Task(models.Model):
  STATUS_CHOICES = (
      ('todo', 'To Do'),
      ('progress', 'In Progress'),
      ('done', 'Completed'),
  )
  
  title = models.CharField(max_length=255)
  description = models.TextField(blank=True, null=True)
  status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='todo')
  position = models.IntegerField(default=0)
  todo_list = models.ForeignKey(TodoList, on_delete=models.CASCADE, related_name='tasks')
  due_date = models.DateTimeField(null=True, blank=True)
  
  def is_late(self):
      """determines if the task is late"""
      return self.due_date and self.due_date < timezone.now()
  
  def is_due_today(self):
      """determines if the task is due today"""
      if not self.due_date:
          return False
      today = timezone.now().date()
      return self.due_date.date() == today

  def __str__(self):
      return self.title
  
  class Meta:
      ordering = ['status', 'position']

# Modelo para el banco de preguntas (independiente de formularios)
class BankQuestion(models.Model):
  """Modelo para preguntas guardadas en el banco, independientes de cualquier formulario"""
  QUESTION_TYPES = (
      ('short_text', 'Short Text'),
      ('paragraph', 'Paragraph'),
      ('multiple_choice', 'Multiple Choice'),
      ('checkbox', 'Checkboxes'),
      ('dropdown', 'Dropdown'),
      ('linear_scale', 'Linear Scale'),
      ('date', 'Date'),
      ('time', 'Time'),
      ('pass_fail', 'Pass / Fail / N/A'),
  )
  
  id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
  text = models.CharField(max_length=500)
  question_type = models.CharField(max_length=20, choices=QUESTION_TYPES)
  help_text = models.CharField(max_length=255, blank=True, null=True)
  is_required = models.BooleanField(default=False)
  
  # Campos específicos para escala lineal
  min_value = models.IntegerField(default=1, null=True, blank=True)
  max_value = models.IntegerField(default=5, null=True, blank=True)
  min_label = models.CharField(max_length=50, blank=True, null=True)
  max_label = models.CharField(max_length=50, blank=True, null=True)
  
  # Imagen para la pregunta (opcional)
  image = models.ImageField(upload_to='bank_question_images/', blank=True, null=True, validators=[validate_image_extension, validate_image_size])
  
  # Campo para controlar si se permiten adjuntos
  allow_attachments = models.BooleanField(default=False, help_text="Allow users to attach files or URLs to this question")
  
  # Metadatos
  created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name='bank_questions_created')
  created_at = models.DateTimeField(auto_now_add=True)
  updated_at = models.DateTimeField(auto_now=True)
  
  # Nuevo campo para identificar de manera única la pregunta (hash)
  question_hash = models.CharField(max_length=64, blank=True, null=True, db_index=True)
  
  class Meta:
      # Añadir restricción única para evitar duplicados
      unique_together = ('created_by', 'question_hash')
  
  def __str__(self):
      return f"{self.text} ({self.get_question_type_display()})"
  
  def get_question_type_display(self):
      return dict(self.QUESTION_TYPES).get(self.question_type, self.question_type)
  
  @property
  def usage_count(self):
      """Retorna el número de formularios que usan esta pregunta"""
      return GQuestion.objects.filter(bank_question=self).count()
  
  def generate_hash(self):
      """Genera un hash único basado en el contenido de la pregunta"""
      content = f"{self.text}|{self.question_type}|{self.help_text}|{self.is_required}|{self.created_by_id}"
      self.question_hash = hashlib.sha256(content.encode()).hexdigest()
      return self.question_hash
  
  def save(self, *args, **kwargs):
      try:
          # Generar un hash único basado en el contenido de la pregunta
          if not self.question_hash:
              self.generate_hash()
          
          # Verificar si ya existe una pregunta con el mismo contenido (mejor detección de duplicados)
          if not self.pk:  # Solo para nuevas preguntas
              existing = BankQuestion.objects.filter(
                  created_by=self.created_by, 
                  question_hash=self.question_hash
              ).first()
              
              if existing:
                  # Si ya existe, retornar la existente en lugar de crear una nueva
                  return existing
          
          # Si no existe o es una actualización, guardar normalmente
          super().save(*args, **kwargs)
          return self
          
      except Exception as e:
          import traceback
          logging.getLogger(__name__).exception("Error al guardar BankQuestion")
          
          # Intentar guardar sin el hash como último recurso
          if not self.question_hash:
              import time
              self.question_hash = f"fallback-{int(time.time())}"
          
          super().save(*args, **kwargs)
          return self

class BankOption(models.Model):
  """Modelo para opciones de preguntas de selección en el banco"""
  id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
  question = models.ForeignKey(BankQuestion, on_delete=models.CASCADE, related_name='options')
  text = models.CharField(max_length=255)
  position = models.PositiveIntegerField(default=0)
  
  def __str__(self):
      return self.text
  
  class Meta:
      ordering = ['position']

# Modelos para Google Forms
class GForm(models.Model):
    """Modelo principal para formularios tipo Google Forms"""
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True, null=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='gforms')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_published = models.BooleanField(default=False)
    
    def __str__(self):
        return self.title
    
    class Meta:
        ordering = ['-updated_at']

    def get_user_permission(self, user=None):
        """Return 'owner', 'editor', 'responder', 'viewer' or None.

        None means the user has no access of their own; callers decide whether
        `is_published` grants access. (Previously this defaulted to 'viewer',
        which let any logged-in user view any unpublished form.)
        """
        if user is None or not getattr(user, 'is_authenticated', False):
            return None
        if user == self.user:
            return 'owner'
        permission = FormPermission.objects.filter(form=self, user=user).first()
        return permission.permission_type if permission else None

    def can_edit(self, user):
        """Verifica si el usuario puede editar el formulario"""
        permission = self.get_user_permission(user)
        return permission in ['owner', 'editor']
    
    def can_respond(self, user):
        """Verifica si el usuario puede responder el formulario"""
        permission = self.get_user_permission(user)
        # Corregir: Solo propietarios, editores y respondedores pueden responder
        return permission in ['owner', 'editor', 'responder'] or self.is_published
    
    def can_view(self, user):
        """Verifica si el usuario puede ver el formulario"""
        permission = self.get_user_permission(user)
        return permission in ['owner', 'editor', 'responder', 'viewer'] or self.is_published

class FormPermission(models.Model):
  """Modelo para gestionar permisos de usuarios en formularios"""
  PERMISSION_CHOICES = (
      ('editor', 'Editor'),
      ('responder', 'Responder'),
      ('viewer', 'Viewer'),
  )
  
  form = models.ForeignKey(GForm, on_delete=models.CASCADE, related_name='permissions')
  user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='form_permissions')
  permission_type = models.CharField(max_length=20, choices=PERMISSION_CHOICES)
  created_at = models.DateTimeField(auto_now_add=True)
  
  class Meta:
      unique_together = ('form', 'user')  # Un usuario solo puede tener un tipo de permiso por formulario
  
  def __str__(self):
      return f"{self.user.username} - {self.get_permission_type_display()} en {self.form.title}"

class FormShareLink(models.Model):
  """Modelo para enlaces de compartir formularios con usuarios no registrados"""
  PERMISSION_CHOICES = (
      ('editor', 'Editor'),
      ('responder', 'Responder'),
      ('viewer', 'Viewer'),
  )
  
  form = models.ForeignKey(GForm, on_delete=models.CASCADE, related_name='share_links')
  token = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
  permission_type = models.CharField(max_length=20, choices=PERMISSION_CHOICES)
  created_at = models.DateTimeField(auto_now_add=True)
  expires_at = models.DateTimeField(null=True, blank=True)  # Opcional: fecha de expiración
  
  def __str__(self):
      return f"Enlace de {self.get_permission_type_display()} para {self.form.title}"
  
  def is_valid(self):
      """Verifica si el enlace es válido (no ha expirado)"""
      if not self.expires_at:
          return True
      return timezone.now() < self.expires_at

class GQuestion(models.Model):
  """Modelo para preguntas del formulario"""
  QUESTION_TYPES = (
      ('short_text', 'Short Text'),
      ('paragraph', 'Paragraph'),
      ('multiple_choice', 'Multiple Choice'),
      ('checkbox', 'Checkboxes'),
      ('dropdown', 'Dropdown'),
      ('linear_scale', 'Linear Scale'),
      ('date', 'Date'),
      ('time', 'Time'),
      ('pass_fail', 'Pass / Fail / N/A'),
  )
  
  form = models.ForeignKey(GForm, on_delete=models.CASCADE, related_name='questions')
  text = models.CharField(max_length=500)
  question_type = models.CharField(max_length=20, choices=QUESTION_TYPES)
  help_text = models.CharField(max_length=255, blank=True, null=True)
  is_required = models.BooleanField(default=False)
  position = models.PositiveIntegerField(default=0)
  
  # Campos específicos para escala lineal
  min_value = models.IntegerField(default=1, null=True, blank=True)
  max_value = models.IntegerField(default=5, null=True, blank=True)
  min_label = models.CharField(max_length=50, blank=True, null=True)
  max_label = models.CharField(max_length=50, blank=True, null=True)
  
  # Imagen para la pregunta (opcional)
  image = models.ImageField(upload_to='gform_question_images/', blank=True, null=True, validators=[validate_image_extension, validate_image_size])
  
  # Campo para controlar si se permiten adjuntos
  allow_attachments = models.BooleanField(default=False, help_text="Allow users to attach files or URLs to this question")
  
  # Relación con el banco de preguntas (opcional)
  bank_question = models.ForeignKey(BankQuestion, on_delete=models.SET_NULL, null=True, blank=True, related_name='form_questions')
  
  def __str__(self):
      return f"{self.text} ({self.get_question_type_display()})"
  
  @property
  def in_question_bank(self):
      """Retorna True si la pregunta está vinculada al banco"""
      return self.bank_question is not None
  
  class Meta:
      ordering = ['position']

class GOption(models.Model):
  """Modelo para opciones de preguntas de selección"""
  question = models.ForeignKey(GQuestion, on_delete=models.CASCADE, related_name='options')
  text = models.CharField(max_length=255)
  position = models.PositiveIntegerField(default=0)
  
  def __str__(self):
      return self.text
  
  class Meta:
      ordering = ['position']

class GResponse(models.Model):
  """Modelo para respuestas al formulario"""
  form = models.ForeignKey(GForm, on_delete=models.CASCADE, related_name='responses')
  respondent = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
  respondent_email = models.EmailField(blank=True, null=True)
  created_at = models.DateTimeField(auto_now_add=True)
  
  def __str__(self):
      return f"Respuesta a {self.form.title} ({self.created_at.strftime('%d/%m/%Y %H:%M')})"
  
  class Meta:
      ordering = ['-created_at']

class GAnswer(models.Model):
  """Modelo para respuestas individuales a preguntas"""
  response = models.ForeignKey(GResponse, on_delete=models.CASCADE, related_name='answers')
  question = models.ForeignKey(GQuestion, on_delete=models.CASCADE)
  text_answer = models.TextField(blank=True, null=True)
  
  # Campos para archivos adjuntos en respuestas
  image = models.ImageField(upload_to='gform_answer_images/', blank=True, null=True, validators=[validate_image_extension, validate_image_size])
  video = models.FileField(upload_to='gform_answer_videos/', blank=True, null=True, validators=[validate_video_extension, validate_video_size])
  file_url = models.URLField(blank=True, null=True)
  
  def __str__(self):
      return f"Respuesta a {self.question.text}"

class GSelectedOption(models.Model):
  """Modelo para opciones seleccionadas en preguntas de selección"""
  answer = models.ForeignKey(GAnswer, on_delete=models.CASCADE, related_name='selected_options')
  option = models.ForeignKey(GOption, on_delete=models.CASCADE)
  
  def __str__(self):
      return f"Opción seleccionada: {self.option.text}"


# ── Email Verification ────────────────────────────────────────────────────────

class UserProfile(models.Model):
    """Perfil extendido del usuario — verificación de email y avatar."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='userprofile')
    email_verified = models.BooleanField(default=False)
    avatar_url = models.URLField(blank=True, null=True)
    # Legacy fields that exist in the DB — kept here so INSERT doesn't fail
    bio = models.CharField(max_length=160, blank=True, default='')
    avatar = models.ImageField(upload_to='avatars/', blank=True, null=True)

    def get_avatar_url(self):
        """Returns custom avatar URL or Gravatar fallback."""
        if self.avatar_url:
            return self.avatar_url
        import hashlib as _hl
        email_hash = _hl.md5(self.user.email.lower().strip().encode()).hexdigest()
        return f"https://www.gravatar.com/avatar/{email_hash}?s=200&d=identicon"

    def __str__(self):
        return f"Perfil de {self.user.username}"


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.get_or_create(user=instance)


class EmailVerification(models.Model):
    """Token de verificación de email enviado al registrarse."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='email_verifications')
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)

    def save(self, *args, **kwargs):
        if not self.expires_at:
            self.expires_at = now() + timedelta(hours=24)
        super().save(*args, **kwargs)

    def is_valid(self):
        return not self.is_used and timezone.now() < self.expires_at

    def __str__(self):
        return f"Verificación para {self.user.username} ({'usada' if self.is_used else 'pendiente'})"


class EmailChangeRequest(models.Model):
    """Token para confirmar el cambio de dirección de email."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='email_change_requests')
    new_email = models.EmailField()
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)

    def save(self, *args, **kwargs):
        if not self.expires_at:
            self.expires_at = now() + timedelta(hours=24)
        super().save(*args, **kwargs)

    def is_valid(self):
        return not self.is_used and timezone.now() < self.expires_at

    def __str__(self):
        return f"Cambio de email para {self.user.username} → {self.new_email}"


# ── Checklists (issues #21 and #22) ───────────────────────────────────────────

class Checklist(models.Model):
    """A reusable checklist: header fields, numbered sections and items.

    When `is_template` is True every logged-in user can preview it and copy it.
    """
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True, default='')
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='checklists')
    is_template = models.BooleanField(default=False, db_index=True)
    allow_partial = models.BooleanField(default=False)
    source_template = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL, related_name='copies'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    def __str__(self):
        return self.title

    def get_user_permission(self, user=None):
        """'owner', 'editor', 'runner', 'viewer' or None."""
        if user is None or not getattr(user, 'is_authenticated', False):
            return None
        if user == self.owner:
            return 'owner'
        perm = ChecklistPermission.objects.filter(checklist=self, user=user).first()
        return perm.permission_type if perm else None

    def can_edit(self, user):
        return self.get_user_permission(user) in ('owner', 'editor')

    def can_run(self, user):
        return self.get_user_permission(user) in ('owner', 'editor', 'runner')

    def can_view(self, user):
        return self.get_user_permission(user) is not None or self.is_template

    def can_view_runs(self, user):
        return self.get_user_permission(user) is not None


class ChecklistHeaderField(models.Model):
    checklist = models.ForeignKey(Checklist, on_delete=models.CASCADE, related_name='header_fields')
    label = models.CharField(max_length=100)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']

    def __str__(self):
        return self.label


class ChecklistSection(models.Model):
    checklist = models.ForeignKey(Checklist, on_delete=models.CASCADE, related_name='sections')
    title = models.CharField(max_length=255)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']

    def __str__(self):
        return self.title


class ChecklistItem(models.Model):
    section = models.ForeignKey(ChecklistSection, on_delete=models.CASCADE, related_name='items')
    description = models.TextField()
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']

    def __str__(self):
        return self.description[:60]


class ChecklistPermission(models.Model):
    PERMISSION_CHOICES = (
        ('editor', 'Editor'),
        ('runner', 'Runner'),
        ('viewer', 'Viewer'),
    )
    checklist = models.ForeignKey(Checklist, on_delete=models.CASCADE, related_name='permissions')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='checklist_permissions')
    permission_type = models.CharField(max_length=20, choices=PERMISSION_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('checklist', 'user')

    def __str__(self):
        return f"{self.user.username} - {self.permission_type} on {self.checklist.title}"


class ChecklistShareLink(models.Model):
    """A link that gives the signed-in user who opens it access to the checklist."""
    checklist = models.ForeignKey(Checklist, on_delete=models.CASCADE, related_name='share_links')
    token = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    permission_type = models.CharField(max_length=20, choices=ChecklistPermission.PERMISSION_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.permission_type} link to {self.checklist.title}"

    def is_valid(self):
        return self.expires_at is None or timezone.now() < self.expires_at


class ChecklistRun(models.Model):
    """One filled-in copy of a checklist. Items are snapshotted at start."""
    STATUS_CHOICES = (
        ('in_progress', 'In progress'),
        ('completed', 'Completed'),
    )
    checklist = models.ForeignKey(Checklist, on_delete=models.CASCADE, related_name='runs')
    sequence = models.PositiveIntegerField()
    name = models.CharField(max_length=255)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='checklist_runs')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='in_progress')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-sequence']
        unique_together = ('checklist', 'sequence')

    def __str__(self):
        return f"#{self.sequence} {self.name}"

    def shows_partial(self):
        """Partially Pass is an option of the checklist. A run that already uses it keeps it."""
        return self.checklist.allow_partial or self.items.filter(result='partial').exists()

    def summary(self):
        from django.db.models import Count, Q
        agg = self.items.aggregate(
            total=Count('id'),
            passed=Count('id', filter=Q(result='pass')),
            partial=Count('id', filter=Q(result='partial')),
            failed=Count('id', filter=Q(result='fail')),
            na=Count('id', filter=Q(result='na')),
        )
        return {
            'pass': agg['passed'], 'partial': agg['partial'], 'fail': agg['failed'], 'na': agg['na'],
            'pending': agg['total'] - agg['passed'] - agg['partial'] - agg['failed'] - agg['na'],
            'total': agg['total'],
        }


class ChecklistRunHeaderValue(models.Model):
    run = models.ForeignKey(ChecklistRun, on_delete=models.CASCADE, related_name='header_values')
    label = models.CharField(max_length=100)
    value = models.CharField(max_length=255, blank=True, default='')
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']


class ChecklistRunItem(models.Model):
    RESULT_CHOICES = (
        ('pass', 'Pass'),
        ('partial', 'Partially Pass'),
        ('fail', 'Fail'),
        ('na', 'N/A'),
    )
    run = models.ForeignKey(ChecklistRun, on_delete=models.CASCADE, related_name='items')
    item = models.ForeignKey(ChecklistItem, on_delete=models.SET_NULL, null=True, blank=True)
    section_title = models.CharField(max_length=255)
    number = models.CharField(max_length=20)
    description = models.TextField()
    result = models.CharField(max_length=10, choices=RESULT_CHOICES, blank=True, default='')
    remarks = models.TextField(blank=True, default='')
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']
