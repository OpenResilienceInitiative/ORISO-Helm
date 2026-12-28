"""Levels the node agent reads from sample log lines, using the shipped OTTL patterns."""

import json
import re
import unittest
from pathlib import Path

import yaml

CONFIG = Path(__file__).resolve().parents[1] / "files" / "signoz" / "otel-agent-config.yaml"
LITERAL = r'"(?:\\.|[^"\\])*"'
NOT_FOUND = '2026/12/23 17:00:00 [error] 12#12: *1 open() "/app/x.css" failed (2: No such file or directory), client: x'

SAMPLES = (
    ("2026-12-23 17:00:00,123 - synapse.handlers - 42 - ERROR - GET-1 - x", "ERROR"),
    ("2026-12-23 17:00:00,123 - synapse.handlers - 42 - CRITICAL - main - x", "FATAL"),
    ("2026-12-23 17:00:00,123 - synapse.access - 42 - INFO - GET-1 - [error]", "INFO"),
    ("2026-12-23 17:00:00,123 ERROR [org.keycloak.x] (executor) x", "ERROR"),
    ("2026-12-23 17:00:00,123 [myid:1] - WARN  [main:Server@1] - x", "WARN"),
    ("2026-12-23 17:00:00.123 UTC [12] FATAL:  x", "FATAL"),
    ("2026-12-23 17:00:00.123 UTC [12] LOG:  x", "INFO"),
    ("2026-12-23T17:00:00.123Z\tERROR\tlivekit\troom.go:1\tx", "ERROR"),
    ("E1223 17:00:00.123456       1 worker.go:70] x", "ERROR"),
    ("1:M 23 Dec 2026 17:00:00.123 # x", "WARN"),
    ("1:M 23 Dec 2026 17:00:00.123 * x", "INFO"),
    ("2026-12-23 17:00:00 12 [Warning] x", "WARN"),
    ("2026-12-23 17:00:00 12 [ERROR] Invalid (old?) table or database name 'lost+found'", "INFO"),
    ("2026-12-23 17:00:00 12 [ERROR] Invalid (old?) table or database name 'customer-data'", "ERROR"),
    ("2026-12-23 17:00:00.123456+00:00 [error] <0.1.0> x", "ERROR"),
    ('10.0.0.1 - - [23/Dec/2026:17:00:00 +0000] "GET / HTTP/1.1" 200 1 "-"', "INFO"),
    ('10.0.0.1 - - [23/Dec/2026:17:00:00 +0000] "GET / HTTP/1.1" 404 1 "-"', "WARN"),
    ('10.0.0.1 - - [23/Dec/2026:17:00:00 +0000] "GET / HTTP/1.1" 502 1 "-"', "ERROR"),
    ('10.0.0.1 - [error] [23/Dec/2026:17:00:00 +0000] "GET / HTTP/1.1" 200 1 "-"', "INFO"),
    ('10.0.0.1 - [fatal] [23/Dec/2026:17:00:00 +0000] "GET / HTTP/1.1" 404 1 "-"', "WARN"),
    ('10.0.0.1 - [info] [23/Dec/2026:17:00:00 +0000] "GET / HTTP/1.1" 502 1 "-"', "ERROR"),
    # Any visitor can cause these, so they must not feed the error-log-burst alert.
    (NOT_FOUND, "WARN"),
    ('2026/12/23 17:00:00 [error] 12#12: *1 directory index of "/app/" is forbidden, client: x', "WARN"),
    ("2026/12/23 17:00:00 [error] 12#12: *1 access forbidden by rule, client: x", "WARN"),
    # A request path must not be able to hide a real nginx error.
    ('2026/12/23 17:00:00 [error] 12#12: *1 connect() failed (111: Connection refused), request: "GET /open() "x" failed (2: "', "ERROR"),
    ('2026/12/23 17:00:00 [error] 12#12: *1 open() "/app/x" failed (13: Permission denied)', "ERROR"),
    ('2026/12/23 17:00:00 [error] 12#12: *1 connect() failed, request: "GET / HTTP/1.1", referrer: \'[23/Dec/2026:17:00:00 +0000] "GET / HTTP/1.1" 200 1\'', "ERROR"),
    ("Wed Dec 23 18:13:27 2026 -> SelfCheck: Database status OK.", "INFO"),
    ("Wed Dec  3 08:13:27 2026 -> ERROR: x", "ERROR"),
    ("Removing file: Dec 23, 2026, 1:00:00 AM\t/data/x", "INFO"),
    ("ERROR: Keycloak image lacks x", "ERROR"),
    ("error: x", "ERROR"),
    ("WARNING: x", "WARN"),
    ('{"s":"E","c":"NETWORK","msg":"x"}', "ERROR"),
    ('{"level":"Warning","message":"x"}', "WARN"),
    ("java.lang.IllegalStateException: x", ""),
    ("no errors: all good", ""),
)


def body_and_level_statements():
    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8").replace("{{", "").replace("}}", ""))
    statements = config["processors"]["transform/oriso_log_privacy"]["log_statements"]
    start = next(i for i, s in enumerate(statements) if s.startswith('set(log.cache["lvl"]'))
    end = next(i for i, s in enumerate(statements) if s.startswith("set(log.severity_number"))
    return statements[start:end]


def condition_holds(condition, body, cache, severity):
    for part in re.split(rf" and (?=(?:{LITERAL}|[^\"])*$)", condition):
        part = part.strip()
        if match := re.fullmatch(rf'IsMatch\((log\.body|log\.cache\["lvl"\]), ({LITERAL})\)', part):
            value = body if match[1] == "log.body" else cache.get("lvl")
            holds = value is not None and re.search(json.loads(match[2]), value) is not None
        elif match := re.fullmatch(r'IsString\(log\.cache\["(\w+)"\]\)', part):
            holds = isinstance(cache.get(match[1]), str)
        elif match := re.fullmatch(r'log\.cache\["(\w+)"\] == (nil|"\w+")', part):
            holds = cache.get(match[1]) == (None if match[2] == "nil" else json.loads(match[2]))
        elif part == 'log.severity_text == ""':
            holds = severity == ""
        else:
            raise AssertionError(f"unsupported condition: {part}")
        if not holds:
            return False
    return True


def read_level(statements, body):
    cache = json.loads(body) if body.startswith("{") else {}
    severity = ""
    for statement in statements:
        action, condition = statement.split(" where ", 1)
        if not condition_holds(condition, body, cache, severity):
            continue
        if match := re.fullmatch(rf'merge_maps\(log\.cache, ExtractPatterns\(log\.body, ({LITERAL})\), "insert"\)', action):
            # The guard matched, so the extraction must match too.
            cache = {**re.search(json.loads(match[1]), body).groupdict(), **cache}
        elif match := re.fullmatch(r'set\(log\.cache\["lvl"\], log\.cache\["(\w+)"\]\)', action):
            cache["lvl"] = cache[match[1]]
        elif match := re.fullmatch(r'set\(log\.cache\["lvl"\], "(\w+)"\)', action):
            cache["lvl"] = match[1]
        elif match := re.fullmatch(r'set\(log\.severity_text, "(\w+)"\)', action):
            severity = match[1]
        else:
            raise AssertionError(f"unsupported statement: {action}")
    return severity


class SignozLogLevelTest(unittest.TestCase):
    def test_sample_lines_get_the_expected_level(self) -> None:
        statements = body_and_level_statements()
        for body, level in SAMPLES:
            with self.subTest(body=body):
                self.assertEqual(read_level(statements, body), level)


if __name__ == "__main__":
    unittest.main()
