import gzip
import json
from datetime import timedelta
from unittest import mock

import requests
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from feder.cases.factories import CaseFactory
from feder.cases_tags.factories import TagFactory
from feder.domains.factories import DomainFactory
from feder.institutions.factories import InstitutionFactory
from feder.llm_evaluation.models import LlmLetterRequest
from feder.llm_evaluation.prompts import (
    NORMALIZED_RESPONSE_ANSWER_CATEGORY_KEY,
    NORMALIZED_RESPONSE_ANSWER_KEY,
    NORMALIZED_RESPONSE_QUESTION_KEY,
    letter_categories_list,
)
from feder.main.exceptions import FederValueError
from feder.monitorings.factories import MonitoringFactory
from feder.users.factories import UserFactory

from ..factories import (
    AttachmentFactory,
    DraftLetterFactory,
    IncomingLetterFactory,
    LetterFactory,
    OutgoingLetterFactory,
    get_email,
)
from ..models import (
    Attachment,
    Letter,
    LetterEmailDomain,
    MassMessageDraft,
    validate_tld_name,
)


def eml_bytes(to="recipient@example.com", cc=None):
    msg = get_email(to=to)
    if cc:
        msg["Cc"] = cc
    return msg.as_bytes()


class LetterQuerySetTestCase(TestCase):
    def test_for_api(self):
        letter = IncomingLetterFactory()
        self.assertIn(letter, list(Letter.objects.for_api()))


class LetterUrlTestCase(TestCase):
    def test_get_eml_url_without_eml(self):
        self.assertIsNone(LetterFactory().get_eml_url())

    def test_get_eml_url_with_eml(self):
        letter = IncomingLetterFactory()
        self.assertEqual(
            letter.get_eml_url(), reverse("letters:download", kwargs={"pk": letter.pk})
        )


class LetterEmailTestCase(TestCase):
    def test_html_body_with_footer(self):
        letter = OutgoingLetterFactory(html_body="<p>Main body</p>")
        letter.case.monitoring.email_footer = "<p>The footer</p>"
        html = letter.html_body_with_footer()
        self.assertIn("<p>Main body</p>", html)
        self.assertIn("<p>The footer</p>", html)

    def test_send_includes_attachments(self):
        letter = DraftLetterFactory(eml=None)
        attachment = AttachmentFactory(letter=letter)

        letter.send()

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [letter.case.institution.email])
        self.assertEqual(message.reply_to, [letter.case.email])
        self.assertEqual(message.extra_headers["Return-Receipt-To"], letter.case.email)
        self.assertEqual(
            [name for name, _, _ in message.attachments], [attachment.filename]
        )
        letter.refresh_from_db()
        self.assertFalse(letter.is_draft)
        self.assertTrue(letter.eml)
        self.assertEqual(letter.email, letter.case.institution.email)

    def test_send_sets_first_then_last_request(self):
        case = CaseFactory()
        first = DraftLetterFactory(record__case=case, eml=None)
        second = DraftLetterFactory(record__case=case, eml=None)

        first.send()
        second.send()

        case.refresh_from_db()
        self.assertEqual(case.first_request, first)
        self.assertEqual(case.last_request, second)

    def test_send_without_commit_does_not_save(self):
        letter = DraftLetterFactory(eml=None)
        letter.send(commit=False)
        self.assertEqual(len(mail.outbox), 1)
        letter.refresh_from_db()
        self.assertTrue(letter.is_draft)

    def test_send_refuses_mass_draft(self):
        letter = DraftLetterFactory(message_type=Letter.MESSAGE_TYPES.mass_draft)
        with self.assertRaises(FederValueError):
            letter.send()
        self.assertEqual(len(mail.outbox), 0)


