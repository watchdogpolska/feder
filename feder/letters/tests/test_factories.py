from django.test import TestCase

from ..factories import IncomingLetterFactory


class MailFieldTestCase(TestCase):
    def test_default_eml_is_generated_from_params(self):
        letter = IncomingLetterFactory(eml__subject="Custom subject")
        self.assertIn(b"Subject: Custom subject", letter.eml.read())

    def test_explicit_data_is_used_as_is(self):
        letter = IncomingLetterFactory(eml__data=b"raw eml content")
        self.assertEqual(letter.eml.read(), b"raw eml content")
