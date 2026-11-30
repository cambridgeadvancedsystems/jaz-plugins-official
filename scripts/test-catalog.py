"""Verify the published marketplace and its plugin packages without network access."""
from pathlib import Path
from urllib.parse import urlsplit
import json
import re
import unittest
import unicodedata
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
LEGACY = {"crm", "granola", "jaz-skills", "revit-view-extract", "tasks", "zoom"}
CATEGORIES = {
    "ai", "analytics", "cloud", "commerce", "crm", "customer-support", "data",
    "design", "developer-tools", "finance", "marketing", "meetings",
    "productivity", "sales",
}
NAME = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
SHA = re.compile(r"https://github\.com/[^/]+/[^/]+/tree/[a-f0-9]{40}")

def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"duplicate JSON field {key}")
        fields[key] = value
    return fields

def read(path):
    return json.loads(path.read_text(), object_pairs_hook=unique_fields)

def https(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError(f"expected public HTTPS URL: {url!r}")
    return parsed

class MarketplaceTest(unittest.TestCase):
    def test_packaged_catalog(self):
        shared = read(ROOT / ".agents/plugins/marketplace.json")["plugins"]
        extension = read(ROOT / ".jaz-plugin/marketplace.json")["plugins"]
        self.assertEqual({entry["name"] for entry in shared}, LEGACY)
        self.assertLessEqual(len(shared), 128)
        evidence = read(ROOT / "catalog-evidence.json")
        names, titles, endpoints, secrets, categories = set(), set(), set(), set(), set()
        for entry in shared + extension:
            name = entry["name"]
            with self.subTest(plugin=name):
                self.assertIsNotNone(NAME.fullmatch(name))
                self.assertLessEqual(len(name), 64)
                self.assertNotIn(name, names)
                names.add(name)
                self.assertEqual(entry["source"], f"./plugins/{name}")
                path = ROOT / "plugins" / name
                self.assertEqual(path.resolve(), path)
                manifest = path / "plugin.json"
                if not manifest.is_file():
                    manifest = path / ".claude-plugin/plugin.json"
                plugin = read(manifest)
                self.assertEqual(plugin["name"], name)
                logo_path = plugin.get("logo") or read(path / ".claude-plugin/plugin.json")["logo"]
                self.assertRegex(logo_path, r"^\./assets/[^/]+\.(svg|png|webp)$")
                logo = path / logo_path
                self.assertEqual(logo.resolve(), logo)
                image = logo.read_bytes()
                self.assertLessEqual(len(image), 128 << 10)
                if logo.suffix == ".svg":
                    self.assertEqual(ElementTree.fromstring(image).tag, "{http://www.w3.org/2000/svg}svg")
                elif logo.suffix == ".png":
                    self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n") and image[-8:-4] == b"IEND")
                else:
                    self.assertTrue(image[:4] == b"RIFF" and image[8:12] == b"WEBP")
                https(plugin.get("repository") or plugin["homepage"])
                if name in LEGACY:
                    mcp_file = path / ".mcp.json"
                    if mcp_file.exists():
                        for server in read(mcp_file)["mcpServers"].values():
                            parsed = https(server["url"])
                            endpoints.add((parsed.hostname, parsed.path.rstrip("/")))
                    continue

                self.assertTrue(plugin["description"].strip())
                self.assertTrue(plugin["author"].strip())
                title = unicodedata.normalize("NFKC", plugin["displayName"]).casefold()
                title = "".join(char for char in title if char.isalnum())
                self.assertTrue(title)
                self.assertNotIn(title, titles)
                titles.add(title)
                categories.add(plugin["category"])
                https(plugin["homepage"])
                self.assertIn(plugin["execution"], {"cloud", "device"})
                self.assertIn(plugin["privacy"], {"org", "personal"})

                proof = evidence[name]
                https(proof["source"])
                https(proof["logo"])
                servers = plugin.get("mcpServers")
                auth = plugin.get("mcpAuth")
                self.assertIn(auth, (None, "public", "api_key"))
                if servers:
                    self.assertEqual(set(servers), {"main"})
                    server = servers["main"]
                    self.assertEqual(server["type"], "http")
                    parsed = https(server["url"])
                    self.assertFalse(parsed.query)
                    endpoint = parsed.hostname, parsed.path.rstrip("/")
                    self.assertNotIn(endpoint, endpoints)
                    endpoints.add(endpoint)
                    if auth == "api_key":
                        self.assertEqual(plugin["execution"], "device")
                        self.assertEqual(len(server["variables"]), 1)
                        config = server["variables"][0]
                        self.assertIs(config["required"], True)
                        self.assertIs(config["secret"], True)
                        key = config["name"]
                        self.assertRegex(key, r"^[A-Z][A-Z0-9_]+$")
                        self.assertNotIn(key, secrets)
                        secrets.add(key)
                        self.assertEqual(len(server["headers"]), 1)
                        value = next(iter(server["headers"].values()))
                        self.assertIn(value, (f"${{{key}}}", f"Bearer ${{{key}}}"))
                    else:
                        self.assertEqual(set(server), {"type", "url"})
                        if auth == "public":
                            self.assertGreater(proof["listedTools"], 0)
                        else:
                            https(proof["resourceMetadata"])
                            https(proof["authorizationMetadata"])
                else:
                    self.assertIsNone(auth)
                    self.assertIn("skills", proof)

                if "skills" in proof:
                    self.assertRegex(proof["skills"], SHA)
                    self.assertTrue((path / "LICENSE").is_file())
                    skills = list((path / "skills").glob("*/SKILL.md"))
                    self.assertTrue(skills)
                    for skill in skills:
                        self.assertTrue(skill.read_text().startswith("---\n"))
                        self.assertEqual(skill.resolve(), skill)
        self.assertEqual(set(evidence), names - LEGACY)
        self.assertGreaterEqual(len(evidence), 200)
        self.assertEqual(categories, CATEGORIES)

if __name__ == "__main__":
    unittest.main()
