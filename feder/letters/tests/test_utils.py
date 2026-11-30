import email
from unittest import TestCase

from feder.letters.utils import (
    BODY_FOOTER_SEPERATOR,
    BODY_REPLY_TPL,
    HTMLFilter,
    HtmlIframeWidget,
    get_body_with_footer,
    html_email_wrapper,
    html_to_text_old,
    is_formatted_html,
    is_spam_check,
    normalize_msg_id,
    text_email_wrapper,
    text_to_html,
)


class normalize_msg_idTestCase(TestCase):
    RESULT = {
        "xxxxxx": "xxxxxx",
        "xxxxxx>": "xxxxxx",
        "xxxxxx>>": "xxxxxx>",
        "<xxxxxx": "xxxxxx",
        "<<xxxxxx": "<xxxxxx",
    }

    def test_various_results_compare(self):
        for input, result in self.RESULT.items():
            self.assertEqual(normalize_msg_id(input), result)


class HTMLFilterTestCase(TestCase):
    def parse(self, html):
        parser = HTMLFilter()
        parser.feed(html)
        return parser.text

    def test_unordered_list(self):
        self.assertEqual(self.parse("<ul><li>a</li><li>b</li></ul>"), "  - a  - b")

    def test_ordered_list_counter_resets_after_list(self):
        text = self.parse("<ol><li>a</li><li>b</li></ol><ol><li>c</li></ol>")
        self.assertEqual(text, "  1. a  2. b  1. c")

    def test_br_and_p_add_newlines(self):
        self.assertEqual(self.parse("x<br>y<p>z</p>"), "x\ny\nz")

    def test_nbsp_entity_and_charref(self):
        parser = HTMLFilter()
        parser.handle_entityref("nbsp")
        parser.handle_entityref("amp")
        parser.handle_charref("160")
        parser.handle_charref("65")
        self.assertEqual(parser.text, "  ")

    def test_html_to_text_old(self):
        self.assertEqual(html_to_text_old("<b>bold</b> text"), "bold text")


class EmailHelpersTestCase(TestCase):
    def test_text_email_wrapper_quotes_and_skips_empty_lines(self):
        self.assertEqual(
            text_email_wrapper("first\n\n  second  "), "> first\n> second\n"
        )

    def test_text_email_wrapper_wraps_long_lines(self):
        lines = text_email_wrapper(" ".join(["word"] * 30)).splitlines()
        self.assertGreater(len(lines), 1)
        for line in lines:
            self.assertTrue(line.startswith("> "))
            self.assertLessEqual(len(line), 80)

    def test_html_email_wrapper(self):
        self.assertEqual(
            html_email_wrapper("<p>x</p>"), "<blockquote><p>x</p></blockquote>"
        )

    def test_is_spam_check(self):
        spam = email.message_from_string("X-Spam-Flag: YES\n\nbody")
        ham = email.message_from_string("X-Spam-Flag: NO\n\nbody")
        no_header = email.message_from_string("Subject: x\n\nbody")
        self.assertTrue(is_spam_check(spam))
        self.assertFalse(is_spam_check(ham))
        self.assertFalse(is_spam_check(no_header))

    def test_get_body_with_footer(self):
        self.assertEqual(
            get_body_with_footer("Body", "Footer"),
            f"Body{BODY_REPLY_TPL}{BODY_FOOTER_SEPERATOR}Footer",
        )

    def test_get_body_with_blank_footer(self):
        self.assertEqual(get_body_with_footer("Body", "  \n"), f"Body{BODY_REPLY_TPL}")

    def test_is_formatted_html(self):
        self.assertTrue(is_formatted_html("some <b>bold</b>"))
        self.assertFalse(is_formatted_html("plain text only"))

    def test_text_to_html(self):
        html = text_to_html("a & <b>\n  \"q\" 'x' http://example.com/x")
        self.assertEqual(
            html,
            "<p>a &amp; &lt;b&gt;\n<br>&nbsp;&nbsp;&quot;q&quot; &#39;x&#39; "
            '<a href="http://example.com/x">http://example.com/x</a>\n</p>',
        )


class HtmlIframeWidgetTestCase(TestCase):
    def test_context_with_value(self):
        context = HtmlIframeWidget().get_context("f", "/some/url", {})
        self.assertEqual(context["widget"]["iframe_src"], "/some/url")
        self.assertEqual(context["widget"]["label"], "")

    def test_context_without_value(self):
        context = HtmlIframeWidget().get_context("f", None, {})
        self.assertEqual(context["widget"]["iframe_src"], "")
