"""Exercise the local session links with synthetic data only."""

import http.client
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from panel import render
from sessions import SessionLinks


def agent(suffix="a", state="running"):
    return {
        "id": "session-" + suffix,
        "root_turn": "turn-one",
        "state": state,
        "role": "reviewer",
        "name": "review_" + suffix,
        "elapsed": 17,
        "activity": "Last: file edit",
        "started_at": 1700100000,
        "model": "example-model",
        "effort": "high",
        "prompt": "Do not print this text",
    }


def read(url):
    link = urlsplit(url)
    connection = http.client.HTTPConnection("127.0.0.1", link.port, timeout=3)
    try:
        connection.request("GET", link.path)
        result = connection.getresponse()
        return result.status, result.headers, result.read().decode()
    finally:
        connection.close()


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.links = SessionLinks()
        self.links.disabled = False
        self.addCleanup(self.links.close)

    def test_clickable_active_and_completed_agents(self):
        first, second = agent(), agent("b", "completed")
        self.links.attach("root", [first, second])
        href = first["href"]
        self.assertTrue(href.startswith("http://127.0.0.1:"))
        self.assertNotIn(first["id"], href)
        self.assertNotEqual(href, second["href"])
        nodes = render({}, {}, [first, second])["children"][2]["children"]
        self.assertEqual(nodes[0]["children"][0]["props"]["href"], href.split("#")[0])
        self.assertIn(href, str(nodes))
        status, headers, html = read(href)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn('id="' + urlsplit(href).fragment + '"', html)
        for value in [
            "review_a",
            "session-a",
            "session-b",
            "reviewer",
            "example-model",
            "00:17",
            "Last: file edit",
        ]:
            self.assertIn(value, html)
        self.assertNotIn("Do not print", html)
        first["state"] = "completed"
        self.links.attach("root", [second, first])
        self.assertEqual(first["href"], href)
        self.assertIn(href, str(render({}, {}, [first, second])))
        self.assertNotIn(">Running<", read(href)[2])

    def test_only_current_turn_and_expiration(self):
        first = agent()
        first["name"] = "First <example>"
        self.links.attach("root", [first])
        url = first["href"]
        self.assertIn("First &lt;example&gt;", read(url)[2])
        other = agent("b")
        other["root_turn"] = "turn-two"
        self.links.attach("root", [other])
        self.assertEqual(read(url)[0], 404)
        with patch("sessions.STALE_SECONDS", -1):
            self.assertEqual(read(other["href"])[0], 404)
        self.links.attach("root", [])
        self.assertEqual(read(other["href"])[0], 404)

    def test_no_listener_without_agents_or_when_disabled(self):
        self.links.attach("root", [])
        self.assertIsNone(self.links.server)
        self.links.disabled = True
        item = agent()
        self.links.attach("root", [item])
        self.assertNotIn("href", item)
        self.assertIsNone(self.links.server)

    def test_unavailable_port_keeps_plain_footer(self):
        item = agent()
        with patch("sessions._Server", side_effect=OSError):
            self.links.attach("root", [item])
        footer = str(render({}, {}, [item]))
        self.assertIn("review_a", footer)
        self.assertNotIn("http://", footer)
        self.assertTrue(self.links.disabled)


if __name__ == "__main__":
    unittest.main()
