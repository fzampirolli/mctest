import re

from django import forms
from django.utils.translation import gettext_lazy as _

from account.models import User
from .models import Classroom
from .models import Discipline


class ClassroomCreateForm(forms.ModelForm):
    class Meta:
        model = Classroom
        fields = [
            'discipline',
            'classroom_profs',
            'classroom_code',
            'classroom_room',
            'classroom_days',
            'classroom_type',
        ]

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user')
        super(ClassroomCreateForm, self).__init__(*args, **kwargs)

        profs = []
        for d in Discipline.objects.filter(discipline_profs=user):
            for p in d.discipline_profs.all():
                profs.append(p.pk)
            for p in d.discipline_coords.all():
                profs.append(p.pk)
        for d in Discipline.objects.filter(discipline_coords=user):
            for p in d.discipline_profs.all():
                profs.append(p.pk)
            for p in d.discipline_coords.all():
                profs.append(p.pk)
        try:
            d1 = Discipline.objects.filter(discipline_profs=user)
            d2 = Discipline.objects.filter(discipline_coords=user)
            self.fields['discipline'].queryset = (d1 | d2).distinct()
            self.fields['classroom_profs'].queryset = User.objects.filter(pk__in=profs).order_by("email")
            self.fields['classroom_profs'].initial = user
        except:
            pass


    def clean_classroom_days(self):
        v = (self.cleaned_data.get('classroom_days') or '').strip()
        if not re.fullmatch(r'20\d\d\.[1-4]', v):
            raise forms.ValidationError(_('Use the format YEAR.TERM, for example 2026.3. The classroom is valid for 5 years after this period.'))
        return v


class ClassroomUpdateForm(forms.ModelForm):
    class Meta:
        model = Classroom
        fields = [
            'discipline',
            'students',
            'classroom_profs',
            'classroom_code',
            'classroom_room',
            'classroom_days',
            'classroom_type',
        ]

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user')
        only_own_students = kwargs.pop('only_own_students', False)
        super(ClassroomUpdateForm, self).__init__(*args, **kwargs)
        if only_own_students and self.instance.pk:   # 5.4: não carrega todos os alunos do sistema
            self.fields['students'].queryset = self.instance.students.all().order_by('student_name')

        profs = []
        for d in Discipline.objects.filter(discipline_profs=user):
            for p in d.discipline_profs.all():
                profs.append(p.pk)
            for p in d.discipline_coords.all():
                profs.append(p.pk)

        for d in Discipline.objects.filter(discipline_coords=user):
            for p in d.discipline_profs.all():
                profs.append(p.pk)
            for p in d.discipline_coords.all():
                profs.append(p.pk)
        try:
            d1 = Discipline.objects.filter(discipline_profs=user)
            d2 = Discipline.objects.filter(discipline_coords=user)
            self.fields['discipline'].queryset = (d1 | d2).distinct()
            self.fields['classroom_profs'].queryset = User.objects.filter(pk__in=profs).order_by("email")
        except:
            pass

    def clean_classroom_days(self):
        v = (self.cleaned_data.get('classroom_days') or '').strip()
        if not re.fullmatch(r'20\d\d\.[1-4]', v):
            raise forms.ValidationError(_('Use the format YEAR.TERM, for example 2026.3. The classroom is valid for 5 years after this period.'))
        return v
