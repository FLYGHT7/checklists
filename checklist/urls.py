from django.urls import path
from django.contrib.auth import views as auth_views
from . import views
from . import views_checklists as cl
from django.conf import settings
from django.conf.urls.static import static
from django.shortcuts import redirect

urlpatterns = [
    path('', views.home, name='home'),
    path('healthz', views.healthz, name='healthz'),
    path('favicon.ico', views.favicon_view, name='favicon'),
    path('register/', views.register_view, name='register'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('password-reset/', views.PasswordResetRequestView.as_view(), name='password_reset'),
    path('password-reset/sent/', auth_views.PasswordResetDoneView.as_view(
        template_name='password_reset/done.html'), name='password_reset_done'),
    path('password-reset/<uidb64>/<token>/', views.PasswordResetConfirmPageView.as_view(),
         name='password_reset_confirm'),
    path('password-reset/complete/', auth_views.PasswordResetCompleteView.as_view(
        template_name='password_reset/complete.html'), name='password_reset_complete'),
    # Email verification
    path('verify-email/sent/', views.verify_email_sent, name='verify_email_sent'),
    path('verify-email/resend/', views.verify_email_resend, name='verify_email_resend'),
    path('verify-email/<uuid:token>/', views.verify_email, name='verify_email'),
    path('dashboard/', views.dashboard, name='dashboard'),
    # Añadir esta línea a urlpatterns en urls.py
    path('todo_list/<int:list_id>/stats/', views.todo_list_stats, name='todo_list_stats'),
    
    # Todo Lists
    path('lists/', views.todo_lists, name='todo_lists'),
    path('lists/create/', views.create_todo_list, name='create_todo_list'),
    path('lists/<int:list_id>/', views.view_todo_list, name='view_todo_list'),
    path('lists/<int:list_id>/delete/', views.delete_todo_list, name='delete_todo_list'),
    path('lists/<int:list_id>/rename/', views.rename_todo_list, name='rename_todo_list'),
    
    # Tasks
    path('lists/<int:list_id>/add-task/', views.add_task, name='add_task'),
    path('tasks/<int:task_id>/edit/', views.edit_task, name='edit_task'),
    path('tasks/<int:task_id>/delete/', views.delete_task, name='delete_task'),
    
    # API
    path('api/tasks/<int:task_id>/status/', views.update_task_status, name='update_task_status'),
    path('api/lists/<int:list_id>/order/', views.update_tasks_order, name='update_tasks_order'),
    
    # Google Forms
    path('forms/', views.gform_list, name='gform_list'),
    path('forms/create/', views.gform_create, name='gform_create'),
    path('forms/<int:form_id>/', views.gform_view, name='gform_view'),
    path('forms/<int:form_id>/edit/', views.gform_edit, name='gform_edit'),
    path('forms/<int:form_id>/delete/', views.gform_delete, name='gform_delete'),
    path('forms/<int:form_id>/toggle-publish/', views.gform_toggle_publish, name='gform_toggle_publish'),
    path('forms/<int:form_id>/responses/', views.gform_responses, name='gform_responses'),
    path('forms/<int:form_id>/thank-you/', views.gform_thank_you, name='gform_thank_you'),
    path('forms/<int:form_id>/respond/', views.gform_respond, name='gform_respond'),
    path('forms/<int:form_id>/add-question/', views.gform_add_question, name='gform_add_question'),
    path('forms/<int:form_id>/update-question-order/', views.gform_update_question_order, name='gform_update_question_order'),
    path('forms/question/<int:question_id>/edit/', views.gform_edit_question, name='gform_edit_question'),
    path('forms/question/<int:question_id>/delete/', views.gform_delete_question, name='gform_delete_question'),
    path('forms/question/<int:question_id>/add-option/', views.gform_add_option, name='gform_add_option'),
    path('forms/question/<int:question_id>/update-option-order/', views.gform_update_option_order, name='gform_update_option_order'),
    path('forms/option/<int:option_id>/edit/', views.gform_edit_option, name='gform_edit_option'),
    path('forms/option/<int:option_id>/delete/', views.gform_delete_option, name='gform_delete_option'),
    path('forms/response/<int:response_id>/', views.gform_response_detail, name='gform_response_detail'),
    path('forms/response/<int:response_id>/data/', views.gform_response_data, name='gform_response_data'),
    path('forms/response/<int:response_id>/excel/', views.export_response_to_excel, name='export_response_to_excel'),

    # Redirecciones para URLs antiguas o incorrectas
    path('todo_list/<int:list_id>/', lambda request, list_id: redirect('view_todo_list', list_id=list_id)),

    # Nuevas rutas para el banco de preguntas independiente
    path('forms/question-bank/', views.gform_question_bank, name='gform_question_bank'),
    path('forms/question-bank/json/', views.gform_question_bank_json, name='gform_question_bank_json'),
    path('forms/question-bank/<uuid:question_id>/', views.gform_question_bank_detail, name='gform_question_bank_detail'),
    path('forms/question-bank/<uuid:question_id>/edit/', views.gform_question_bank_edit, name='gform_question_bank_edit'),
    path('forms/question-bank/<uuid:question_id>/delete/', views.gform_question_bank_delete, name='gform_question_bank_delete'),
    path('forms/question/<int:question_id>/save-to-bank/', views.gform_save_question_to_bank, name='gform_save_question_to_bank'),
    path('forms/form/<int:form_id>/add-from-bank/<uuid:question_id>/', views.gform_add_from_bank, name='gform_add_from_bank'),
    # Añadir la nueva URL para obtener las preguntas en formato JSON
    path('forms/<int:form_id>/questions/json/', views.gform_questions_json, name='gform_questions_json'),
    # Añadir la nueva URL para la limpieza manual
    path('question-bank/clean/', views.gform_clean_question_bank, name='gform_clean_question_bank'),
    
    # Nuevas rutas para permisos y compartir formularios
    path('forms/<int:form_id>/share/', views.gform_share_form, name='gform_share_form'),
    path('forms/<int:form_id>/add-permission/', views.gform_add_permission, name='gform_add_permission'),
    path('forms/permission/<int:permission_id>/remove/', views.gform_remove_permission, name='gform_remove_permission'),
    path('forms/<int:form_id>/create-share-link/', views.gform_create_share_link, name='gform_create_share_link'),
    path('forms/share-link/<int:link_id>/delete/', views.gform_delete_share_link, name='gform_delete_share_link'),
    path('forms/shared/<uuid:token>/', views.gform_shared_link, name='gform_shared_link'),

    # Nuevas rutas para gestionar formularios compartidos
    path('forms/add-shared-link/', views.gform_add_shared_link, name='gform_add_shared_link'),
    path('forms/<int:form_id>/remove-shared/', views.gform_remove_shared, name='gform_remove_shared'),


    # Checklists (issues #21 / #22)
    path('checklists/', cl.checklist_list, name='checklist_list'),
    path('checklists/templates/', cl.checklist_templates, name='checklist_templates'),
    path('checklists/create/', cl.checklist_create, name='checklist_create'),
    path('checklists/<int:checklist_id>/', cl.checklist_detail, name='checklist_detail'),
    path('checklists/<int:checklist_id>/edit/', cl.checklist_edit, name='checklist_edit'),
    path('checklists/<int:checklist_id>/delete/', cl.checklist_delete, name='checklist_delete'),
    path('checklists/<int:checklist_id>/toggle-template/', cl.checklist_toggle_template, name='checklist_toggle_template'),
    path('checklists/<int:checklist_id>/use/', cl.checklist_use_template, name='checklist_use_template'),
    path('checklists/<int:checklist_id>/header/add/', cl.checklist_header_add, name='checklist_header_add'),
    path('checklists/header/<int:header_id>/edit/', cl.checklist_header_edit, name='checklist_header_edit'),
    path('checklists/header/<int:header_id>/delete/', cl.checklist_header_delete, name='checklist_header_delete'),
    path('checklists/header/<int:header_id>/move/<str:direction>/', cl.checklist_header_move, name='checklist_header_move'),
    path('checklists/<int:checklist_id>/section/add/', cl.checklist_section_add, name='checklist_section_add'),
    path('checklists/section/<int:section_id>/edit/', cl.checklist_section_edit, name='checklist_section_edit'),
    path('checklists/section/<int:section_id>/delete/', cl.checklist_section_delete, name='checklist_section_delete'),
    path('checklists/section/<int:section_id>/move/<str:direction>/', cl.checklist_section_move, name='checklist_section_move'),
    path('checklists/section/<int:section_id>/item/add/', cl.checklist_item_add, name='checklist_item_add'),
    path('checklists/item/<int:item_id>/edit/', cl.checklist_item_edit, name='checklist_item_edit'),
    path('checklists/item/<int:item_id>/delete/', cl.checklist_item_delete, name='checklist_item_delete'),
    path('checklists/item/<int:item_id>/move/<str:direction>/', cl.checklist_item_move, name='checklist_item_move'),
    path('checklists/<int:checklist_id>/share/', cl.checklist_share, name='checklist_share'),
    path('checklists/<int:checklist_id>/share/add/', cl.checklist_share_add, name='checklist_share_add'),
    path('checklists/permission/<int:permission_id>/remove/', cl.checklist_share_remove, name='checklist_share_remove'),
    path('checklists/<int:checklist_id>/share/link/', cl.checklist_link_add, name='checklist_link_add'),
    path('checklists/share-link/<int:link_id>/delete/', cl.checklist_link_delete, name='checklist_link_delete'),
    path('checklists/shared/<uuid:token>/', cl.checklist_shared_link, name='checklist_shared_link'),
    path('checklists/<int:checklist_id>/runs/new/', cl.checklist_run_start, name='checklist_run_start'),
    path('checklists/runs/<int:run_id>/', cl.checklist_run_detail, name='checklist_run_detail'),
    path('checklists/runs/<int:run_id>/reopen/', cl.checklist_run_reopen, name='checklist_run_reopen'),
    path('checklists/runs/<int:run_id>/delete/', cl.checklist_run_delete, name='checklist_run_delete'),
    path('checklists/runs/<int:run_id>/excel/', cl.checklist_run_export, name='checklist_run_export'),

    # Settings
    path('settings/', views.settings_view, name='settings'),
    path('settings/avatar/', views.settings_avatar, name='settings_avatar'),
    path('settings/profile/', views.settings_profile, name='settings_profile'),
    path('settings/password/', views.settings_password, name='settings_password'),
    path('settings/email/', views.settings_email, name='settings_email'),
    path('settings/email/confirm/<uuid:token>/', views.settings_email_confirm, name='settings_email_confirm'),
    path('settings/delete/', views.settings_delete, name='settings_delete'),
    path('settings/check-username/', views.settings_check_username, name='settings_check_username'),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)