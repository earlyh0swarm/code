"""rules.md §10 (v1.3.9): a small product may be one of the submission's attachments."""
import hashlib
import unittest

from core import validate

DATA = b"E_cm_keV,S_eVb,stat,sys\n32.0,0.23,0.01,0.01\n"
SHA = hashlib.sha256(DATA).hexdigest()


def analysis(url, sha=SHA, size=len(DATA)):
    return {"products": [{"product_type": "nuclear-rates-input", "url": url, "sha256": sha, "size": size, "format": "csv"}]}


ATT = [{"name": "luna.csv", "sha256": SHA, "size": len(DATA), "media_type": "text/csv"}]


class AttachedProducts(unittest.TestCase):
    def codes(self, a, atts=ATT):
        return [(e["code"], e["field"]) for e in validate._attached_products(a, atts)]

    def test_matching_attachment_is_accepted(self):
        self.assertEqual(self.codes(analysis("attachment:luna.csv")), [])

    def test_missing_or_different_attachment_is_rejected(self):
        bad = [("attachment_hash_mismatch", "/analysis/products/0/url")]
        self.assertEqual(self.codes(analysis("attachment:other.csv")), bad)
        self.assertEqual(self.codes(analysis("attachment:luna.csv", sha="0" * 64)), bad)
        self.assertEqual(self.codes(analysis("attachment:luna.csv", size=1)), bad)

    def test_https_urls_and_payload_only_mode_are_untouched(self):
        self.assertEqual(self.codes(analysis("https://data.example.org/luna.csv")), [])
        self.assertEqual(self.codes(analysis("attachment:other.csv"), atts=[]), [])


if __name__ == "__main__":
    unittest.main()
