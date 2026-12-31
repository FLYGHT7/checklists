from django import forms
from django.utils.translation import get_language

from .forms import FormShareLinkForm
from .models import Checklist, ChecklistPermission
from .translation import translate


def _lang():
    return get_language() or 'es'


class ChecklistForm(forms.ModelForm):
    class Meta:
        model = Checklist
        fields = ['title', 'description', 'allow_partial']
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'allow_partial': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['title'].widget.attrs['placeholder'] = translate('Checklist title', _lang())
        self.fields['description'].widget.attrs['placeholder'] = translate('Description (optional)', _lang())
        self.fields['description'].required = False


class SectionForm(forms.Form):
    title = forms.CharField(max_length=255, widget=forms.TextInput(attrs={'class': 'form-control'}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['title'].widget.attrs['placeholder'] = translate('Section title', _lang())


class ItemForm(forms.Form):
    description = forms.CharField(
        max_length=2000, widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 2})
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['description'].widget.attrs['placeholder'] = translate('Audit question', _lang())


class HeaderFieldForm(forms.Form):
    label = forms.CharField(max_length=100, widget=forms.TextInput(attrs={'class': 'form-control'}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['label'].widget.attrs['placeholder'] = translate('Header field', _lang())


def _permission_choices():
    return [(value, translate(label, _lang())) for value, label in ChecklistPermission.PERMISSION_CHOICES]


class ChecklistShareLinkForm(FormShareLinkForm):
    """Same fields as the links of a form, with the roles of a checklist."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['permission_type'].choices = _permission_choices()
        self.fields['permission_type'].initial = 'viewer'


class ChecklistShareForm(forms.Form):
    user_email = forms.EmailField(widget=forms.EmailInput(attrs={'class': 'form-control'}))
    permission_type = forms.ChoiceField(
        choices=ChecklistPermission.PERMISSION_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['permission_type'].choices = _permission_choices()
        self.fields['permission_type'].widget.attrs['aria-label'] = translate('Permission type', _lang())
        self.fields['user_email'].widget.attrs['placeholder'] = translate('User email', _lang())
        self.fields['user_email'].widget.attrs['aria-label'] = translate('User email', _lang())


class RunNameForm(forms.Form):
    name = forms.CharField(max_length=255, widget=forms.TextInput(attrs={'class': 'form-control'}))


class StartRunForm(RunNameForm):
    def __init__(self, checklist, *args, **kwargs):
        super().__init__(*args, **kwargs)
        lang = _lang()
        self.fields['name'].label = translate('Run name / ID', lang)
        self.header_fields = list(checklist.header_fields.all())
        for field in self.header_fields:
            self.fields[f'header_{field.id}'] = forms.CharField(
                label=field.label, required=False, max_length=255,
                widget=forms.TextInput(attrs={'class': 'form-control'}),
            )

    def header_values(self):
        return {f.id: self.cleaned_data.get(f'header_{f.id}', '') for f in self.header_fields}
