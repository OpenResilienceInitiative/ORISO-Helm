#!/usr/bin/env python3
"""Dev batches SigNoz collector inserts for 5s; every other environment keeps the chart's 1s."""

from render_signoz_dev_observability_test import render_dev_fails, render_dev_with
from render_signoz_self_telemetry_test import collector_config


def override(value):
    return {"signoz": {"otelCollector": {"batchTimeout": value}}}


def main():
    dev = collector_config(render_dev_with({}))
    default = collector_config(render_dev_with(override("")))

    assert dev["processors"]["batch"].pop("timeout") == "5s"
    assert default["processors"]["batch"].pop("timeout") == "1s"
    assert dev == default  # nothing else in the collector changes

    for bad in ("5", 5, "0s", "5 s", "5m"):
        assert "otelCollector.batchTimeout must be a duration" in render_dev_fails(override(bad)), bad
    print("PASS: SigNoz collector batch timeout is Dev-only and validated")


if __name__ == "__main__":
    main()
