import gzip
import os
import shutil
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from unittest import mock

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings

from feder.domains.factories import DomainFactory

from ..factories import (
    AttachmentFactory,
    IncomingLetterFactory,
    LetterFactory,
    OutgoingLetterFactory,
    get_email,
)
from ..models import Attachment, Letter, LetterEmailDomain


def run_command(*args, **kwargs):
    # These commands report with print(), not self.stdout.
    output = StringIO()
    with redirect_stdout(output):
        call_command(*args, **kwargs)
    return output.getvalue()


class TempMediaRootMixin:
    def setUp(self):
        super().setUp()
        self.media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media_root, ignore_errors=True)
        settings_override = override_settings(MEDIA_ROOT=self.media_root)
        settings_override.enable()
        self.addCleanup(settings_override.disable)

    def write_media_file(self, relative_path, content=b"orphan"):
        path = os.path.join(self.media_root, relative_path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fp:
            fp.write(content)
        return path


class CountDuplicatedLettersTestCase(TestCase):
    def test_reports_only_duplicated_message_ids(self):
        dup1 = IncomingLetterFactory(message_id_header="dup@example.com")
        IncomingLetterFactory(message_id_header="dup@example.com")
        IncomingLetterFactory(message_id_header="unique@example.com")
        IncomingLetterFactory(message_id_header="")
        IncomingLetterFactory(message_id_header="")

        output = run_command("count_duplicated_letters")

        self.assertIn("dup@example.com", output)
        self.assertIn("'count': 2", output)
        self.assertIn(dup1.case.name, output)
        self.assertNotIn("unique@example.com", output)
        self.assertEqual(len(output.strip().splitlines()), 1)


class ManageDuplicatedLettersTestCase(TestCase):
    def setUp(self):
        self.first = IncomingLetterFactory(message_id_header="dup@example.com")
        self.duplicate = IncomingLetterFactory(message_id_header="dup@example.com")
        self.unique = IncomingLetterFactory(message_id_header="unique@example.com")
        self.no_header = IncomingLetterFactory(message_id_header="")

    def test_dry_run_changes_nothing(self):
        output = run_command("manage_duplicated_letters")
        self.assertIn("skipping due to missing 'Message-ID'", output)
        self.assertEqual(Letter.objects.count(), 4)
        self.assertFalse(Letter.objects.filter(is_spam=Letter.SPAM.spam).exists())

    def test_mark_spam(self):
        run_command("manage_duplicated_letters", "--mark-spam")
        self.assertEqual(
            list(Letter.objects.filter(is_spam=Letter.SPAM.spam)), [self.duplicate]
        )

    def test_delete(self):
        run_command("manage_duplicated_letters", "--delete")
        self.assertFalse(Letter.objects.filter(pk=self.duplicate.pk).exists())
        self.assertEqual(Letter.objects.count(), 3)


class LetterCheckSpamTestCase(TestCase):
    def test_marks_incoming_letters_to_unknown_domains(self):
        DomainFactory(name="allowed.example")
        ok = IncomingLetterFactory(
            email_from="sender@institution.example", email_to="case@allowed.example"
        )
        spam = IncomingLetterFactory(
            email_from="sender@institution.example", email_to="case@other.example"
        )
        outgoing = OutgoingLetterFactory(email_to="case@other.example")
        # get_recipients() falls back to email_to only when there is no eml
        Letter.objects.update(eml="")

        output = run_command("letter_check_spam")

        self.assertIn("letters: 2; spam: 1", output)
        ok.refresh_from_db()
        spam.refresh_from_db()
        outgoing.refresh_from_db()
        self.assertEqual(ok.is_spam, Letter.SPAM.unknown)
        self.assertEqual(spam.is_spam, Letter.SPAM.probable_spam)
        self.assertEqual(outgoing.is_spam, Letter.SPAM.unknown)


class UpdateLettersAttachmentsTextTestCase(TestCase):
    @mock.patch.object(Attachment, "update_text_content")
    def test_updates_attachments_of_all_letters(self, update_text_content):
        with_attachments = IncomingLetterFactory()
        AttachmentFactory(letter=with_attachments)
        AttachmentFactory(letter=with_attachments)
        without_attachments = IncomingLetterFactory()

        output = run_command("update_letters_attachments_text")

        self.assertEqual(update_text_content.call_count, 2)
        self.assertIn(
            f"Skipping letter {without_attachments.pk} due to no attachments", output
        )
        self.assertIn(f"Letter {with_attachments.pk} attachments text updated", output)
        self.assertIn("Completed attachments text update of 2 letters", output)


class FillMailAddressesTestCase(TempMediaRootMixin, TestCase):
    def eml(self, data):
        return ContentFile(data, name="message.eml")

    def test_fills_addresses_and_registers_domains(self):
        msg = get_email(
            from_="Office <office@institution.example>",
            to="case@monitoring.example",
            msg_id="<abc@institution.example>",
        ).as_bytes()
        plain = IncomingLetterFactory(eml=self.eml(msg))
        gzipped = IncomingLetterFactory(eml=self.eml(gzip.compress(msg)))
        broken = IncomingLetterFactory(eml=self.eml(b"not an email, not gzip"))
        no_eml = LetterFactory()

        output = run_command("fill_mail_addresses")

        for letter in (plain, gzipped):
            letter.refresh_from_db()
            self.assertEqual(letter.email_from, "office@institution.example")
            self.assertEqual(letter.email_to, "case@monitoring.example")
            self.assertEqual(letter.message_id_header, "<abc@institution.example>")
        broken.refresh_from_db()
        self.assertIsNone(broken.email_from)
        self.assertIn(f"Skipping {broken.pk} due to eml decompression error.", output)
        self.assertIn(f"Skipping {no_eml.pk} due to missing eml.", output)
        self.assertEqual(
            LetterEmailDomain.objects.get(
                domain_name="institution.example"
            ).email_from_count,
            2,
        )
        self.assertEqual(
            LetterEmailDomain.objects.get(
                domain_name="monitoring.example"
            ).email_to_count,
            2,
        )


class FillMailAddressesEmptyDatabaseTestCase(TestCase):
    def test_no_letters(self):
        output = run_command("fill_mail_addresses")
        self.assertEqual(output.strip(), "No letters to process.")


class FindOrphanedAttachmentsTestCase(TempMediaRootMixin, TestCase):
    def test_reports_and_deletes_orphans(self):
        attachment = AttachmentFactory()
        linked = attachment.attachment.path
        orphan = self.write_media_file("letters/2020/01/01/orphan.txt")

        output = run_command("find_orphaned_attachments")
        self.assertIn("Orphaned attachments: 1 files", output)
        self.assertIn(f"attachment exists for {linked}", output)
        self.assertTrue(os.path.exists(orphan))

        output = run_command("find_orphaned_attachments", "--delete")
        self.assertIn(f"Deleted {orphan}", output)
        self.assertFalse(os.path.exists(orphan))
        self.assertTrue(os.path.exists(linked))


class FindOrphanedEmlsTestCase(TempMediaRootMixin, TestCase):
    def test_reports_and_deletes_orphans(self):
        letter = IncomingLetterFactory()
        linked = letter.eml.path
        orphan = self.write_media_file("messages/2020/01/01/orphan.eml")

        output = run_command("find_orphaned_emls")
        self.assertIn("Orphaned emls: 1 files", output)
        self.assertIn(f"letter exists for {linked}", output)
        self.assertTrue(os.path.exists(orphan))

        output = run_command("find_orphaned_emls", "--delete")
        self.assertIn(f"Deleted {orphan}", output)
        self.assertFalse(os.path.exists(orphan))
        self.assertTrue(os.path.exists(linked))
