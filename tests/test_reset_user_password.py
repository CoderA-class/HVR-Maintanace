import sys
import unittest
from unittest.mock import patch

from werkzeug.security import check_password_hash

from scripts.reset_user_password import main


class ResetUserPasswordTests(unittest.TestCase):
    @patch("scripts.reset_user_password.execute")
    @patch("scripts.reset_user_password.query_one", return_value={"user_id": 17})
    @patch(
        "scripts.reset_user_password.getpass.getpass",
        side_effect=["new-secret-password", "new-secret-password"],
    )
    def test_resets_password_and_clears_lockout(self, _getpass, _query_one, execute):
        with patch.object(sys, "argv", ["reset_user_password", "admin"]):
            self.assertEqual(main(), 0)

        sql, params = execute.call_args.args
        self.assertIn("failed_attempts = 0", sql)
        self.assertIn("locked_until = NULL", sql)
        self.assertIn("session_version = session_version + 1", sql)
        self.assertTrue(check_password_hash(params[0], "new-secret-password"))
        self.assertEqual(params[1], 17)

    @patch("scripts.reset_user_password.execute")
    @patch("scripts.reset_user_password.query_one", return_value=None)
    @patch("scripts.reset_user_password.getpass.getpass")
    def test_unknown_username_does_not_prompt_or_update(self, getpass, _query_one, execute):
        with patch.object(sys, "argv", ["reset_user_password", "missing"]):
            self.assertEqual(main(), 1)

        getpass.assert_not_called()
        execute.assert_not_called()

    @patch("scripts.reset_user_password.execute")
    @patch("scripts.reset_user_password.query_one", return_value={"user_id": 17})
    @patch(
        "scripts.reset_user_password.getpass.getpass",
        side_effect=["short", "short"],
    )
    def test_rejects_short_password(self, _getpass, _query_one, execute):
        with patch.object(sys, "argv", ["reset_user_password", "admin"]):
            self.assertEqual(main(), 1)

        execute.assert_not_called()

    @patch("scripts.reset_user_password.execute")
    @patch("scripts.reset_user_password.query_one", return_value={"user_id": 17})
    @patch(
        "scripts.reset_user_password.getpass.getpass",
        side_effect=["new-secret-password", "different-password"],
    )
    def test_rejects_mismatched_passwords(self, _getpass, _query_one, execute):
        with patch.object(sys, "argv", ["reset_user_password", "admin"]):
            self.assertEqual(main(), 1)

        execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()