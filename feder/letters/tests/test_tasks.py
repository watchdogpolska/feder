from unittest import mock

from django.test import TestCase

from ..factories import AttachmentFactory, IncomingLetterFactory
from ..models import Attachment
from ..tasks import (
    update_attachment_text_content,
    update_letter_attachments_text_content,
)


class UpdateLetterAttachmentsTextContentTestCase(TestCase):
    def test_missing_letter(self):
        msg = update_letter_attachments_text_content.now(0)
        self.assertEqual(msg, "Letter with pk=0 not found.")

    @mock.patch.object(Attachment, "update_text_content")
    def test_updates_every_attachment(self, update_text_content):
        letter = IncomingLetterFactory()
        att1 = AttachmentFactory(letter=letter)
        att2 = AttachmentFactory(letter=letter)
        AttachmentFactory()  # other letter, must not be touched

        msg = update_letter_attachments_text_content.now(letter.pk)

        self.assertEqual(update_text_content.call_count, 2)
        self.assertIn("attachments to update text content: 2", msg)
        self.assertIn(f"Attachment {att1.pk} text content updated.", msg)
        self.assertIn(f"Attachment {att2.pk} text content updated.", msg)

    def test_schedules_background_task(self):
        from background_task.models import Task

        update_letter_attachments_text_content(123)
        self.assertTrue(
            Task.objects.filter(
                task_name="feder.letters.tasks.update_letter_attachments_text_content"
            ).exists()
        )


class UpdateAttachmentTextContentTestCase(TestCase):
    def test_missing_attachment(self):
        msg = update_attachment_text_content.now(0)
        self.assertEqual(msg, "Attachment with pk=0 not found.")

    @mock.patch.object(Attachment, "update_text_content")
    def test_updates_attachment(self, update_text_content):
        attachment = AttachmentFactory()
        msg = update_attachment_text_content.now(attachment.pk)
        update_text_content.assert_called_once_with()
        self.assertEqual(msg, f"Attachment {attachment.pk} text content updated.")
