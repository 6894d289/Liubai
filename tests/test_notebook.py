"""Resume and completion are scoped to the task's own local bookmark."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from coach.notebook import Notebook


class NotebookTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.book = Notebook(Path(folder) / "test.sqlite3")
        self.addCleanup(self.book.close)

    def test_finishing_without_a_bookmark_creates_no_database(self):
        self.book.finish("阅读", "示例")
        self.assertFalse(self.book.completed("阅读", "示例"))
        self.assertFalse(self.book.exists)

    def test_completed_note_stays_archived_after_restart_and_edit(self):
        book = self.book
        book.save("阅读", "示例", "第三章")
        book.save("编程", "示例", "验证接口")
        book.finish("阅读", "示例")
        book.close()
        self.assertTrue(book.completed("阅读", "示例"))
        self.assertIsNone(book.take_once("阅读", "示例"))
        book.edit("阅读", "示例", "第三章推导")
        self.assertIn(("阅读", "示例", "第三章推导", 2), book.notes())
        self.assertIsNone(book.take_once("阅读", "示例"))
        self.assertEqual(book.take_once("编程", "示例"), "验证接口")
        self.assertIsNone(book.take_once("编程", "示例"))
        book.remove("阅读", "示例")
        with self.assertRaises(ValueError):
            book.edit("阅读", "示例", "过期编辑")
        self.assertIsNone(book.get("阅读", "示例"))

    def test_editing_unfinished_note_or_explicit_new_save_allows_one_resume(self):
        book = self.book
        book.save("编程", "示例", "核对配置")
        self.assertEqual(book.take_once("编程", "示例"), "核对配置")
        book.edit("编程", "示例", "联调接口")
        self.assertEqual(book.take_once("编程", "示例"), "联调接口")
        self.assertIsNone(book.take_once("编程", "示例"))
        book.finish("编程", "示例")
        book.save("编程", "示例", "下一轮验证")
        self.assertFalse(book.completed("编程", "示例"))
        self.assertEqual(book.take_once("编程", "示例"), "下一轮验证")
