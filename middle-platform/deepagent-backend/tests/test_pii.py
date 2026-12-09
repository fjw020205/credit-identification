import unittest

from pii import mask_pii, mask_text


class MaskTextTest(unittest.TestCase):
    def test_id_number_keeps_first_six_and_last_four(self):
        self.assertEqual(
            mask_text("证件号 622926198108151111"), "证件号 622926********1111"
        )

    def test_phone_keeps_first_three_and_last_four(self):
        self.assertEqual(mask_text("手机 13812345678"), "手机 138****5678")

    def test_card_number_is_masked(self):
        self.assertEqual(
            mask_text("卡号 6222021234567890123"), "卡号 6222********0123"
        )

    def test_amount_and_date_are_untouched(self):
        text = "逾期金额 54,625.00 元，报告时间 2025-05-25，第 3 页"
        self.assertEqual(mask_text(text), text)

    def test_already_masked_text_is_stable(self):
        text = "622926********1111 / 138****5678"
        self.assertEqual(mask_text(text), text)


class MaskPiiTest(unittest.TestCase):
    def test_nested_structure_is_masked(self):
        data = {
            "fields": {
                "id_number": {"value": "622926198108151111", "raw": "622926198108151111"},
                "phone": {"value": "13812345678"},
            },
            "text": "联系人 13812345678",
            "page": 3,
        }
        masked = mask_pii(data)
        self.assertEqual(masked["fields"]["id_number"]["value"], "622926********1111")
        self.assertEqual(masked["fields"]["id_number"]["raw"], "622926********1111")
        self.assertEqual(masked["fields"]["phone"]["value"], "138****5678")
        self.assertEqual(masked["text"], "联系人 138****5678")
        self.assertEqual(masked["page"], 3)


if __name__ == "__main__":
    unittest.main()