class MassDraftTestCase(TestCase):
    def setUp(self):
        self.monitoring = MonitoringFactory()
        self.tag = TagFactory(monitoring=self.monitoring)
        self.tagged_case = CaseFactory(monitoring=self.monitoring, tags=[self.tag])
        self.untagged_case = CaseFactory(monitoring=self.monitoring)
        self.archival_case = CaseFactory(
            monitoring=self.monitoring,
            tags=[self.tag],
            institution=InstitutionFactory(archival=True),
        )
        self.other_monitoring_case = CaseFactory(tags=[self.tag])
        self.letter = DraftLetterFactory(
            record__case=None,
            message_type=Letter.MESSAGE_TYPES.mass_draft,
            title="Mass title",
            note="Mass note",
        )
        self.draft = MassMessageDraft.objects.create(
            letter=self.letter, monitoring=self.monitoring
        )
        self.draft.recipients_tags.add(self.tag)

    def test_str(self):
        self.assertEqual(str(self.draft), f"Mass draft for {self.letter}")

    def test_determine_cases(self):
        self.assertEqual(list(self.draft.determine_cases()), [self.tagged_case])

    def test_absolute_url_for_mass_draft_without_case(self):
        self.assertEqual(
            self.letter.get_absolute_url(),
            reverse("letters:details", kwargs={"pk": self.letter.pk}),
        )

    def test_generate_mass_letters(self):
        attachment = AttachmentFactory(letter=self.letter)

        letters = self.letter.generate_mass_letters()

        self.assertEqual(len(letters), 1)
        generated = letters[0]
        self.assertEqual(generated.case, self.tagged_case)
        self.assertEqual(generated.title, "Mass title")
        self.assertEqual(generated.note, "Mass note")
        self.assertEqual(generated.author_user, self.letter.author_user)
        self.assertFalse(generated.is_draft)
        self.assertEqual(generated.message_type, Letter.MESSAGE_TYPES.regular)
        copied = generated.attachment_set.get()
        self.assertNotEqual(copied.pk, attachment.pk)
        self.assertEqual(copied.attachment.read(), attachment.attachment.read())

    def test_generate_mass_letters_refuses_regular_letter(self):
        with self.assertRaises(FederValueError):
            DraftLetterFactory().generate_mass_letters()


class LetterRecipientsTestCase(TestCase):
    def test_no_eml_with_email_to(self):
        letter = LetterFactory(email_to="to@example.com")
        self.assertEqual(letter.get_recipients(), ["to@example.com"])

    def test_no_eml_without_email_to(self):
        self.assertEqual(LetterFactory().get_recipients(), [])

    def test_plain_eml_to_and_cc(self):
        letter = IncomingLetterFactory(
            eml__data=eml_bytes(to="A <a@example.com>", cc="b@example.com, c@x.org")
        )
        self.assertEqual(
            letter.get_recipients(), ["a@example.com", "b@example.com", "c@x.org"]
        )

    def test_gzipped_eml(self):
        letter = IncomingLetterFactory(
            eml__data=gzip.compress(eml_bytes(to="gz@example.com"))
        )
        self.assertEqual(letter.get_recipients(), ["gz@example.com"])

    def test_allowed_recipient(self):
        DomainFactory(name="allowed.example")
        allowed = IncomingLetterFactory(eml__data=eml_bytes(to="x@allowed.example"))
        other = IncomingLetterFactory(eml__data=eml_bytes(to="x@other.example"))
        invalid = LetterFactory(email_to="not-an-email@")
        self.assertTrue(allowed.allowed_recipient)
        self.assertFalse(other.allowed_recipient)
        self.assertFalse(invalid.allowed_recipient)


class LetterSpamCheckTestCase(TestCase):
    def setUp(self):
        DomainFactory(name="allowed.example")

    def make_letter(self, email_from, to="x@allowed.example"):
        return IncomingLetterFactory(email_from=email_from, eml__data=eml_bytes(to=to))

    def assertSpamStatus(self, letter, status):
        letter.spam_check()
        letter.refresh_from_db()
        self.assertEqual(letter.is_spam, status)

    def test_not_allowed_recipient_is_probable_spam(self):
        letter = self.make_letter("sender@good.example", to="x@other.example")
        self.assertSpamStatus(letter, Letter.SPAM.probable_spam)

    def test_missing_sender_is_probable_spam(self):
        self.assertSpamStatus(self.make_letter(""), Letter.SPAM.probable_spam)
        self.assertSpamStatus(self.make_letter(None), Letter.SPAM.probable_spam)

    def test_spammer_domain_is_probable_spam(self):
        LetterEmailDomain.objects.create(
            domain_name="spam.example", is_spammer_domain=True
        )
        letter = self.make_letter("sender@spam.example")
        self.assertSpamStatus(letter, Letter.SPAM.probable_spam)

    def test_regular_sender_is_left_unchanged(self):
        letter = self.make_letter("sender@good.example")
        self.assertSpamStatus(letter, Letter.SPAM.unknown)


