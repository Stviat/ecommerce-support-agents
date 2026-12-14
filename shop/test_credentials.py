"""Exercise CLI boundaries using fakes. No external requests or credential lookups."""
from contextlib import redirect_stderr
from io import StringIO
import unittest
from unittest.mock import patch

from shop import __main__ as cli


class CredentialsTests(unittest.TestCase):
    def test_default_demo_skips_credentials_and_planner(self):
        with (patch("sys.argv", ["shop"]),
              patch("shop.credentials.get_key", side_effect=AssertionError("offline key lookup")),
              patch("shop.planner.DeepSeekPlanner") as planner,
              patch.object(cli, "create_app") as create,
              patch.object(cli.uvicorn, "run") as serve):
            cli.main()
            planner.assert_not_called()
            self.assertIsNone(create.call_args.args[1])
            self.assertEqual(serve.call_args.kwargs["host"], "127.0.0.1")

    def test_live_without_key_fails_before_startup(self):
        error = StringIO()
        with (patch("sys.argv", ["shop", "--live"]),
              patch("shop.credentials.os") as env,
              patch.object(cli, "create_app") as create, redirect_stderr(error)):
            env.environ = {"DEEPSEEK_API_KEY": "  "}
            with self.assertRaises(SystemExit) as raised:
                cli.main()
            self.assertEqual(raised.exception.code, 2)
            self.assertIn("DEEPSEEK_API_KEY", error.getvalue())
            create.assert_not_called()

    def test_live_uses_injected_value_only_and_closes_client(self):
        with (patch("sys.argv", ["shop", "--live"]),
              patch("shop.credentials.os") as env,
              patch("shop.planner.DeepSeekPlanner") as planner,
              patch.object(cli, "create_app") as create,
              patch.object(cli.uvicorn, "run") as serve):
            env.environ = {"DEEPSEEK_API_KEY": "  fake  "}
            cli.main()
            planner.assert_called_once_with("fake")
            self.assertIs(create.call_args.args[1], planner.return_value)
            serve.assert_called_once()
            planner.return_value.close.assert_called_once_with()
