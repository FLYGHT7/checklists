"""
Management command: seed_checklist_templates
Creates the pre-built master checklists (issue #21) owned by an existing user.

Usage:
    python manage.py seed_checklist_templates --owner <username>

Idempotent: a template whose title already exists for that owner is skipped.
"""
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from checklist.checklist_services import create_checklist
from checklist.models import ChecklistItem, ChecklistSection

IFP_TITLE = "IFP Verification Checklist"
IFP_DESCRIPTION = "Instrument flight procedure design verification."
IFP_SECTIONS = [
    ("Criteria Application", [
        "Appropriate identification of the design criteria used including AMDT number and/or applicable corrigendum",
        "Document version control included",
        "Software design tool used for IFP",
        "Correct Magnetic Variation for airport calculated",
        "Correct ISA temperature identified for the procedure",
        "Design parameters included for each segment for verification e.g. (speed, bank angle, gradient, etc)",
        "Final Approach Segment protection area in accordance with criteria",
        "Missed Approach Segment climb gradient within criteria",
    ]),
]


class Command(BaseCommand):
    help = "Creates the pre-built master checklist templates for the given owner."

    def add_arguments(self, parser):
        parser.add_argument("--owner", required=True, help="Username that will own the templates.")

    def handle(self, *args, **options):
        try:
            owner = User.objects.get(username=options["owner"])
        except User.DoesNotExist:
            raise CommandError(f"User '{options['owner']}' does not exist.")

        if owner.checklists.filter(title=IFP_TITLE, is_template=True).exists():
            self.stdout.write(f"'{IFP_TITLE}' already exists for {owner.username}; skipped.")
            return

        checklist = create_checklist(owner, IFP_TITLE, IFP_DESCRIPTION)
        for s_pos, (title, items) in enumerate(IFP_SECTIONS):
            section = ChecklistSection.objects.create(checklist=checklist, title=title, position=s_pos)
            ChecklistItem.objects.bulk_create([
                ChecklistItem(section=section, description=text, position=i)
                for i, text in enumerate(items)
            ])
        checklist.is_template = True
        checklist.save(update_fields=["is_template"])
        self.stdout.write(self.style.SUCCESS(f"Created template '{IFP_TITLE}' for {owner.username}."))