class LetterContentTestCase(TestCase):
    def test_get_full_content(self):
        letter = IncomingLetterFactory(body="Body")
        AttachmentFactory(letter=letter, text_content="First")
        AttachmentFactory(letter=letter, text_content=None)
        content = letter.get_full_content()
        self.assertTrue(content.startswith("Body\n"))
        self.assertIn("First", content)

    def test_ai_prompt_help_uses_institution_name(self):
        letter = IncomingLetterFactory(record__case__institution__name="Urząd X")
        self.assertIn("Azure OpenAI", letter.ai_prompt_help())
        self.assertIn("Urząd X", letter.ai_prompt_help())

    def test_ai_prompt_help_without_case(self):
        letter = IncomingLetterFactory(record__case=None)
        self.assertIn("???", letter.ai_prompt_help())

    def test_ai_letter_category_choices(self):
        letter = IncomingLetterFactory()
        choices = letter.ai_letter_category_choices()
        self.assertEqual(len(choices), len(letter_categories_list))
        for value, label in choices:
            self.assertEqual(value, label)
            self.assertNotIn("\n", value)
            self.assertNotIn("  ", value)


class NormalizedResponseTestCase(TestCase):
    RESPONSE = {
        "1": {
            NORMALIZED_RESPONSE_QUESTION_KEY: "Question?",
            NORMALIZED_RESPONSE_ANSWER_KEY: "Answer",
        }
    }

    def test_html_table_empty(self):
        self.assertEqual(
            IncomingLetterFactory().get_normalized_response_html_table(), ""
        )

    def test_html_table(self):
        letter = IncomingLetterFactory(normalized_response=json.dumps(self.RESPONSE))
        html = letter.get_normalized_response_html_table()
        self.assertIn("Otrzymano:", html)
        self.assertIn("<table", html)
        self.assertIn("Question?", html)

    def test_set_category_wraps_bare_answer(self):
        letter = IncomingLetterFactory(
            normalized_response=json.dumps({"1": "Bare answer"})
        )
        letter.set_normalized_answer_category("1", "Category A")
        letter.refresh_from_db()
        self.assertEqual(
            json.loads(letter.normalized_response)["1"],
            {
                NORMALIZED_RESPONSE_QUESTION_KEY: "",
                NORMALIZED_RESPONSE_ANSWER_KEY: "Bare answer",
                NORMALIZED_RESPONSE_ANSWER_CATEGORY_KEY: "Category A",
            },
        )

    def test_set_category_adds_missing_question(self):
        letter = IncomingLetterFactory(normalized_response=json.dumps(self.RESPONSE))
        letter.set_normalized_answer_category("2", "Category B")
        letter.refresh_from_db()
        data = json.loads(letter.normalized_response)
        self.assertEqual(data["1"], self.RESPONSE["1"])
        self.assertEqual(
            data["2"],
            {
                NORMALIZED_RESPONSE_QUESTION_KEY: "",
                NORMALIZED_RESPONSE_ANSWER_KEY: "",
                NORMALIZED_RESPONSE_ANSWER_CATEGORY_KEY: "Category B",
            },
        )

    def test_set_category_on_invalid_json(self):
        letter = IncomingLetterFactory(normalized_response="not json")
        letter.set_normalized_answer_category("1", "Category C")
        letter.refresh_from_db()
        self.assertEqual(
            json.loads(letter.normalized_response)["1"][
                NORMALIZED_RESPONSE_ANSWER_CATEGORY_KEY
            ],
            "Category C",
        )

    def test_set_normalized_answer_category(self):
        letter = IncomingLetterFactory(normalized_response=json.dumps(self.RESPONSE))
        letter.set_normalized_answer_category("1", "Category A")
        letter.refresh_from_db()
        self.assertEqual(
            json.loads(letter.normalized_response)["1"][
                NORMALIZED_RESPONSE_ANSWER_CATEGORY_KEY
            ],
            "Category A",
        )

    def test_normalized_answer_created_without_response(self):
        self.assertIsNone(IncomingLetterFactory().normalized_answer_created)

    def test_normalized_answer_created_uses_last_done_request(self):
        letter = IncomingLetterFactory(normalized_response=json.dumps(self.RESPONSE))
        self.assertIsNone(letter.normalized_answer_created)
        LlmLetterRequest.objects.create(
            name="get_normalized_answers",
            evaluated_letter=letter,
            status=LlmLetterRequest.STATUS.failed,
        )
        done = LlmLetterRequest.objects.create(
            name="get_normalized_answers",
            evaluated_letter=letter,
            status=LlmLetterRequest.STATUS.done,
        )
        self.assertEqual(letter.normalized_answer_created, done.created)


