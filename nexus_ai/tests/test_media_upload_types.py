import unittest

from apps.prompting.urls import _has_supported_image_signature


class MediaUploadTypeTests(unittest.TestCase):
    def test_accepts_signatures_for_supported_image_types(self):
        examples = {
            "image/png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\x00",
            "image/jpeg": b"\xff\xd8\xff\xe0\x00\x00\x00\x00",
            "image/webp": b"RIFF\x00\x00\x00\x00WEBP",
            "image/gif": b"GIF89a\x00\x00\x00\x00\x00\x00",
        }

        for mime_type, header in examples.items():
            with self.subTest(mime_type=mime_type):
                self.assertTrue(_has_supported_image_signature(mime_type, header))

    def test_rejects_mismatched_and_non_image_content(self):
        self.assertFalse(_has_supported_image_signature("image/png", b"<svg></svg>"))
        self.assertFalse(_has_supported_image_signature("image/jpeg", b"\x89PNG\r\n\x1a\n"))
        self.assertFalse(_has_supported_image_signature("application/pdf", b"%PDF-"))


if __name__ == "__main__":
    unittest.main()
