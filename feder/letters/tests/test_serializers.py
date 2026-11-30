from django.test import RequestFactory, TestCase

from feder.letters.logs.factories import EmailLogFactory

from ..factories import AttachmentFactory, IncomingLetterFactory, LetterFactory
from ..models import Letter
from ..serializers import NestedAttachmentSerializer, NestedLetterSerializer


class NestedAttachmentSerializerTestCase(TestCase):
    def test_fields(self):
        attachment = AttachmentFactory()
        data = NestedAttachmentSerializer(attachment).data
        self.assertEqual(data["filename"], attachment.filename)
        self.assertEqual(data["url"], attachment.get_full_url())
        self.assertTrue(data["url"].startswith("https://"))


class NestedLetterSerializerTestCase(TestCase):
    def serialize(self, letter):
        # Hyperlinked fields (author_institution) require a request in context.
        request = RequestFactory().get("/")
        return NestedLetterSerializer(letter, context={"request": request}).data

    def test_attachments_from_related_manager(self):
        letter = IncomingLetterFactory()
        attachment = AttachmentFactory(letter=letter)
        data = self.serialize(letter)
        self.assertEqual(len(data["attachments"]), 1)
        self.assertEqual(data["attachments"][0]["filename"], attachment.filename)

    def test_attachments_from_prefetched_attribute(self):
        letter = IncomingLetterFactory()
        AttachmentFactory(letter=letter)
        letter.attachments = []
        self.assertEqual(self.serialize(letter)["attachments"], [])

    def test_eml_url_uses_request_scheme(self):
        letter = IncomingLetterFactory()
        eml = self.serialize(letter)["eml"]
        self.assertTrue(eml.startswith("http://"))
        self.assertTrue(eml.endswith(letter.get_eml_url()))

    def test_eml_url_without_request_defaults_to_https(self):
        letter = IncomingLetterFactory()
        eml = NestedLetterSerializer(context={}).get_eml(letter)
        self.assertTrue(eml.startswith("https://"))
        self.assertTrue(eml.endswith(letter.get_eml_url()))

    def test_eml_missing(self):
        letter = LetterFactory()
        self.assertIsNone(self.serialize(letter)["eml"])

    def test_email_delivery_status_unknown_without_log(self):
        letter = IncomingLetterFactory()
        self.assertEqual(self.serialize(letter)["email_delivery_status"], "unknown")

    def test_email_delivery_status_from_log(self):
        letter = IncomingLetterFactory()
        EmailLogFactory(letter=letter, case=letter.case, status="ok")
        letter = Letter.objects.get(pk=letter.pk)
        self.assertEqual(self.serialize(letter)["email_delivery_status"], "ok")