class NormalizedAnswerUpToDateTestCase(TestCase):
    def setUp(self):
        self.letter = IncomingLetterFactory()
        self.monitoring = self.letter.case.monitoring
        self.now = timezone.now()

    def is_up_to_date(self, answer_created, template_created, prompt_modified=None):
        self.monitoring.letter_normalization_prompt_extension_modified = prompt_modified
        with (
            mock.patch.object(
                Letter,
                "normalized_answer_created",
                new_callable=mock.PropertyMock,
                return_value=answer_created,
            ),
            mock.patch.object(
                type(self.monitoring),
                "normalized_response_template_created",
                new_callable=mock.PropertyMock,
                return_value=template_created,
            ),
        ):
            return self.letter.normalized_answer_is_up_to_date

    def test_no_answer(self):
        self.assertFalse(self.is_up_to_date(None, self.now))

    def test_no_template(self):
        self.assertFalse(self.is_up_to_date(self.now, None))

    def test_answer_older_than_template(self):
        self.assertFalse(self.is_up_to_date(self.now - timedelta(days=1), self.now))

    def test_answer_newer_than_template(self):
        self.assertTrue(self.is_up_to_date(self.now, self.now - timedelta(days=1)))

    def test_prompt_modified_after_answer(self):
        self.assertFalse(
            self.is_up_to_date(
                self.now - timedelta(days=1),
                self.now - timedelta(days=2),
                prompt_modified=self.now,
            )
        )

    def test_prompt_modified_before_answer(self):
        self.assertTrue(
            self.is_up_to_date(
                self.now,
                self.now - timedelta(days=2),
                prompt_modified=self.now - timedelta(days=1),
            )
        )


class LetterEmailDomainTestCase(TestCase):
    def test_save_clears_spammer_flag_for_trusted_domains(self):
        for flag in (
            "is_monitoring_email_to_domain",
            "is_trusted_domain",
            "is_non_spammer_domain",
        ):
            with self.subTest(flag=flag):
                domain = LetterEmailDomain.objects.create(
                    domain_name=f"{flag}.example",
                    is_spammer_domain=True,
                    **{flag: True},
                )
                self.assertFalse(domain.is_spammer_domain)

    def test_save_keeps_spammer_flag(self):
        domain = LetterEmailDomain.objects.create(
            domain_name="spam.example", is_spammer_domain=True
        )
        self.assertTrue(domain.is_spammer_domain)

    def test_register_incoming_letter_domains(self):
        DomainFactory(name="trusted.example")
        letter = IncomingLetterFactory(
            email_from="sender@institution.example", email_to="case@trusted.example"
        )

        LetterEmailDomain.register_letter_email_domains(letter)
        LetterEmailDomain.register_letter_email_domains(letter)

        from_domain = LetterEmailDomain.objects.get(domain_name="institution.example")
        self.assertEqual(from_domain.email_from_count, 2)
        self.assertEqual(from_domain.email_to_count, 0)
        self.assertFalse(from_domain.is_trusted_domain)
        to_domain = LetterEmailDomain.objects.get(domain_name="trusted.example")
        self.assertEqual(to_domain.email_to_count, 2)
        self.assertTrue(to_domain.is_trusted_domain)
        self.assertFalse(to_domain.is_monitoring_email_to_domain)

    def test_register_outgoing_letter_marks_monitoring_to_domain(self):
        letter = OutgoingLetterFactory(
            email_from="case@fedrowanie.siecobywatelska.pl",
            email_to="office@institution.example",
        )
        LetterEmailDomain.register_letter_email_domains(letter)
        to_domain = LetterEmailDomain.objects.get(domain_name="institution.example")
        self.assertTrue(to_domain.is_monitoring_email_to_domain)

    def test_register_skips_addresses_without_at(self):
        letter = IncomingLetterFactory(email_from="no-at-sign", email_to="")
        LetterEmailDomain.register_letter_email_domains(letter)
        self.assertFalse(LetterEmailDomain.objects.exists())


