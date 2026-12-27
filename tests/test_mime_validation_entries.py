# SPDX-License-Identifier: MIT
"""MIME entry points enforce limits before extracting content."""
from email.message import EmailMessage
from unittest.mock import patch

import unittest

from mailcrawl import eml, inputio


def _nested_message():
    message = EmailMessage()
    message.set_content('hello')
    nested = EmailMessage()
    nested.set_content('nested')
    nested.add_attachment(b'abcdef', maintype='application', subtype='octet-stream', filename='a.bin')
    message.make_mixed()
    message.attach(nested)
    return message


def _record(message):
    return eml.parsed_record(message, raw_sha256='0' * 64, size_bytes=1,
                             gmail_message_id='x', gmail_thread_id='t', label_ids=(),
                             internal_date=0, raw_path='synthetic')


class MimeValidationEntries(unittest.TestCase):
    def test_entries_reject_limits_before_extraction(self):
        for entry in (_record, eml.view_message, eml.attachments):
            for limit, value in (("MAX_MIME_PARTS", 2), ("MAX_MIME_DEPTH", 2),
                                 ("MAX_DECODED_BYTES", 3), ("MAX_HEADER_BYTES", 3)):
                with self.subTest(entry=entry.__name__, limit=limit):
                    message = _nested_message()
                    with patch.object(inputio, limit, value), patch.object(eml, "_attachment") as extract:
                        with self.assertRaises(inputio.InputLimit):
                            entry(message)
                        extract.assert_not_called()

    def test_valid_nested_message_has_same_view_at_each_entry(self):
        message = _nested_message()
        body, headers, parts = eml.view_message(message)
        record = _record(message)
        self.assertEqual(record.body_text, body)
        self.assertEqual(body, "hello\n")
        self.assertEqual(record.headers, tuple(sorted(headers.items())))
        self.assertEqual(record.attachments, parts)
        self.assertEqual(parts, eml.attachments(message))
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0].filename, "a.bin")

    def test_malformed_nested_payload_is_rejected_before_extraction(self):
        message = eml.parse_bytes(
            b"MIME-Version: 1.0\nContent-Type: multipart/mixed; boundary=x\n\n"
            b"--x\nContent-Type: application/octet-stream\n"
            b"Content-Disposition: attachment; filename=a.bin\n"
            b"Content-Transfer-Encoding: base64\n\n@@@not-base64\n--x--\n"
        )
        for entry in (_record, eml.view_message, eml.attachments):
            with self.subTest(entry=entry.__name__), patch.object(inputio, "MAX_DECODED_BYTES", 3):
                with patch.object(eml, "_attachment") as extract, self.assertRaises(inputio.InputLimit):
                    entry(message)
                extract.assert_not_called()
