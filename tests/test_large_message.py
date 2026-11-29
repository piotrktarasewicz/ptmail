"""Duża wiadomość: najpierw sam tekst, a załączniki dochodzą w tle."""

import base64
import threading

import pytest
import wx

from ptmail.accounts import Account
from ptmail.bodystructure import parse_parts, parse_size
from ptmail.imap_client import ImapClient
from ptmail.mail_worker import FULL_FETCH_LIMIT, MailWorker
from ptmail.message_parser import parse_message, parse_partial, text_parts
from ptmail.models import Message
from ptmail.ui import main_frame as mf

EMAIL = "ja@example.com"
ACCOUNT = Account("iCloud", EMAIL, "icloud")
PDF = b"%PDF-1.4 " + b"x" * 300
STRUCTURE = [
    (
        b'1 (UID 7 RFC822.SIZE 9876543 BODYSTRUCTURE ((("TEXT" "PLAIN" ("CHARSET" "utf-8")'
        b' NIL NIL "QUOTED-PRINTABLE" 20 1 NIL NIL NIL NIL)("TEXT" "HTML" ("CHARSET"'
        b' "utf-8") NIL NIL "BASE64" 60 1 NIL NIL NIL NIL) "ALTERNATIVE" ("BOUNDARY" "b2")'
        b' NIL NIL NIL)("IMAGE" "PNG" ("NAME" "logo.png") "<logo@x>" NIL "BASE64" 400 NIL'
        b' ("INLINE" NIL) NIL NIL)("APPLICATION" "PDF" ("NAME" {26}',
        b"=?utf-8?Q?faktura_=C5=BC.pdf?=",
    ),
    b') NIL NIL "BASE64" 9000000 NIL ("ATTACHMENT" NIL) NIL NIL) "MIXED" ("BOUNDARY" "b1")'
    b" NIL NIL NIL))",
]
HEADER = b"From: Jan <jan@example.com>\r\nTo: ja@example.com\r\nSubject: Katalog\r\n\r\n"
HTML = base64.b64encode('<p>Cześć, <a href="https://example.com">katalog</a></p>'.encode())
PAYLOADS = {"1.1": b"Cze=C5=9B=C4=87", "1.2": HTML}


def full_raw():
    from email.message import EmailMessage

    message = EmailMessage()
    message["From"] = "Jan <jan@example.com>"
    message["To"] = EMAIL
    message["Subject"] = "Katalog"
    message.set_content("Cześć")
    message.add_alternative('<p>Cześć, <a href="https://example.com">katalog</a></p>', subtype="html")
    message.add_attachment(PDF, maintype="application", subtype="pdf", filename="faktura ż.pdf")
    return message.as_bytes()


def test_structure_gives_sections_types_and_names():
    parts = parse_parts(STRUCTURE)
    assert parse_size(STRUCTURE) == 9876543
    assert [(p.section, p.content_type) for p in parts] == [
        ("1.1", "text/plain"),
        ("1.2", "text/html"),
        ("2", "image/png"),
        ("3", "application/pdf"),
    ]
    assert [p.section for p in text_parts(parts)] == ["1.1", "1.2"]


def test_single_part_message_is_section_one():
    data = [b'1 (UID 3 BODYSTRUCTURE ("TEXT" "PLAIN" ("CHARSET" "us-ascii") NIL NIL "7BIT" 42 3 NIL NIL NIL NIL))']
    assert [(p.section, p.content_type) for p in parse_parts(data)] == [("1", "text/plain")]


def test_missing_structure_is_none():
    assert parse_parts([b"1 (UID 3 FLAGS ())"]) is None


def test_partial_content_has_text_links_and_pending_attachment():
    content = parse_partial(HEADER, parse_parts(STRUCTURE), PAYLOADS)
    assert content.body == "Cześć, katalog"
    assert [link.url for link in content.links] == ["https://example.com"]
    assert content.subject == "Katalog"
    assert not content.complete
    # Logo z Content-ID to obrazek w treści, a nie załącznik.
    [attachment] = content.attachments
    assert attachment.filename == "faktura ż.pdf"
    assert attachment.data is None
    assert attachment.byte_size == 9000000 * 3 // 4


class FakeImap:
    def __init__(self):
        self.calls = []

    def select(self, folder, readonly):
        return "OK", [b"1"]

    def uid(self, *args):
        self.calls.append(args)
        if args[0] == "FETCH" and "HEADER" in args[2]:
            return "OK", [
                (b"1 (UID 7 BODY[HEADER] {70}", HEADER),
                (b" BODY[1.1] {15}", PAYLOADS["1.1"]),
                (b" BODY[1.2] {80}", PAYLOADS["1.2"]),
                b")",
            ]
        return "OK", [None]


def test_client_fetches_only_header_and_chosen_parts():
    imap = FakeImap()
    client = ImapClient(ACCOUNT, "x")
    client._imap = imap
    header, found = client.fetch_sections("INBOX", 7, ["1.1", "1.2"])
    assert imap.calls[0] == (
        "FETCH", "7", "(BODY.PEEK[HEADER] BODY.PEEK[1.1] BODY.PEEK[1.2])"
    )
    assert ("STORE", "7", "+FLAGS.SILENT", "(\\Seen)") in imap.calls
    assert header == HEADER
    assert found == PAYLOADS


class FakeClient:
    capabilities = "IMAP4REV1"

    def __init__(self, size):
        self.size = size
        self.connected = False
        self.calls = []

    def connect(self):
        self.connected = True

    def close(self):
        self.connected = False

    def fetch_outline(self, folder, uid):
        self.calls.append("outline")
        return self.size, parse_parts(STRUCTURE)

    def fetch_sections(self, folder, uid, sections):
        self.calls.append(("sections", tuple(sections)))
        return HEADER, PAYLOADS

    def fetch_message(self, folder, uid):
        self.calls.append("full")
        return full_raw()


