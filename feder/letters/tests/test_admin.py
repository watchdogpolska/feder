from unittest import mock

from django.contrib.admin.sites import site
from django.test import RequestFactory, TestCase
from django.urls import reverse

from feder.letters.logs.factories import EmailLogFactory
from feder.users.factories import UserFactory
from feder.virus_scan.factories import AttachmentRequestFactory
from feder.virus_scan.models import Request as ScanRequest

from ..factories import AttachmentFactory, IncomingLetterFactory, OutgoingLetterFactory
from ..models import Attachment, Letter, LetterEmailDomain, ReputableLetterEmailTLD


class AdminTestMixin:
    def setUp(self):
        self.admin_user = UserFactory(is_staff=True, is_superuser=True)
        self.client.force_login(self.admin_user)

    def get_changelist(self, url_name, **params):
        response = self.client.get(reverse(url_name), params)
        self.assertEqual(response.status_code, 200)
        return response

    def changelist_pks(self, response):
        return {obj.pk for obj in response.context["cl"].result_list}


class LetterAdminTestCase(AdminTestMixin, TestCase):
    url_name = "admin:letters_letter_changelist"

    def setUp(self):
        super().setUp()
        self.incoming = IncomingLetterFactory(ai_evaluation="A) Category one")
        self.outgoing = OutgoingLetterFactory()
        EmailLogFactory(letter=self.outgoing, case=self.outgoing.case, status="ok")
        self.no_case = IncomingLetterFactory(record__case=None)
        self.model_admin = site._registry[Letter]

    def test_changelist(self):
        response = self.get_changelist(self.url_name)
        self.assertEqual(
            self.changelist_pks(response),
            {self.incoming.pk, self.outgoing.pk, self.no_case.pk},
        )

    def test_direction_filter(self):
        response = self.get_changelist(
            self.url_name, letter_direction_filter="outgoing"
        )
        self.assertEqual(self.changelist_pks(response), {self.outgoing.pk})
        response = self.get_changelist(
            self.url_name, letter_direction_filter="incoming"
        )
        self.assertEqual(
            self.changelist_pks(response), {self.incoming.pk, self.no_case.pk}
        )

    def test_llm_evaluation_filter(self):
        response = self.get_changelist(
            self.url_name, letter_llm_evaluation_filter="A) Category"
        )
        self.assertEqual(self.changelist_pks(response), {self.incoming.pk})

    def test_llm_evaluation_filter_lookups(self):
        response = self.get_changelist(self.url_name)
        llm_filter = next(
            f
            for f in response.context["cl"].filter_specs
            if getattr(f, "parameter_name", None) == "letter_llm_evaluation_filter"
        )
        self.assertTrue(llm_filter.lookup_choices)
        for value, label in llm_filter.lookup_choices:
            self.assertLessEqual(len(value), 20)
            self.assertTrue(label.startswith(value))

    def test_change_view_is_read_only(self):
        response = self.client.get(
            reverse("admin:letters_letter_change", args=[self.incoming.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["has_change_permission"])
        self.assertFalse(self.model_admin.has_add_permission(None))

    def test_delete_permission_only_for_superuser(self):
        request = RequestFactory().get("/")
        request.user = self.admin_user
        self.assertTrue(self.model_admin.has_delete_permission(request))
        request.user = UserFactory(is_staff=True)
        self.assertFalse(self.model_admin.has_delete_permission(request))

    def test_display_methods(self):
        self.assertEqual(
            self.model_admin.get_record_id(self.incoming), self.incoming.record.id
        )
        self.assertTrue(self.model_admin.get_outgoing(self.outgoing))
        self.assertFalse(self.model_admin.get_outgoing(self.incoming))
        self.assertEqual(
            self.model_admin.get_delivery_status(self.outgoing),
            self.outgoing.emaillog.status_verbose,
        )
        self.assertEqual(self.model_admin.get_case(self.incoming), self.incoming.case)
        self.assertEqual(
            self.model_admin.get_monitoring(self.incoming),
            self.incoming.case.monitoring,
        )
        self.assertIsNone(self.model_admin.get_monitoring(self.no_case))

    def run_action(self, action):
        response = self.client.post(
            reverse(self.url_name),
            {"action": action, "_selected_action": [self.incoming.pk]},
        )
        self.assertEqual(response.status_code, 302)
        self.incoming.refresh_from_db()
        self.outgoing.refresh_from_db()
        self.assertEqual(self.outgoing.is_spam, Letter.SPAM.unknown)

    def test_mark_spam_action(self):
        self.run_action("mark_spam")
        self.assertEqual(self.incoming.is_spam, Letter.SPAM.spam)
        self.assertEqual(self.incoming.mark_spam_by, self.admin_user)
        self.assertIsNotNone(self.incoming.mark_spam_at)

    def test_mark_probable_spam_action(self):
        self.run_action("mark_probable_spam")
        self.assertEqual(self.incoming.is_spam, Letter.SPAM.probable_spam)

    def test_mark_spam_unknown_action(self):
        Letter.objects.filter(pk=self.incoming.pk).update(is_spam=Letter.SPAM.spam)
        self.run_action("mark_spam_unknown")
        self.assertEqual(self.incoming.is_spam, Letter.SPAM.unknown)

    def test_mark_non_spam_action(self):
        self.run_action("mark_non_spam")
        self.assertEqual(self.incoming.is_spam, Letter.SPAM.non_spam)


class AttachmentAdminTestCase(AdminTestMixin, TestCase):
    url_name = "admin:letters_attachment_changelist"

    def setUp(self):
        super().setUp()
        self.infected = AttachmentFactory(letter=IncomingLetterFactory())
        AttachmentRequestFactory(
            content_object=self.infected, status=ScanRequest.STATUS.infected
        )
        self.not_scanned = AttachmentFactory(
            letter=IncomingLetterFactory(is_spam=Letter.SPAM.spam)
        )
        self.model_admin = site._registry[Attachment]

    def test_changelist(self):
        response = self.get_changelist(self.url_name)
        self.assertEqual(
            self.changelist_pks(response), {self.infected.pk, self.not_scanned.pk}
        )

    def test_letter_spam_filter(self):
        response = self.get_changelist(self.url_name, letter_is_spam=Letter.SPAM.spam)
        self.assertEqual(self.changelist_pks(response), {self.not_scanned.pk})

    def test_virus_scan_exists_filter(self):
        response = self.get_changelist(self.url_name, virus_scan_exists="True")
        self.assertEqual(self.changelist_pks(response), {self.infected.pk})
        response = self.get_changelist(self.url_name, virus_scan_exists="False")
        self.assertEqual(self.changelist_pks(response), {self.not_scanned.pk})

    def test_virus_scan_status_filter(self):
        response = self.get_changelist(
            self.url_name, virus_scan_status=ScanRequest.STATUS.infected
        )
        self.assertEqual(self.changelist_pks(response), {self.infected.pk})
        response = self.get_changelist(
            self.url_name, virus_scan_status=ScanRequest.STATUS.not_detected
        )
        self.assertEqual(self.changelist_pks(response), set())

    def test_display_methods(self):
        request = RequestFactory().get("/")
        request.user = self.admin_user
        objs = {obj.pk: obj for obj in self.model_admin.get_queryset(request)}

        infected = objs[self.infected.pk]
        self.assertEqual(
            self.model_admin.get_scan_status(infected),
            ScanRequest.STATUS[ScanRequest.STATUS.infected],
        )
        self.assertEqual(
            self.model_admin.get_scan_status(objs[self.not_scanned.pk]), "-"
        )
        self.assertEqual(self.model_admin.get_scan_status(self.not_scanned), "-")
        self.assertEqual(
            self.model_admin.get_letter_is_spam(objs[self.not_scanned.pk]),
            Letter.SPAM[Letter.SPAM.spam],
        )
        self.assertIn(
            reverse("admin:letters_letter_change", args=[self.infected.letter_id]),
            self.model_admin.get_letter_id(infected),
        )

    def test_permissions(self):
        request = RequestFactory().get("/")
        request.user = self.admin_user
        self.assertFalse(self.model_admin.has_add_permission(request))
        self.assertFalse(self.model_admin.has_change_permission(request))
        self.assertTrue(self.model_admin.has_delete_permission(request))
        request.user = UserFactory(is_staff=True)
        self.assertFalse(self.model_admin.has_delete_permission(request))

    @mock.patch("feder.letters.admin.update_attachment_text_content")
    def test_schedule_update_text_content_action(self, task):
        response = self.client.post(
            reverse(self.url_name),
            {
                "action": "schedule_update_text_content",
                "_selected_action": [self.infected.pk, self.not_scanned.pk],
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertCountEqual(
            [c.args[0] for c in task.call_args_list],
            [self.infected.pk, self.not_scanned.pk],
        )
        self.assertEqual(len(list(response.context["messages"])), 1)


class LetterEmailDomainAdminTestCase(AdminTestMixin, TestCase):
    url_name = "admin:letters_letteremaildomain_changelist"

    def setUp(self):
        super().setUp()
        ReputableLetterEmailTLD.objects.create(name="pl")
        self.reputable = LetterEmailDomain.objects.create(domain_name="urzad.gov.pl")
        self.other = LetterEmailDomain.objects.create(domain_name="spam.xyz")

    def test_changelist(self):
        response = self.get_changelist(self.url_name)
        self.assertEqual(
            self.changelist_pks(response), {self.reputable.pk, self.other.pk}
        )

    def test_tld_filter(self):
        response = self.get_changelist(self.url_name, tld="reputable")
        self.assertEqual(self.changelist_pks(response), {self.reputable.pk})
        response = self.get_changelist(self.url_name, tld="non_reputable")
        self.assertEqual(self.changelist_pks(response), {self.other.pk})


class ReputableLetterEmailTLDAdminTestCase(AdminTestMixin, TestCase):
    def test_changelist(self):
        tld = ReputableLetterEmailTLD.objects.create(name="pl")
        response = self.get_changelist(
            "admin:letters_reputableletteremailtld_changelist"
        )
        self.assertEqual(self.changelist_pks(response), {tld.pk})
