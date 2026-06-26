import csv
import json
import unittest

from openpyxl import Workbook

from app.importers import parse_accounts_file
from helpers import workspace_file


class ImporterTests(unittest.TestCase):
    def test_imports_csv_accounts_with_defaults_and_duplicates(self):
        path = workspace_file("accounts.csv")
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=["email", "password", "group", "enabled", "note"],
            )
            writer.writeheader()
            writer.writerow(
                {
                    "email": "alpha@example.com",
                    "password": "secret1",
                    "group": "A",
                    "enabled": "true",
                    "note": "near coupon",
                }
            )
            writer.writerow(
                {
                    "email": "alpha@example.com",
                    "password": "secret2",
                    "group": "A",
                    "enabled": "true",
                    "note": "duplicate",
                }
            )
            writer.writerow(
                {
                    "email": "beta@example.com",
                    "password": "secret3",
                    "group": "",
                    "enabled": "",
                    "note": "",
                }
            )

        preview = parse_accounts_file(path)

        self.assertEqual(preview.valid_count, 2)
        self.assertEqual(preview.duplicate_count, 1)
        self.assertEqual(preview.error_count, 0)
        self.assertEqual(preview.accounts[0].email, "alpha@example.com")
        self.assertEqual(preview.accounts[0].group_name, "A")
        self.assertTrue(preview.accounts[1].enabled)
        self.assertEqual(preview.accounts[1].group_name, "default")

    def test_imports_original_grouped_json_format(self):
        path = workspace_file("accounts.json")
        path.write_text(
            json.dumps(
                {
                    "group1": [{"email": "one@example.com", "password": "p1"}],
                    "group2": [
                        {
                            "email": "two@example.com",
                            "password": "p2",
                            "enabled": False,
                            "note": "hold",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        preview = parse_accounts_file(path)

        self.assertEqual(preview.valid_count, 2)
        self.assertEqual(preview.accounts[0].group_name, "group1")
        self.assertFalse(preview.accounts[1].enabled)
        self.assertEqual(preview.accounts[1].note, "hold")

    def test_imports_xlsx_accounts(self):
        path = workspace_file("accounts.xlsx")
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["email", "password", "group", "enabled", "note"])
        sheet.append(["excel@example.com", "secret", "Excel", "1", "from sheet"])
        workbook.save(path)
        preview = parse_accounts_file(path)

        self.assertEqual(preview.valid_count, 1)
        self.assertEqual(preview.accounts[0].email, "excel@example.com")
        self.assertEqual(preview.accounts[0].group_name, "Excel")

    def test_imports_txt_accounts_with_dash_separator(self):
        path = workspace_file("account.txt")
        path.write_text(
            "\n".join(
                [
                    "txt-one@example.com----secret1----ignored-id----ignored-token",
                    "",
                    "# comment line",
                    "txt-two@example.com----secret2",
                    "txt-one@example.com----duplicate-secret",
                    "bad-line-without-email",
                ]
            ),
            encoding="utf-8",
        )

        preview = parse_accounts_file(path)

        self.assertEqual(preview.valid_count, 2)
        self.assertEqual(preview.duplicate_count, 1)
        self.assertEqual(preview.error_count, 1)
        self.assertEqual(preview.accounts[0].email, "txt-one@example.com")
        self.assertEqual(preview.accounts[0].password, "secret1")
        self.assertEqual(preview.accounts[1].email, "txt-two@example.com")
        self.assertEqual(preview.accounts[1].password, "secret2")


if __name__ == "__main__":
    unittest.main()
