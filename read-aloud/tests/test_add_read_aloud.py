import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import add_read_aloud as r  # noqa: E402

PAGE = "<html><body><p>Hi</p></body></html>"


class AddReadAloud(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_folder_gets_one_script_and_relative_links(self):
        (self.dir / "sub").mkdir()
        (self.dir / "a.html").write_text(PAGE)
        (self.dir / "sub" / "b.html").write_text(PAGE)
        self.assertEqual(r.run(self.dir), 2)
        self.assertTrue((self.dir / "read-aloud.js").exists())
        self.assertIn('src="read-aloud.js"', (self.dir / "a.html").read_text())
        self.assertIn('src="../read-aloud.js"', (self.dir / "sub" / "b.html").read_text())

    def test_twice_changes_nothing(self):
        for inline in (False, True):
            page = self.dir / f"{inline}.html"
            page.write_text(PAGE)
            self.assertEqual(r.run(page, inline), 1)
            before = page.read_text()
            self.assertEqual(r.run(page, inline), 0)
            self.assertEqual(page.read_text(), before)

    def test_inline_closes_the_script_only_once(self):
        page = self.dir / "one.html"
        page.write_text(PAGE)
        r.run(page, inline=True)
        self.assertEqual(page.read_text().count("</script>"), 1)
        self.assertFalse((self.dir / "read-aloud.js").exists())

    def test_page_without_body_tag(self):
        self.assertTrue(r.add_tag("<p>Hi</p>", "<script></script>").endswith("</script>\n"))


if __name__ == "__main__":
    unittest.main()
