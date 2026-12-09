"""Render the ZooKeeper heap and memory on Dev and Pre-Dev.

ZooKeeper starts with -Xms equal to -Xmx (ZOO_HEAP_SIZE), so the whole heap is
resident from the start. The memory request must cover the heap plus the JVM's
own memory, or the scheduler places pods on a node that cannot hold them.
"""

import unittest

from render_signoz_dev_observability_test import by_key, render


# Metaspace, code cache, thread stacks and buffers. Measured on Dev,
# 2026-12-09: 1137 MiB resident with a 1024 MB heap.
JVM_OVERHEAD_MIB = 112


def mebibytes(quantity):
    units = {"Mi": 1, "Gi": 1024}
    return int(quantity[:-2]) * units[quantity[-2:]]


def zookeeper(*overlays):
    workload = by_key(render(*overlays))[("StatefulSet", "caritas-zookeeper")]
    container = workload["spec"]["template"]["spec"]["containers"][0]
    heap = {item["name"]: item.get("value") for item in container["env"]}["ZOO_HEAP_SIZE"]
    return int(heap), container["resources"]


class ZooKeeperResourcesTest(unittest.TestCase):
    def test_dev_heap_and_memory(self):
        heap, resources = zookeeper("values-dev.yaml")
        self.assertEqual(heap, 256)
        self.assertEqual(resources["requests"]["memory"], "384Mi")
        self.assertEqual(resources["limits"]["memory"], "512Mi")

    def test_pre_dev_inherits_dev(self):
        self.assertEqual(zookeeper("values-dev.yaml", "values-pre-dev.yaml"),
                         zookeeper("values-dev.yaml"))

    def test_request_covers_the_resident_heap(self):
        for overlays in (("values-dev.yaml",), ("values-dev.yaml", "values-pre-dev.yaml")):
            with self.subTest(overlays=overlays):
                heap, resources = zookeeper(*overlays)
                request = mebibytes(resources["requests"]["memory"])
                limit = mebibytes(resources["limits"]["memory"])
                # ZOO_HEAP_SIZE is in MB; 1 MB is less than 1 MiB.
                self.assertGreaterEqual(request, heap + JVM_OVERHEAD_MIB)
                self.assertGreaterEqual(limit, request)


if __name__ == "__main__":
    unittest.main()