class Listener:
    def __init__(self, expected):
        self.events = []
        self.expected = expected
        self.done = threading.Event()

    def _record(self, event):
        self.events.append(event)
        if len(self.events) == self.expected:
            self.done.set()

    def on_message_opened(self, folder, uid, content, raw):
        self._record(("opened", content.complete, raw is None))

    def on_message_completed(self, folder, uid, content, raw):
        self._record(("completed", content.attachments[0].data == PDF))


def run_worker(client, expected):
    listener = Listener(expected)
    worker = MailWorker(ACCOUNT, "x", listener, lambda _w, handler, *args: handler(*args))
    worker._client = client
    worker.start()
    worker.open_message("INBOX", 7)
    assert listener.done.wait(2)
    worker.stop()
    worker.join(2)
    return listener.events


def test_large_message_opens_from_text_and_completes_in_background():
    client = FakeClient(FULL_FETCH_LIMIT + 1)
    events = run_worker(client, 2)
    assert events == [("opened", False, True), ("completed", True)]
    assert client.calls == ["outline", ("sections", ("1.1", "1.2")), "full"]


def test_small_message_is_fetched_whole_as_before():
    client = FakeClient(1000)
    events = run_worker(client, 1)
    assert events == [("opened", True, False)]
    assert client.calls == ["outline", "full"]


class FakeWorker:
    def __init__(self):
        self.completing = []

    def refresh(self, folder, silent=False):
        pass

    def open_message(self, folder, uid):
        pass

    def complete_message(self, folder, uid):
        self.completing.append(uid)

    def perform(self, run, failure):
        pass

    def stop(self):
        pass


@pytest.fixture(scope="module")
def app():
    application = wx.App()
    yield application
    del application


@pytest.fixture
def frame(app, monkeypatch):
    spoken = []
    opened = []
    monkeypatch.setattr(mf, "speak", spoken.append)
    monkeypatch.setattr(mf, "play", lambda name: None)
    monkeypatch.setattr(mf, "open_attachment", opened.append)
    window = mf.MainFrame()
    window._accounts = [ACCOUNT]
    window.worker = FakeWorker()
    window._workers = {EMAIL: window.worker}
    window.spoken = spoken
    window.opened = opened
    window.Show()
    window.on_messages(
        EMAIL, "INBOX", [Message(7, "Jan", "Katalog", None, True, False, 1)], False
    )
    window._message_list.select_key((EMAIL, "INBOX", 7))
    window._open_selected_message()
    window.on_message_opened(EMAIL, "INBOX", 7, parse_partial(HEADER, parse_parts(STRUCTURE), PAYLOADS), None)
    yield window
    window._workers = {}
    window.Destroy()


def test_text_is_shown_before_attachments_arrive(frame):
    assert frame._message_view.IsShown()
    assert frame._message_view.text.GetValue().startswith("Cześć, katalog")
    assert frame._message_view.attachments.GetString(0).startswith("faktura ż.pdf, PDF")


def test_completed_message_replaces_attachments_without_moving_caret(frame):
    frame._message_view.text.SetInsertionPoint(5)
    frame.on_message_completed(EMAIL, "INBOX", 7, parse_message(full_raw()), full_raw())
    assert frame._message_view.content.complete
    assert frame._message_view.selected_attachment().data == PDF
    assert frame._message_view.text.GetInsertionPoint() == 5


def test_opening_attachment_waits_for_it(frame):
    frame._open_attachment()
    assert frame.spoken == ["Pobieranie załączników"]
    assert frame.opened == []
    frame.on_message_completed(EMAIL, "INBOX", 7, parse_message(full_raw()), full_raw())
    assert [a.data for a in frame.opened] == [PDF]


def test_leaving_message_cancels_waiting(frame):
    frame._open_attachment()
    frame._back_to_list()
    frame.on_message_completed(EMAIL, "INBOX", 7, parse_message(full_raw()), full_raw())
    assert frame.opened == []


def test_failed_background_fetch_is_reported_and_can_be_retried(frame):
    frame._open_attachment()
    frame.on_complete_failed(EMAIL, "INBOX", 7)
    assert frame.spoken[-1] == "Nie udało się pobrać załączników"
    frame._open_attachment()
    assert frame.worker.completing == [7]


def test_forward_waits_for_attachments(frame, monkeypatch):
    drafts = []
    monkeypatch.setattr(frame, "_compose", drafts.append)
    frame._forward()
    assert drafts == []
    frame.on_message_completed(EMAIL, "INBOX", 7, parse_message(full_raw()), full_raw())
    [draft] = drafts
    assert [a.data for a in draft.attachments] == [PDF]


def test_reply_does_not_wait(frame, monkeypatch):
    drafts = []
    monkeypatch.setattr(frame, "_compose", drafts.append)
    frame._reply(False)
    assert len(drafts) == 1


def test_odd_structure_falls_back_to_whole_message():
    class OddClient(FakeClient):
        def fetch_sections(self, folder, uid, sections):
            raise ValueError("dziwna odpowiedź")

    client = OddClient(FULL_FETCH_LIMIT + 1)
    assert run_worker(client, 1) == [("opened", True, False)]
    assert client.calls[-1] == "full"


def test_empty_structure_is_none():
    assert parse_parts([b"1 (UID 3 BODYSTRUCTURE ())"]) is None
