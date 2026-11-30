from django.test import TestCase
from django.utils import translation

from feder.letters.models import Letter
from feder.letters.types import LetterRecordType
from feder.records.registry import record_type_registry

from ..factories import DraftLetterFactory, IncomingLetterFactory, OutgoingLetterFactory


class LetterRecordTypeTestCase(TestCase):
    def setUp(self):
        self.record_type = LetterRecordType()

    def assertNames(self, letter, singular, plural):
        with translation.override("en"):
            self.assertEqual(str(self.record_type.get_verbose_name(letter)), singular)
            self.assertEqual(
                str(self.record_type.get_verbose_name_plural(letter)), plural
            )

    def test_draft(self):
        self.assertNames(DraftLetterFactory(), "Draft letter", "Draft letters")

    def test_spam(self):
        letter = IncomingLetterFactory(is_draft=False, is_spam=Letter.SPAM.spam)
        self.assertNames(letter, "Letter-spam", "Letters-spam")

    def test_incoming(self):
        self.assertNames(
            IncomingLetterFactory(is_draft=False),
            "Incoming letter",
            "Incoming letters",
        )

    def test_outgoing(self):
        self.assertNames(OutgoingLetterFactory(), "Outgoing letter", "Outgoing letters")

    def test_templates(self):
        self.assertEqual(
            self.record_type.get_template_milestone_item(),
            "letters/letter_milestone_item.html",
        )
        self.assertEqual(
            self.record_type.get_template_content_item(),
            "letters/_letter_content_item.html",
        )

    def test_registered_for_letter(self):
        self.assertIsInstance(record_type_registry[Letter], LetterRecordType)
