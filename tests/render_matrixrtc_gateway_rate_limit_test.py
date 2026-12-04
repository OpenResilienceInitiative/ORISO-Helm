#!/usr/bin/env python3
"""Token gateway rate limit from values (call performance B7).

The gateway counts /livekit/jwt requests per connecting address, which is the
ingress controller pod, so its default of 120 per 60 s is shared by everyone.
The limit is now settable in values:

* unset keeps the gateway's own default (no environment variable rendered);
* a positive integer is passed through as MATRIXRTC_RATE_LIMIT_*;
* anything else stops the render with a clear message.
"""

from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
HELM_TIMEOUT_SECONDS = 180
ENV_NAMES = {"MATRIXRTC_RATE_LIMIT_WINDOW_MS", "MATRIXRTC_RATE_LIMIT_MAX_REQUESTS"}


def run(*extra):
    return subprocess.run(
        [
            "helm", "template", "gateway-rate-limit", str(ROOT),
            "-f", str(ROOT / "values.yaml.default"),
            "-f", str(ROOT / "secrets.yaml.default"),
            "-f", str(ROOT / "tests/fixtures/values-render-domain.yaml"),
            "-f", str(ROOT / "tests/fixtures/render-required-secrets.yaml"),
            "--set-string", "global.secrets.redisdefaultPass=test-redis-password",
            "--set-string", "userService.smtpUser=smtp-validation-user",
            "--set-string", "userService.smtpPassword=smtp-validation-password",
            *extra,
        ],
        text=True,
        capture_output=True,
        timeout=HELM_TIMEOUT_SECONDS,
    )


def gateway_env(*extra):
    result = run(*extra)
    if result.returncode:
        raise AssertionError(result.stderr)
    for item in yaml.safe_load_all(result.stdout):
        if (
            item
            and item.get("kind") == "Deployment"
            and item["metadata"]["name"] == "matrixrtc-auth-policy-gateway"
        ):
            container = next(
                c
                for c in item["spec"]["template"]["spec"]["containers"]
                if c["name"] == "gateway"
            )
            return {e["name"]: e.get("value") for e in container["env"]}
    raise AssertionError("gateway Deployment not rendered")


class GatewayRateLimitTest(unittest.TestCase):
    def test_unset_keeps_the_gateway_default(self):
        for extra in ((), ("--set-string", "matrixrtcAuth.rateLimit.maxRequests=")):
            with self.subTest(extra=extra):
                self.assertFalse(ENV_NAMES & set(gateway_env(*extra)))

    def test_values_are_passed_through(self):
        env = gateway_env(
            "--set", "matrixrtcAuth.rateLimit.maxRequests=600",
            "--set", "matrixrtcAuth.rateLimit.windowMs=60000",
        )
        self.assertEqual(env["MATRIXRTC_RATE_LIMIT_MAX_REQUESTS"], "600")
        self.assertEqual(env["MATRIXRTC_RATE_LIMIT_WINDOW_MS"], "60000")

    def test_one_value_alone_renders_only_that_variable(self):
        env = gateway_env("--set", "matrixrtcAuth.rateLimit.maxRequests=300")
        self.assertEqual(env["MATRIXRTC_RATE_LIMIT_MAX_REQUESTS"], "300")
        self.assertNotIn("MATRIXRTC_RATE_LIMIT_WINDOW_MS", env)

    def test_values_file_numbers_render_as_integers(self):
        # Helm reads numbers from values files and --set-json as floats.
        env = gateway_env("--set-json", "matrixrtcAuth.rateLimit={\"maxRequests\": 600}")
        self.assertEqual(env["MATRIXRTC_RATE_LIMIT_MAX_REQUESTS"], "600")

    def test_invalid_values_stop_the_render(self):
        for value in ("0", "-5", "abc", "1.5"):
            with self.subTest(value=value):
                result = run("--set-string", f"matrixrtcAuth.rateLimit.maxRequests={value}")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(
                    "matrixrtcAuth.rateLimit.maxRequests must be a positive integer",
                    result.stderr,
                )


if __name__ == "__main__":
    unittest.main()
