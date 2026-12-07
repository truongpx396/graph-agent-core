"""A Gmail API message becomes the port's `MailMessage` (`app/adapters/outbound/gmail/mime.py`): on the shapes Google's reference documents, not on a captured account.

What a hostile sender controls is what this reads, so the cases are the ones the checks later lean on: the sender is a bare address, a verdict the header does not state is
ABSENT (unknown, not failed), attachments are named and never fetched, and a malformed message does not stop a pass."""
import base64
from datetime import UTC, datetime

from app.adapters.outbound.gmail.mime import authentication_results, parse_message


def b64(text: str | bytes) -> str:
    raw = text.encode() if isinstance(text, str) else text
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def headers(**pairs: str) -> list[dict[str, str]]:
    return [{"name": name.replace("_", "-"), "value": value} for name, value in pairs.items()]


def message(payload: dict, **top) -> dict:
    return {"id": "18f2a", "threadId": "t1", "internalDate": "1796601600000", **top, "payload": payload}  # 2026-12-07T00:00:00Z


ALTERNATIVE = message(
    {
        "mimeType": "multipart/alternative",
        "headers": headers(
            From='"Ann Lee" <Ann.Lee@Example.COM>',
            Reply_To="Billing <pay@elsewhere.test>",
            Subject="  Checkout   is failing \n for us ",
            Authentication_Results="mx.google.com; spf=pass smtp.mailfrom=example.com; dkim=pass header.i=@example.com; dmarc=pass (p=NONE) header.from=example.com",
        ),
        "parts": [
            {"mimeType": "text/plain", "body": {"size": 20, "data": b64("The plain body.")}},
            {"mimeType": "text/html", "body": {"size": 60, "data": b64('<p>The <b>html</b> body <a href="https://pay.example.test/x">example.com</a></p>')}},
        ],
    }
)


def test_the_sender_and_reply_to_are_bare_lower_case_addresses_and_the_subject_is_one_line():
    parsed = parse_message(ALTERNATIVE)
    assert parsed.sender == "ann.lee@example.com"
    assert parsed.reply_to == "pay@elsewhere.test"
    assert parsed.subject == "Checkout is failing for us"
    assert (parsed.message_id, parsed.thread_id) == ("18f2a", "t1")
    assert parsed.received_at == datetime(2026, 12, 7, tzinfo=UTC)


def test_the_plain_part_is_the_text_and_the_html_parts_links_are_kept_with_their_visible_text():
    parsed = parse_message(ALTERNATIVE)
    assert parsed.text == "The plain body."
    assert [(link.text, link.href) for link in parsed.links] == [("example.com", "https://pay.example.test/x")]


def test_an_html_only_message_is_reduced_to_its_text_without_scripts_or_styles():
    html = "<style>p{color:red}</style><p>Hello</p><script>steal()</script><div>second   line</div>"
    parsed = parse_message(message({"mimeType": "text/html", "headers": headers(From="a@b.test"), "body": {"data": b64(html)}}))
    assert parsed.text == "Hello\nsecond line"
    assert "steal" not in parsed.text and "color" not in parsed.text


def test_an_attachment_is_named_with_its_type_and_size_and_its_content_is_not_requested():
    parsed = parse_message(
        message(
            {
                "mimeType": "multipart/mixed",
                "headers": headers(From="a@b.test"),
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": b64("see attached")}},
                    {"mimeType": "application/zip", "filename": "invoice.zip", "body": {"attachmentId": "ANGj", "size": 2048}},
                ],
            }
        )
    )
    assert [(a.name, a.content_type, a.size) for a in parsed.attachments] == [("invoice.zip", "application/zip", 2048)]
    assert parsed.text == "see attached"  # the attachment is not read as text


def test_a_verdict_the_header_does_not_state_is_absent_not_failed():
    assert authentication_results(["mx.google.com; dkim=fail header.i=@x.test"]) == {"dkim": "fail"}
    assert authentication_results([]) == {}
    assert authentication_results(["mx.google.com; none"]) == {}
    assert parse_message(message({"mimeType": "text/plain", "headers": headers(From="a@b.test"), "body": {"data": b64("x")}})).auth == {}


def test_the_first_verdict_for_a_method_wins_across_repeated_headers_and_case_is_ignored():
    assert authentication_results(["a; SPF=Pass", "b; spf=fail; DMARC=FAIL"]) == {"spf": "pass", "dmarc": "fail"}


def test_a_declared_charset_is_honoured_and_an_unknown_one_does_not_raise():
    latin = message({"mimeType": "text/plain", "headers": headers(From="a@b.test", Content_Type="text/plain; charset=iso-8859-1"), "body": {"data": b64("café".encode("latin-1"))}})
    assert parse_message(latin).text == "café"
    odd = message({"mimeType": "text/plain", "headers": headers(From="a@b.test", Content_Type="text/plain; charset=made-up-9"), "body": {"data": b64("plain")}})
    assert parse_message(odd).text == "plain"


def test_a_malformed_message_yields_what_could_be_read_and_empty_the_rest():
    for broken in ({}, {"id": "x", "payload": None}, {"id": "x", "internalDate": "nope", "payload": {"headers": [None, {"name": 3}], "parts": ["nope", {"body": {"data": "!!!"}}]}}):
        parsed = parse_message(broken)
        assert parsed.sender == "" and parsed.text == "" and parsed.links == () and parsed.attachments == () and parsed.auth == {}


def test_a_hostile_part_tree_is_bounded():
    deep: dict = {"mimeType": "text/plain", "body": {"data": b64("leaf")}}
    for _ in range(50):
        deep = {"mimeType": "multipart/mixed", "parts": [deep]}
    assert parse_message(message({**deep, "headers": headers(From="a@b.test")})).text == ""  # past the depth limit the leaf is never reached
    wide = {"mimeType": "multipart/mixed", "headers": headers(From="a@b.test"), "parts": [{"mimeType": "text/plain", "body": {"data": b64("x")}} for _ in range(1000)]}
    assert parse_message(message(wide)).text.count("x") <= 200