class ValidateTldNameTestCase(TestCase):
    def test_valid(self):
        validate_tld_name("pl")

    def test_invalid(self):
        for value in ("co.uk", "p1", ""):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                validate_tld_name(value)


class AttachmentModelTestCase(TestCase):
    def test_for_user_hides_spam_letters_from_regular_user(self):
        visible = AttachmentFactory(letter=IncomingLetterFactory())
        hidden = AttachmentFactory(
            letter=IncomingLetterFactory(is_spam=Letter.SPAM.spam)
        )
        user_qs = Attachment.objects.for_user(UserFactory())
        self.assertIn(visible, user_qs)
        self.assertNotIn(hidden, user_qs)
        admin_qs = Attachment.objects.for_user(UserFactory(is_superuser=True))
        self.assertIn(hidden, admin_qs)

    def test_with_scan_result(self):
        attachment = AttachmentFactory()
        self.assertIn(attachment, Attachment.objects.with_scan_result())

    def test_str_without_file(self):
        self.assertEqual(str(Attachment(letter=LetterFactory())), "None")

    def test_get_full_url(self):
        attachment = AttachmentFactory()
        url = attachment.get_full_url()
        self.assertTrue(url.startswith("https://"))
        self.assertTrue(url.endswith(attachment.get_absolute_url()))

    def test_text_content_warning(self):
        self.assertIn("Uwaga", AttachmentFactory().text_content_warning)


class AttachmentUpdateTextContentTestCase(TestCase):
    def setUp(self):
        self.attachment = AttachmentFactory()
        # close_old_connections() would drop the connection that holds
        # the TestCase transaction.
        patcher = mock.patch("feder.letters.models.close_old_connections")
        patcher.start()
        self.addCleanup(patcher.stop)

    def response(self, status_code=200, payload=None, text=""):
        response = mock.Mock(status_code=status_code, text=text)
        response.json.return_value = payload or {}
        return response

    @mock.patch("feder.letters.models.requests.post")
    def test_success(self, post):
        post.return_value = self.response(
            payload={"text": "Extracted", "message": "OK"}
        )
        self.assertTrue(self.attachment.update_text_content())
        self.attachment.refresh_from_db()
        self.assertEqual(self.attachment.text_content, "Extracted")
        self.assertEqual(self.attachment.text_content_update_result, "OK")
        sent_name, sent_bytes = post.call_args.kwargs["files"]["file"]
        self.assertEqual(sent_name, self.attachment.filename)
        self.assertTrue(sent_bytes)

    @mock.patch("feder.letters.models.requests.post")
    def test_error_status(self, post):
        post.return_value = self.response(status_code=500, text="boom")
        self.assertFalse(self.attachment.update_text_content())
        self.attachment.refresh_from_db()
        self.assertIsNone(self.attachment.text_content)
        self.assertEqual(
            self.attachment.text_content_update_result,
            "File to text API response: 500, content: boom",
        )

    @mock.patch("feder.letters.models.requests.post")
    def test_request_exception(self, post):
        post.side_effect = requests.ConnectionError("unreachable")
        self.assertFalse(self.attachment.update_text_content())
        self.attachment.refresh_from_db()
        self.assertEqual(self.attachment.text_content_update_result, "unreachable")

    @mock.patch("feder.letters.models.requests.post")
    def test_failure_to_persist_error_is_swallowed(self, post):
        post.side_effect = requests.ConnectionError("unreachable")
        with mock.patch.object(Attachment, "save", side_effect=Exception("db down")):
            self.assertFalse(self.attachment.update_text_content())
