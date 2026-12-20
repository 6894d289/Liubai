"""Written command probes, independent of the speech engine and devices."""
from unittest import TestCase

from coach.intents import Intent, parse


class SpokenCommands(TestCase):
    def test_negating_a_cancellation_keeps_the_appointment(self):
        for text in ("不要取消提醒", "别取消提醒", "不要取消", "别 取消 提醒。",
                     "请不要取消回访啊", "不用取消提醒", "不要取消五分钟后的提醒",
                     "别别取消提醒", "不不取消", "不要保存进度吧", "别休息了"):
            self.assertIsNone(parse(text), text)

    def test_explicit_cancel_or_no_reminder(self):
        for text in ("取消", "取消提醒", "别再提醒我", "不要再问了", "不用提醒了",
                     "取消了", "取消回访", "不用了", "不要五分钟后再提醒"):
            self.assertEqual(parse(text), Intent("cancel"), text)

    def test_natural_duration_and_fillers(self):
        for text in ("再给我五分钟吧", "过五分钟再问我", "等五分钟", "五分钟后提醒我",
                     "再等 5 分钟。", "再再等五分钟！"):
            self.assertEqual(parse(text), Intent("later", 300), text)
        for particle in "吧啊呀呢了哦嘛":
            self.assertEqual(parse("再等五分钟" + particle + "."), Intent("later", 300), particle)
        self.assertEqual(parse("我我在思考"), Intent("think"))
        self.assertEqual(parse("我，我在思考呢。"), Intent("think"))

    def test_no_guessing_on_corrections_or_repeated_digits(self):
        for text in ("再等五分钟，不，十分钟", "再等 5 分钟，不，10 分钟后提醒我",
                     "五分钟，改成十五分钟", "等零分钟", "过六十一分钟再问我"):
            self.assertIsNone(parse(text), text)
        self.assertEqual(parse("11分钟后提醒我"), Intent("later", 660))

    def test_final_le_and_note_text_are_preserved(self):
        for text, name in (("我累了", "reported_tired"), ("我回来了", "return"),
                           ("这次别问了", "decline"), ("以后别再问了", "request_delete_pref"),
                           ("保存进度吧", "request_save")):
            self.assertEqual(parse(text), Intent(name), text)
        self.assertEqual(parse("下一步核对表 2 的单位吧。"), Intent("draft", step="核对表 2 的单位吧"))
